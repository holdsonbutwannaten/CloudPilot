"""Transfer individual files and verify replacements in Quark."""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from .ai_subscriptions import Candidate, duration_compatible, quality, replacement_compatible
from .subscription_state import EpisodeStore

TransferResult = Literal["saved", "pending", "failed", "skipped"]
EpisodeKey = tuple[int, int, int]
_STAGING_PATH = "/CloudPilot 转存暂存"
_VISIBILITY_TIMEOUT = 15 * 60
_MOVE_RETRY_DELAY = 60
_RETIRED_STAGE_GRACE = 24 * 60 * 60
_POLL_DELAYS = (0.25, 0.5, 1.0)
_MOVE_POLL_DELAYS = (0.2, 0.3, 0.5)
_RENAME_CONCURRENCY = 6
_STAGE_DELETE_CHUNK = 50
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class BatchTransferItem:
    episode: int
    candidate: Candidate
    target_name: str
    expected_runtime: int = 0


def _staged_media_ok(staged_file: dict[str, Any], pending: dict[str, Any]) -> tuple[bool, int, int, int]:
    dur = int(staged_file.get("duration") or pending.get("duration") or 0)
    width = int(staged_file.get("video_width") or staged_file.get("width") or pending.get("width") or 0)
    height = int(staged_file.get("video_height") or staged_file.get("height") or pending.get("height") or 0)
    expected_rt = int(pending.get("expected_runtime") or 0)
    if not duration_compatible(dur, expected_rt):
        return False, dur, width, height
    if pending.get("old_file_id"):
        if not replacement_compatible(
            int(pending.get("old_duration") or 0),
            int(pending.get("old_width") or 0),
            int(pending.get("old_height") or 0),
            dur, width, height,
            kind=str(pending.get("kind") or "tv"),
        ):
            return False, dur, width, height
    return True, dur, width, height


def _is_file(item: dict[str, Any]) -> bool:
    return bool(item.get("fid") and item.get("file") is not False
                and not item.get("dir") and item.get("file_type") not in (0, "0"))


def _matches_staged_file(file: dict[str, Any], pending: dict[str, Any]) -> bool:
    return (
        _is_file(file) and str(file["fid"]) != pending["old_file_id"]
        and file.get("file_name") == pending["file_name"]
        and (not pending["size"] or str(file.get("size")) == str(pending["size"]))
    )


def _cleanup_still_valid(item: dict[str, Any], cleanup: dict[str, Any]) -> bool:
    reason = cleanup.get("replace_reason") or "watermark"
    if reason == "upgrade_4k":
        return (item.get("resolution") or 0) >= 2160 and item.get("watermark") != "watermarked"
    return item.get("watermark") == "clean"


class SubscriptionLibrary:
    def __init__(
        self, quark, store: EpisodeStore, *, poll_attempts: int = 3,
        active: Callable[[], bool] = lambda: True,
        defer_stage_cleanup: bool = False,
    ) -> None:
        self.quark = quark
        self.store = store
        self.poll_attempts = poll_attempts
        self.active = active
        self._defer_stage_cleanup = defer_stage_cleanup
        self._staging_root_fid: str = ""
        self._staging_lock = asyncio.Lock()
        self._deferred_stages: list[str] = []

    async def _staging_root(self) -> str:
        if self._staging_root_fid:
            return self._staging_root_fid
        async with self._staging_lock:
            if self._staging_root_fid:
                return self._staging_root_fid
            root = await self.quark.resolve_fid(_STAGING_PATH, create=True)
            if root:
                self._staging_root_fid = str(root)
            return self._staging_root_fid

    async def _wait_move_settled(self, move_id: str) -> None:
        if not move_id:
            return
        for delay in _MOVE_POLL_DELAYS:
            task = await self._task_info(move_id)
            status = str(task.get("status", ""))
            if status not in ("0", "1"):
                return
            await asyncio.sleep(delay)

    async def _queue_stage_cleanup(self, stage_id: str) -> None:
        if not stage_id:
            return
        if self._defer_stage_cleanup:
            self._deferred_stages.append(stage_id)
            return
        try:
            if self.active() and not await self.quark.ls(stage_id) and self.active():
                await self.quark.delete([stage_id])
        except Exception as exc:
            _LOG.debug("Could not remove empty Quark staging directory (%s)", type(exc).__name__)

    async def flush_stage_cleanup(self) -> None:
        if not self._deferred_stages or not self.active():
            self._deferred_stages.clear()
            return
        stage_ids = list(dict.fromkeys(self._deferred_stages))
        self._deferred_stages.clear()
        limit = asyncio.Semaphore(8)

        async def is_empty(stage_id: str) -> str | None:
            async with limit:
                if not self.active():
                    return None
                try:
                    return stage_id if not await self.quark.ls(stage_id) else None
                except Exception:
                    return None

        results = await asyncio.gather(*(is_empty(sid) for sid in stage_ids), return_exceptions=True)
        empty_ids = [sid for sid in results if isinstance(sid, str) and sid]
        for start in range(0, len(empty_ids), _STAGE_DELETE_CHUNK):
            if not self.active():
                return
            chunk = empty_ids[start:start + _STAGE_DELETE_CHUNK]
            try:
                await self.quark.delete(chunk)
            except Exception as exc:
                _LOG.debug("Could not batch-remove empty Quark staging directories (%s)", type(exc).__name__)

    async def transfer(
        self, sid: int, season: int, episode: int, target_id: str, candidate: Candidate,
        *, target_name: str = "", target_dir: str = "", replace_reason: str = "",
        expected_runtime: int = 0, kind: str = "tv",
    ) -> TransferResult:
        key = (sid, season, episode)
        if not self.active() or not self.store.begin(sid, season, episode, {
            "target_id": target_id,
            "stage_name": uuid4().hex,
            "file_name": candidate.file_name,
            "original_name": candidate.file_name,
            "target_name": target_name,
            "target_dir": target_dir,
            "replace_reason": replace_reason,
            "size": candidate.size,
            "duration": candidate.duration,
            "width": candidate.width,
            "height": candidate.height,
            "expected_runtime": expected_runtime,
            "kind": kind,
            "resolution": candidate.resolution,
            "watermark": candidate.watermark,
            "source_url": candidate.url,
            "source_title": candidate.title,
            "source_ref": [candidate.share_id, candidate.file_id],
        }):
            return "skipped"

        # The private staging directory identifies a save even if its response
        # is lost. The destination may already contain a file with the same name.
        pending = self.store.get(*key)["pending"]
        try:
            root = await self._staging_root()
            if not self.active() or not self.store.get(*key):
                return "skipped"
            stage_id = await self.quark.mkdir(root, pending["stage_name"])
        except Exception as exc:
            self._staging_root_fid = ""
            _LOG.warning("Could not prepare subscription %d staging (%s)", sid, type(exc).__name__)
            return self._abandon(key, pending)
        if not stage_id:
            return self._abandon(key, pending)
        pending = {**pending, "stage_id": str(stage_id), "submitted_at": time.time()}
        if not self.active() or not self.store.update(*key, pending=pending):
            return "skipped"
        try:
            task_id = await self.quark.share_save(
                candidate.share_id, candidate.stoken, [candidate.file_id], [candidate.file_token],
                str(stage_id), pdir_fid=candidate.parent_id,
            )
        except Exception as exc:
            _LOG.warning("Could not confirm subscription %d share save request (%s)", sid, type(exc).__name__)
            return "pending"
        if task_id and self.active():
            self.store.update(*key, pending={**pending, "task_id": str(task_id)})
        return await self.resume(*key)

    async def transfer_batch(
        self,
        sid: int,
        season: int,
        target_id: str,
        target_dir: str,
        items: list[BatchTransferItem],
        *,
        kind: str = "tv",
    ) -> dict[int, TransferResult]:
        """Batch-transfer multiple new episodes from the same Quark share folder in a single save & move."""
        outcomes: dict[int, TransferResult] = {}
        if not items or not self.active():
            return {it.episode: "skipped" for it in items}

        stage_name = uuid4().hex
        active_items: list[tuple[BatchTransferItem, dict[str, Any]]] = []
        for item in items:
            key = (sid, season, item.episode)
            if not self.active() or not self.store.begin(sid, season, item.episode, {
                "target_id": target_id,
                "stage_name": stage_name,
                "file_name": item.candidate.file_name,
                "original_name": item.candidate.file_name,
                "target_name": item.target_name,
                "target_dir": target_dir,
                "replace_reason": "",
                "size": item.candidate.size,
                "duration": item.candidate.duration,
                "width": item.candidate.width,
                "height": item.candidate.height,
                "expected_runtime": item.expected_runtime,
                "kind": kind,
                "resolution": item.candidate.resolution,
                "watermark": item.candidate.watermark,
                "source_url": item.candidate.url,
                "source_title": item.candidate.title,
                "source_ref": [item.candidate.share_id, item.candidate.file_id],
            }):
                outcomes[item.episode] = "skipped"
                continue
            row = self.store.get(*key)
            if not row or not row.get("pending"):
                outcomes[item.episode] = "skipped"
                continue
            active_items.append((item, row["pending"]))

        if not active_items:
            return outcomes

        try:
            root = await self._staging_root()
            if not self.active():
                for item, _ in active_items:
                    outcomes[item.episode] = "skipped"
                return outcomes
            stage_id = await self.quark.mkdir(root, stage_name)
        except Exception as exc:
            self._staging_root_fid = ""
            _LOG.warning("Could not prepare subscription %d batch staging (%s)", sid, type(exc).__name__)
            for item, pending in active_items:
                outcomes[item.episode] = self._abandon((sid, season, item.episode), pending)
            return outcomes
        if not stage_id:
            for item, pending in active_items:
                outcomes[item.episode] = self._abandon((sid, season, item.episode), pending)
            return outcomes

        stage_id_str = str(stage_id)
        submitted_at = time.time()
        staged_items: list[tuple[BatchTransferItem, dict[str, Any]]] = []
        for item, pending in active_items:
            key = (sid, season, item.episode)
            updated_pending = {**pending, "stage_id": stage_id_str, "submitted_at": submitted_at}
            if not self.active() or not self.store.update(*key, pending=updated_pending):
                outcomes[item.episode] = "skipped"
                continue
            staged_items.append((item, updated_pending))

        if not staged_items:
            await self._queue_stage_cleanup(stage_id_str)
            return outcomes

        first_cand = staged_items[0][0].candidate
        try:
            task_id = await self.quark.share_save(
                first_cand.share_id,
                first_cand.stoken,
                [item.candidate.file_id for item, _ in staged_items],
                [item.candidate.file_token for item, _ in staged_items],
                stage_id_str,
                pdir_fid=first_cand.parent_id,
            )
        except (TimeoutError, ConnectionError) as exc:
            _LOG.warning("Could not confirm subscription %d batch share save (%s)", sid, type(exc).__name__)
            for item, _ in staged_items:
                outcomes[item.episode] = "pending"
            return outcomes
        except Exception as exc:
            _LOG.warning("Batch share save rejected for subscription %d (%s); will fall back", sid, type(exc).__name__)
            for item, pending in staged_items:
                outcomes[item.episode] = self._abandon((sid, season, item.episode), pending)
            await self._queue_stage_cleanup(stage_id_str)
            return outcomes

        task_id_str = str(task_id) if task_id else ""
        if task_id_str and self.active():
            staged_items = [
                (item, {**pending, "task_id": task_id_str})
                for item, pending in staged_items
            ]
            for item, pending in staged_items:
                self.store.update(sid, season, item.episode, pending=pending)

        # Poll the single batch task until completion.
        task: dict[str, Any] = {}
        task_done = False
        batch_polls = max(self.poll_attempts, 5)
        for attempt in range(batch_polls):
            task = await self._task_info(task_id_str)
            status = str(task.get("status", ""))
            if status == "3":
                for item, pending in staged_items:
                    outcomes[item.episode] = self._abandon((sid, season, item.episode), pending)
                await self._queue_stage_cleanup(stage_id_str)
                return outcomes
            if task.get("status") is None or status == "2":
                task_done = True
                break
            if attempt + 1 < batch_polls:
                await asyncio.sleep(_POLL_DELAYS[min(attempt, len(_POLL_DELAYS) - 1)])

        if not task_done:
            for item, _ in staged_items:
                outcomes[item.episode] = "pending"
            return outcomes

        try:
            staged_files, destination = await asyncio.gather(
                self.quark.ls(stage_id_str),
                self.quark.ls(target_id),
            )
        except Exception as exc:
            _LOG.warning("Could not list staging/destination for subscription %d batch (%s)", sid, type(exc).__name__)
            for item, _ in staged_items:
                outcomes[item.episode] = "pending"
            return outcomes

        save_as = task.get("save_as") or {}
        task_fids = {str(fid) for fid in (save_as.get("save_as_top_fids") or [])}
        used_names = {str(file.get("file_name") or "").casefold() for file in destination}
        matched_ready: list[tuple[BatchTransferItem, dict[str, Any], str, str, str]] = []

        for item, pending in staged_items:
            key = (sid, season, item.episode)
            candidates = [
                file for file in staged_files
                if _matches_staged_file(file, pending)
                and (not task_fids or str(file["fid"]) in task_fids)
            ]
            if len(candidates) != 1:
                outcomes[item.episode] = (
                    self._abandon(key, pending)
                    if str(task.get("status", "")) == "2" and not candidates
                    else "pending"
                )
                continue
            staged_file = candidates[0]
            new_id = str(staged_file["fid"])
            resolution, _ = quality(staged_file)
            if resolution is not None and resolution < 1080:
                outcomes[item.episode] = self._abandon(key, pending)
                continue
            media_ok, staged_dur, staged_w, staged_h = _staged_media_ok(staged_file, pending)
            if not media_ok:
                outcomes[item.episode] = self._abandon(key, pending)
                continue
            pending = {
                **pending,
                "new_file_id": new_id,
                "resolution": resolution or pending["resolution"],
                "duration": staged_dur,
                "width": staged_w,
                "height": staged_h,
            }
            if not self.active() or not self.store.update(*key, pending=pending):
                outcomes[item.episode] = "skipped"
                continue
            if not self.store.can_move(*key, stage_name):
                outcomes[item.episode] = self._abandon(key, pending, result="skipped")
                continue

            current_name = str(staged_file["file_name"])
            target_name = str(pending.get("target_name") or "").strip()
            desired_name = target_name or current_name
            if desired_name.casefold() in used_names:
                version = "无水印" if pending["watermark"] == "clean" else "4K" if (pending.get("resolution") or 0) >= 2160 else "备选"
                res_tag = f"{pending['resolution']}p " if pending.get("resolution") else ""
                path = Path(desired_name)
                revised = f"{path.stem[:150]} [{res_tag}{version}]{path.suffix}"
                if revised.casefold() in used_names:
                    revised = f"{path.stem[:150]} [{version} {stage_name[:8]}-{item.episode}]{path.suffix}"
                desired_name = revised
            used_names.add(desired_name.casefold())
            matched_ready.append((item, pending, new_id, current_name, desired_name))

        if not matched_ready:
            await self._queue_stage_cleanup(stage_id_str)
            return outcomes

        # Rename all staged files concurrently before moving them together.
        rename_limit = asyncio.Semaphore(_RENAME_CONCURRENCY)
        can_rename = hasattr(self.quark, "rename")

        async def rename_one(
            entry: tuple[BatchTransferItem, dict[str, Any], str, str, str],
        ) -> tuple[BatchTransferItem, dict[str, Any], str] | None:
            item, pending, new_id, current_name, desired_name = entry
            if not can_rename or desired_name == current_name:
                return (item, pending, new_id)
            async with rename_limit:
                if not self.active() or not self.store.get(sid, season, item.episode):
                    outcomes[item.episode] = "skipped"
                    return None
                try:
                    await self.quark.rename(new_id, desired_name)
                except Exception as exc:
                    _LOG.warning("Could not rename subscription %d ep %d (%s)", sid, item.episode, type(exc).__name__)
                    outcomes[item.episode] = "pending"
                    return None
                return (item, pending, new_id)

        rename_results = await asyncio.gather(*(rename_one(entry) for entry in matched_ready))
        move_ready: list[tuple[BatchTransferItem, dict[str, Any], str]] = []
        move_requested_at = time.time()
        for entry in rename_results:
            if entry is None:
                continue
            item, pending, new_id = entry
            key = (sid, season, item.episode)
            if not self.active():
                outcomes[item.episode] = "skipped"
                continue
            if not self.store.can_move(*key, stage_name):
                outcomes[item.episode] = self._abandon(key, pending, result="skipped")
                continue
            pending = {**pending, "move_requested_at": move_requested_at, "move_task_id": "", "final_name": ""}
            if not self.store.update(*key, pending=pending):
                outcomes[item.episode] = "skipped"
                continue
            move_ready.append((item, pending, new_id))

        if not move_ready:
            await self._queue_stage_cleanup(stage_id_str)
            return outcomes

        try:
            move_id = await self.quark.start_move([new_id for _, _, new_id in move_ready], target_id)
        except Exception as exc:
            _LOG.warning("Could not move subscription %d batch (%s)", sid, type(exc).__name__)
            for item, _, _ in move_ready:
                outcomes[item.episode] = "pending"
            return outcomes

        if not self.active():
            for item, _, _ in move_ready:
                outcomes[item.episode] = "skipped"
            return outcomes

        if move_id:
            move_id_str = str(move_id)
            for item, pending, _ in move_ready:
                self.store.update(sid, season, item.episode, pending={**pending, "move_task_id": move_id_str})
            await self._wait_move_settled(move_id_str)

        try:
            dest_after = await self.quark.ls(target_id)
        except Exception as exc:
            _LOG.warning("Could not verify subscription %d batch move (%s)", sid, type(exc).__name__)
            for item, _, _ in move_ready:
                outcomes[item.episode] = "pending"
            return outcomes

        dest_by_fid = {str(file["fid"]): file for file in dest_after if _is_file(file)}
        for item, pending, new_id in move_ready:
            key = (sid, season, item.episode)
            verified = dest_by_fid.get(new_id)
            if not verified:
                outcomes[item.episode] = "pending"
                continue
            if not self.active():
                outcomes[item.episode] = "skipped"
                continue
            promoted = self.store.promote(*key, str(verified["fid"]), str(verified["file_name"]))
            if not promoted:
                outcomes[item.episode] = self._abandon(key, pending, result="skipped")
            else:
                outcomes[item.episode] = "saved"

        await self._queue_stage_cleanup(stage_id_str)
        return outcomes

    async def resume(self, sid: int, season: int, episode: int) -> TransferResult:
        key = (sid, season, episode)
        item = self.store.get(*key)
        if not self.active() or not item:
            return "skipped"
        pending = item.get("pending")
        if not pending:
            return await self._cleanup(key, item["cleanup"]) if item.get("cleanup") else "skipped"
        if not pending.get("stage_id"):
            return self._abandon(key, pending)
        try:
            return await self._resume_save(key, pending)
        except Exception as exc:
            _LOG.warning("Could not reconcile subscription %d transfer (%s)", sid, type(exc).__name__)
            return "pending"

    async def _resume_save(self, key: EpisodeKey, pending: dict[str, Any]) -> TransferResult:
        target_id, stage_id = pending["target_id"], pending["stage_id"]
        new_id = pending.get("new_file_id")
        staged_file: dict[str, Any] | None = None
        if new_id:
            destination = await self.quark.ls(target_id)
            saved = next((file for file in destination if _is_file(file) and str(file["fid"]) == new_id), None)
            if saved:
                return await self._promote(key, saved, pending)
        else:
            for attempt in range(self.poll_attempts):
                task = await self._task_info(pending.get("task_id"))
                status = str(task.get("status", ""))
                if status == "3":
                    return self._abandon(key, pending)
                if task.get("status") is None or status == "2":
                    files = await self.quark.ls(stage_id)
                    save_as = task.get("save_as") or {}
                    task_fids = {str(fid) for fid in (save_as.get("save_as_top_fids") or [])}
                    candidates = [
                        file for file in files if _matches_staged_file(file, pending)
                        and (not task_fids or str(file["fid"]) in task_fids)
                    ]
                    if len(candidates) == 1:
                        staged_file = candidates[0]
                        new_id = str(staged_file["fid"])
                        resolution, _ = quality(staged_file)
                        if resolution is not None and resolution < 1080:
                            return self._abandon(key, pending)
                        media_ok, staged_dur, staged_w, staged_h = _staged_media_ok(staged_file, pending)
                        if not media_ok:
                            return self._abandon(key, pending)
                        pending = {
                            **pending,
                            "new_file_id": new_id,
                            "resolution": resolution or pending["resolution"],
                            "duration": staged_dur,
                            "width": staged_w,
                            "height": staged_h,
                        }
                        if not self.active() or not self.store.update(*key, pending=pending):
                            return "skipped"
                        break
                if attempt + 1 < self.poll_attempts:
                    await asyncio.sleep(_POLL_DELAYS[min(attempt, len(_POLL_DELAYS) - 1)])
            if not new_id:
                # A new attempt uses a different stage, so an old job that
                # eventually finishes cannot duplicate a file in the library.
                if time.time() - pending["submitted_at"] > _VISIBILITY_TIMEOUT:
                    return self._abandon(key, pending)
                return "pending"
            destination = await self.quark.ls(target_id)

        move_started = pending.get("move_requested_at")
        move_status = ""
        if move_started:
            if time.time() - move_started < _MOVE_RETRY_DELAY:
                return "pending"
            task = await self._task_info(pending.get("move_task_id"))
            move_status = str(task.get("status", ""))
        if staged_file is not None and not move_started:
            staged = staged_file
        else:
            staged = next((file for file in await self.quark.ls(stage_id)
                           if _is_file(file) and str(file["fid"]) == new_id), None)
        if not staged:
            if move_status == "3" or (not move_started and time.time() - pending["submitted_at"] > _VISIBILITY_TIMEOUT):
                return self._abandon(key, pending)
            return "pending"
        if move_status in ("0", "1") and time.time() - move_started < _VISIBILITY_TIMEOUT:
            return "pending"
        if not self.active():
            return "skipped"
        if not self.store.can_move(*key, pending["stage_name"]):
            return self._abandon(key, pending, result="skipped")

        names = {str(file.get("file_name") or "").casefold() for file in destination}
        current_name = str(staged["file_name"])
        target_name = str(pending.get("target_name") or "").strip()
        desired_name = target_name or current_name
        final_name = ""

        if desired_name.casefold() in names:
            version = "无水印" if pending["watermark"] == "clean" else "4K" if (pending.get("resolution") or 0) >= 2160 else "备选"
            res_tag = f"{pending['resolution']}p " if pending.get("resolution") else ""
            path = Path(desired_name)
            revised = f"{path.stem[:150]} [{res_tag}{version}]{path.suffix}"
            if revised.casefold() in names:
                revised = f"{path.stem[:150]} [{version} {pending['stage_name'][:8]}]{path.suffix}"
            if not self.active() or not self.store.get(*key):
                return "skipped"
            if revised != current_name:
                await self.quark.rename(new_id, revised)
            old_file_id = pending.get("old_file_id") or ""
            if target_name and old_file_id and any(
                str(file.get("fid")) == old_file_id and str(file.get("file_name") or "").casefold() == desired_name.casefold()
                for file in destination
            ):
                final_name = target_name
        elif desired_name != current_name and hasattr(self.quark, "rename"):
            if not self.active() or not self.store.get(*key):
                return "skipped"
            await self.quark.rename(new_id, desired_name)

        if not self.active():
            return "skipped"
        if not self.store.can_move(*key, pending["stage_name"]):
            return self._abandon(key, pending, result="skipped")
        pending = {**pending, "move_requested_at": time.time(), "move_task_id": "", "final_name": final_name}
        if not self.store.update(*key, pending=pending):
            return "skipped"
        move_id = await self.quark.start_move([new_id], target_id)
        if not self.active():
            return "skipped"
        if move_id:
            pending = {**pending, "move_task_id": str(move_id)}
            self.store.update(*key, pending=pending)
            await self._wait_move_settled(str(move_id))
        verified = next((file for file in await self.quark.ls(target_id)
                         if _is_file(file) and str(file["fid"]) == new_id), None)
        if not verified:
            return "pending"
        return await self._promote(key, verified, pending)

    async def _task_info(self, task_id: str | None) -> dict[str, Any]:
        if task_id:
            try:
                return await self.quark.task_info(task_id)
            except Exception as exc:
                _LOG.debug("Could not read Quark task (%s)", type(exc).__name__)
        return {}

    def _abandon(self, key: EpisodeKey, pending: dict[str, Any], result: TransferResult = "failed") -> TransferResult:
        if self.active():
            self.store.abandon(*key, pending["stage_name"])
        return result

    async def _promote(
        self, key: EpisodeKey, saved: dict[str, Any], pending: dict[str, Any],
    ) -> TransferResult:
        if not self.active():
            return "skipped"
        item = self.store.promote(*key, str(saved["fid"]), str(saved["file_name"]))
        if not item:
            return self._abandon(key, pending, result="skipped")
        if item.get("cleanup"):
            await self._cleanup(key, item["cleanup"])
        await self._queue_stage_cleanup(pending["stage_id"])
        return "saved"

    async def sweep_retired(self, sid: int, season: int, episode: int, stages: list[dict[str, Any]]) -> None:
        for stage in stages:
            if time.time() - stage["retired_at"] < _RETIRED_STAGE_GRACE:
                continue
            try:
                files = await self.quark.ls(stage["stage_id"])
                if len(files) == 1:
                    file = files[0]
                    ours = (_is_file(file) and str(file["fid"]) == stage["new_file_id"]
                            if stage.get("new_file_id") else _matches_staged_file(file, stage))
                    if not ours:
                        continue
                elif files:
                    continue
                if self.active() and await self.quark.delete([stage["stage_id"]]):
                    self.store.forget_stage(sid, season, episode, stage["stage_id"])
            except Exception as exc:
                _LOG.debug("Could not reconcile retired Quark staging (%s)", type(exc).__name__)

    async def _cleanup(self, key: EpisodeKey, cleanup: dict[str, Any]) -> TransferResult:
        old_id, new_id = cleanup["old_file_id"], cleanup["new_file_id"]
        try:
            items = await self.quark.ls(cleanup["target_id"])
            files = {str(item["fid"]): item for item in items if _is_file(item)}
            item = self.store.get(*key)
            if not self.active() or not item or item["file_id"] != new_id or item.get("cleanup") != cleanup:
                return "skipped"
            if not new_id or new_id == old_id or not _cleanup_still_valid(item, cleanup):
                self.store.update(*key, cleanup=None)
                return "skipped"
            if new_id not in files:
                missing_since = cleanup.get("missing_since")
                if missing_since is None:
                    self.store.update(*key, cleanup={**cleanup, "missing_since": time.time()})
                elif time.time() - missing_since > _VISIBILITY_TIMEOUT:
                    previous = cleanup.get("previous") or {}
                    if old_id in files and previous:
                        self.store.update(*key, cleanup=None, **previous)
                    else:
                        self.store.update(*key, cleanup=None)
                    return "failed"
                return "pending"
            if self.store.referenced_elsewhere(*key, old_id):
                self.store.update(*key, cleanup=None)
                return "saved"
            if old_id in files and not await self.quark.delete([old_id]):
                return "pending"

            # After deleting the replaced file, finalize the standard filename if a temporary name was used.
            final_name = str(cleanup.get("final_name") or "").strip()
            if final_name and hasattr(self.quark, "rename"):
                other_names = {
                    str(f.get("file_name") or "").casefold()
                    for fid, f in files.items() if fid not in (old_id, new_id)
                }
                if final_name.casefold() not in other_names:
                    try:
                        await self.quark.rename(new_id, final_name)
                        target_dir = str(cleanup.get("target_dir") or item.get("target_dir") or "")
                        self.store.update(*key, file_name=final_name, cleanup=None)
                        self.store.update_history_filename(*key, new_id, final_name, target_dir)
                        return "saved"
                    except Exception as exc:
                        _LOG.warning(
                            "Replaced file saved for subscription %d but final rename failed (%s)",
                            key[0], type(exc).__name__,
                        )

            self.store.update(*key, cleanup=None)
            return "saved"
        except Exception as exc:
            _LOG.warning("Could not finish subscription %d replacement (%s)", key[0], type(exc).__name__)
            return "pending"
