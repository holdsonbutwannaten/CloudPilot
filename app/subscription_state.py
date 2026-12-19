"""Persistent per-episode state for subscription transfers."""
from __future__ import annotations

from collections.abc import Iterable
import json
import time
from typing import Any


def _can_replace(item: dict[str, Any], pending: dict[str, Any]) -> bool:
    old_file_id = pending["old_file_id"]
    if not old_file_id:
        return not item.get("file_id")
    if item.get("file_id") != old_file_id:
        return False
    if item.get("target_id", pending["target_id"]) != pending["target_id"]:
        return False
    if item.get("source_ref") and item["source_ref"] == pending.get("source_ref"):
        return False
    reason = pending.get("replace_reason") or "watermark"
    if reason == "upgrade_4k":
        return (
            (item.get("resolution") or 0) < 2160
            and (pending.get("resolution") or 0) >= 2160
            and pending.get("watermark") != "watermarked"
        )
    return item["watermark"] == "watermarked" and pending["watermark"] == "clean"


def _join_target_path(target_dir: str, filename: str) -> str:
    clean_dir = (target_dir or "").rstrip("/")
    if not clean_dir:
        return filename
    return f"{clean_dir}/{filename}"


def _norm_dir(path: str) -> str:
    clean = "/" + (path or "").strip("/")
    return "" if clean == "/" else clean


class EpisodeStore:
    def __init__(self, connection, lock) -> None:
        self._db = connection
        self._lock = lock
        with self._lock, self._db:
            self._db.execute("""
                CREATE TABLE IF NOT EXISTS subscription_episode (
                    subscribe_id INTEGER NOT NULL,
                    season INTEGER NOT NULL,
                    episode_number INTEGER NOT NULL,
                    value TEXT NOT NULL,
                    PRIMARY KEY (subscribe_id, season, episode_number)
                )
            """)
            self._db.execute("""
                CREATE TABLE IF NOT EXISTS subscription_history (
                    id INTEGER PRIMARY KEY,
                    subscribe_id INTEGER NOT NULL,
                    season INTEGER NOT NULL,
                    episode_number INTEGER NOT NULL,
                    file_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    url TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('existing', 'success')),
                    created REAL NOT NULL,
                    source_title TEXT DEFAULT '',
                    original_name TEXT DEFAULT '',
                    target_path TEXT DEFAULT '',
                    resolution INTEGER DEFAULT 0,
                    action TEXT DEFAULT '',
                    UNIQUE (subscribe_id, season, episode_number, file_id)
                )
            """)
            existing_cols = {
                row[1] for row in self._db.execute("PRAGMA table_info(subscription_history)").fetchall()
            }
            for col, col_def in (
                ("source_title", "TEXT DEFAULT ''"),
                ("original_name", "TEXT DEFAULT ''"),
                ("target_path", "TEXT DEFAULT ''"),
                ("resolution", "INTEGER DEFAULT 0"),
                ("action", "TEXT DEFAULT ''"),
            ):
                if col not in existing_cols:
                    self._db.execute(f"ALTER TABLE subscription_history ADD COLUMN {col} {col_def}")
            self._db.execute("""
                CREATE INDEX IF NOT EXISTS ix_subscription_history_url
                ON subscription_history(url) WHERE status='success'
            """)

    def _load(self, key: tuple[int, int, int]) -> dict[str, Any] | None:
        row = self._db.execute(
            "SELECT value FROM subscription_episode WHERE subscribe_id=? AND season=? AND episode_number=?",
            key,
        ).fetchone()
        return json.loads(row[0]) if row else None

    def _write(self, key: tuple[int, int, int], item: dict[str, Any]) -> dict[str, Any]:
        item["updated"] = time.time()
        self._db.execute(
            "INSERT INTO subscription_episode(subscribe_id,season,episode_number,value) VALUES(?,?,?,?) "
            "ON CONFLICT(subscribe_id,season,episode_number) DO UPDATE SET value=excluded.value",
            (*key, json.dumps(item, ensure_ascii=False)),
        )
        return item

    def _record_history(
        self, key: tuple[int, int, int], item: dict[str, Any], status: str, created: float,
        *, action: str = "",
    ) -> None:
        filename = item.get("file_name") or ""
        original_name = item.get("original_name") or filename
        target_dir = item.get("target_dir") or ""
        target_path = _join_target_path(target_dir, filename) if target_dir else ""
        source_title = item.get("source_title") or ""
        resolution = int(item.get("resolution") or 0)
        resolved_action = action or ("existing" if status == "existing" else "new")
        self._db.execute("""
            INSERT INTO subscription_history (
                subscribe_id,season,episode_number,file_id,title,filename,url,status,created,
                source_title,original_name,target_path,resolution,action
            )
            SELECT ?,?,?,?,keyword,?,?,?,?,?,?,?,?,? FROM subscribe WHERE id=?
            ON CONFLICT(subscribe_id,season,episode_number,file_id) DO NOTHING
        """, (
            *key, item["file_id"], filename, item.get("source_url") or "", status, created,
            source_title, original_name, target_path, resolution, resolved_action, key[0],
        ))

    def update_history_filename(
        self, sid: int, season: int, number: int, file_id: str, filename: str, target_dir: str = "",
    ) -> None:
        target_path = _join_target_path(target_dir, filename) if target_dir else ""
        with self._lock, self._db:
            self._db.execute("""
                UPDATE subscription_history
                SET filename=?, target_path=CASE WHEN ? <> '' THEN ? ELSE target_path END
                WHERE subscribe_id=? AND season=? AND episode_number=? AND file_id=?
            """, (filename, target_path, target_path, sid, season, number, file_id))

    def sync_rename(
        self,
        *,
        file_id: str = "",
        old_dir: str = "",
        old_name: str = "",
        new_name: str,
        new_dir: str = "",
    ) -> int:
        """Keep subscription_episode and subscription_history in sync when a tracked file is renamed."""
        if not new_name:
            return 0
        norm_old = _norm_dir(old_dir)
        norm_new = _norm_dir(new_dir)
        updated = 0
        with self._lock, self._db:
            rows = self._db.execute("""
                SELECT e.subscribe_id, e.season, e.episode_number, e.value, s.save_dir
                FROM subscription_episode e JOIN subscribe s ON s.id = e.subscribe_id
                WHERE COALESCE(json_extract(e.value, '$.file_id'), '') <> ''
            """).fetchall()
            for sid, season, ep_num, raw_val, save_dir in rows:
                item = json.loads(raw_val)
                item_fid = str(item.get("file_id") or "")
                item_name = str(item.get("file_name") or "")
                item_dir = _norm_dir(str(item.get("target_dir") or save_dir or ""))
                matched = bool(file_id and item_fid == file_id) or bool(
                    old_name and item_name == old_name and (not norm_old or item_dir == norm_old)
                )
                if not matched:
                    continue
                if item_name == new_name and (not norm_new or item_dir == norm_new):
                    continue
                item["file_name"] = new_name
                if norm_new:
                    item["target_dir"] = norm_new
                self._write((sid, season, ep_num), item)
                if item_fid:
                    target_dir = norm_new or str(item.get("target_dir") or save_dir or "")
                    target_path = _join_target_path(target_dir, new_name) if target_dir else ""
                    self._db.execute("""
                        UPDATE subscription_history
                        SET filename=?, target_path=CASE WHEN ? <> '' THEN ? ELSE target_path END
                        WHERE subscribe_id=? AND season=? AND episode_number=? AND file_id=?
                    """, (new_name, target_path, target_path, sid, season, ep_num, item_fid))
                updated += 1
        return updated

    def sync_delete(
        self,
        *,
        file_id: str = "",
        parent_dir: str = "",
        file_name: str = "",
    ) -> int:
        """Mark tracked episode missing if its cloud file is deleted via the file manager."""
        if not file_id and not file_name:
            return 0
        norm_dir = _norm_dir(parent_dir)
        updated = 0
        with self._lock, self._db:
            rows = self._db.execute("""
                SELECT e.subscribe_id, e.season, e.episode_number, e.value, s.save_dir
                FROM subscription_episode e JOIN subscribe s ON s.id = e.subscribe_id
                WHERE COALESCE(json_extract(e.value, '$.file_id'), '') <> ''
            """).fetchall()
            for sid, season, ep_num, raw_val, save_dir in rows:
                item = json.loads(raw_val)
                if item.get("pending") or item.get("cleanup"):
                    continue
                item_fid = str(item.get("file_id") or "")
                item_name = str(item.get("file_name") or "")
                item_dir = _norm_dir(str(item.get("target_dir") or save_dir or ""))
                matched = bool(file_id and item_fid == file_id) or bool(
                    file_name and item_name == file_name and (not norm_dir or item_dir == norm_dir)
                )
                if not matched:
                    continue
                item.update(
                    state="missing", file_id="", file_name="", resolution=None, size=0,
                    duration=0, width=0, height=0,
                    watermark="unknown", source_url="", source_title="", source_ref=None,
                    user_marked=False,
                )
                self._write((sid, season, ep_num), item)
                updated += 1
        return updated

    def get(self, sid: int, season: int, number: int) -> dict[str, Any] | None:
        with self._lock:
            return self._load((sid, season, number))

    def list(self, sid: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT value FROM subscription_episode WHERE subscribe_id=? ORDER BY season, episode_number",
                (sid,),
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def update(
        self, sid: int, season: int, number: int, *, recognized_at: float | None = None, **changes: Any,
    ) -> dict[str, Any] | None:
        key = (sid, season, number)
        with self._lock, self._db:
            if self._db.execute("SELECT 1 FROM subscribe WHERE id=?", (sid,)).fetchone() is None:
                return None
            item = self._load(key) or {
                "season": season, "episode_number": number, "title": "", "air_date": "",
                "state": "missing", "file_id": "", "file_name": "", "resolution": None,
                "watermark": "unknown", "user_marked": False, "source_url": "", "pending": None,
                "cleanup": None,
            }
            item.update(changes)
            self._write(key, item)
            if recognized_at is not None:
                self._record_history(key, item, "existing", recognized_at, action="existing")
            return item

    def sync_schedule(
        self,
        sid: int,
        season: int,
        episodes: Iterable[dict[str, Any]],
        *,
        authoritative: bool = False,
    ) -> int:
        """Upsert scheduled episodes and, when authoritative, prune stale out-of-schedule rows."""
        valid_numbers: set[int] = set()
        removed = 0
        with self._lock, self._db:
            if self._db.execute("SELECT 1 FROM subscribe WHERE id=?", (sid,)).fetchone() is None:
                return 0
            for ep in episodes:
                num = int(ep.get("episode_number") or 0)
                if num <= 0:
                    continue
                valid_numbers.add(num)
                key = (sid, season, num)
                existing = self._load(key)
                item = existing or {
                    "season": season, "episode_number": num, "title": "", "air_date": "",
                    "state": "missing", "file_id": "", "file_name": "", "resolution": None,
                    "watermark": "unknown", "user_marked": False, "source_url": "", "pending": None,
                    "cleanup": None,
                }
                new_title = str((ep.get("name") if "name" in ep else ep.get("title")) or "")
                new_air_date = str(ep.get("air_date") or "")
                if existing is None or item.get("title") != new_title or item.get("air_date") != new_air_date:
                    item["title"] = new_title
                    item["air_date"] = new_air_date
                    self._write(key, item)
            if authoritative:
                rows = self._db.execute(
                    "SELECT season, episode_number, value FROM subscription_episode WHERE subscribe_id=?",
                    (sid,),
                ).fetchall()
                for row_season, ep_num, raw_val in rows:
                    if row_season == season and ep_num in valid_numbers:
                        continue
                    item = json.loads(raw_val)
                    if item.get("pending") or item.get("cleanup"):
                        if item.get("title") or item.get("air_date"):
                            item["title"] = ""
                            item["air_date"] = ""
                            self._write((sid, row_season, ep_num), item)
                            removed += 1
                    else:
                        self._db.execute(
                            "DELETE FROM subscription_episode WHERE subscribe_id=? AND season=? AND episode_number=?",
                            (sid, row_season, ep_num),
                        )
                        removed += 1
                if removed:
                    remaining = self._db.execute(
                        "SELECT episode_number, value FROM subscription_episode WHERE subscribe_id=? AND season=?",
                        (sid, season),
                    ).fetchall()
                    saved_count = sum(
                        1 for ep_num, raw_val in remaining
                        if ep_num in valid_numbers
                        and (val := json.loads(raw_val)).get("state") == "saved"
                        and bool(val.get("file_id"))
                    )
                    self._db.execute("UPDATE subscribe SET new_count=? WHERE id=?", (saved_count, sid))
                    if valid_numbers and saved_count == len(valid_numbers):
                        self._db.execute(
                            "UPDATE subscribe SET transfer_status='success', transfer_error='' "
                            "WHERE id=? AND COALESCE(transfer_status, '') NOT IN ('queued', 'running')",
                            (sid,),
                        )
        return removed

    def mark(self, sid: int, season: int, number: int, file_id: str, watermark: str) -> dict[str, Any] | None:
        key = (sid, season, number)
        with self._lock, self._db:
            item = self._load(key)
            if not file_id or not item or item["state"] != "saved" or item["file_id"] != file_id:
                return None
            item.update(watermark=watermark, user_marked=True)
            return self._write(key, item)

    def begin(self, sid: int, season: int, number: int, pending: dict[str, Any]) -> bool:
        key = (sid, season, number)
        with self._lock, self._db:
            item = self._load(key)
            if not item or item.get("pending") or item.get("cleanup"):
                return False
            old_file_id = item.get("file_id") or ""
            pending = {
                **pending,
                "old_file_id": old_file_id,
                "old_duration": int(pending.get("old_duration") or item.get("duration") or 0),
                "old_width": int(pending.get("old_width") or item.get("width") or 0),
                "old_height": int(pending.get("old_height") or item.get("height") or 0),
            }
            if not _can_replace(item, pending):
                return False
            item["pending"] = pending
            if not old_file_id:
                item["state"] = "transferring"
            return bool(self._write(key, item))

    def can_move(self, sid: int, season: int, number: int, stage_name: str) -> bool:
        with self._lock:
            item = self._load((sid, season, number))
        pending = item.get("pending") if item else None
        return bool(pending and pending["stage_name"] == stage_name and _can_replace(item, pending))

    def abandon(self, sid: int, season: int, number: int, stage_name: str) -> None:
        key = (sid, season, number)
        with self._lock, self._db:
            item = self._load(key)
            pending = item.get("pending") if item else None
            if not pending or pending["stage_name"] != stage_name:
                return
            if pending.get("stage_id"):
                stages = item.get("retired_stages", [])
                stages.append({**pending, "retired_at": time.time()})
                item["retired_stages"] = stages
            item.update(pending=None, state="saved" if item.get("file_id") else "missing")
            self._write(key, item)

    def forget_stage(self, sid: int, season: int, number: int, stage_id: str) -> None:
        key = (sid, season, number)
        with self._lock, self._db:
            item = self._load(key)
            if item:
                item["retired_stages"] = [
                    stage for stage in item.get("retired_stages", []) if stage["stage_id"] != stage_id
                ]
                self._write(key, item)

    def sibling_media_signatures(self, sid: int, tmdb_id: int) -> set[tuple[int, int]]:
        """Return (size, duration) signatures saved in sibling subscriptions of the same TMDB show."""
        if not tmdb_id:
            return set()
        with self._lock:
            cols = {row[1] for row in self._db.execute("PRAGMA table_info(subscribe)").fetchall()}
            if "tmdb_id" not in cols:
                return set()
            rows = self._db.execute("""
                SELECT json_extract(e.value, '$.size'), json_extract(e.value, '$.duration')
                FROM subscription_episode e
                JOIN subscribe s ON s.id = e.subscribe_id
                WHERE s.tmdb_id = ? AND e.subscribe_id != ?
                  AND COALESCE(json_extract(e.value, '$.file_id'), '') <> ''
            """, (tmdb_id, sid)).fetchall()
        sigs: set[tuple[int, int]] = set()
        for raw_sz, raw_dur in rows:
            sz, dur = int(raw_sz or 0), int(raw_dur or 0)
            if sz >= 10_000_000 and dur >= 60:
                sigs.add((sz, dur))
        return sigs

    def referenced_elsewhere(self, sid: int, season: int, number: int, fid: str) -> bool:
        with self._lock:
            return self._db.execute("""
                SELECT 1 FROM subscription_episode
                WHERE (subscribe_id != ? OR season != ? OR episode_number != ?)
                  AND json_extract(value, '$.file_id') = ?
                LIMIT 1
            """, (sid, season, number, fid)).fetchone() is not None

    def promote(self, sid: int, season: int, number: int, file_id: str, filename: str) -> dict[str, Any] | None:
        key = (sid, season, number)
        with self._lock, self._db:
            item = self._load(key)
            pending = item.get("pending") if item else None
            if not pending or pending.get("new_file_id") != file_id or not file_id or not _can_replace(item, pending):
                return None
            old_file_id = pending["old_file_id"]
            if file_id == old_file_id:
                return None
            previous = {field: item.get(field) for field in (
                "file_id", "file_name", "original_name", "target_dir", "resolution", "size",
                "duration", "width", "height",
                "watermark", "source_url", "source_title", "source_ref", "user_marked",
            )}
            item.update(
                state="saved", file_id=file_id, file_name=filename, pending=None,
                original_name=pending.get("original_name") or pending.get("file_name") or filename,
                target_dir=pending.get("target_dir") or item.get("target_dir") or "",
                resolution=pending["resolution"], watermark=pending["watermark"],
                size=pending["size"],
                duration=int(pending.get("duration") or 0),
                width=int(pending.get("width") or 0),
                height=int(pending.get("height") or 0),
                source_url=pending["source_url"], source_title=pending["source_title"],
                source_ref=pending.get("source_ref"),
                target_id=pending["target_id"], user_marked=False,
                cleanup={
                    "target_id": pending["target_id"],
                    "old_file_id": old_file_id,
                    "new_file_id": file_id,
                    "replace_reason": pending.get("replace_reason") or "watermark",
                    "final_name": pending.get("final_name") or "",
                    "target_dir": pending.get("target_dir") or "",
                    "previous": previous,
                } if old_file_id else None,
            )
            self._write(key, item)
            self._record_history(
                key, item, "success", item["updated"],
                action="upgrade" if old_file_id else "new",
            )
            return item


def public_episode(item: dict[str, Any]) -> dict[str, Any]:
    return {
        **{key: item.get(key) for key in (
            "season", "episode_number", "title", "air_date", "file_name", "file_id",
            "resolution", "watermark", "source_url", "updated",
        )},
        "state": "pending" if item.get("state") == "transferring" else item["state"],
        "replacing": bool(item.get("state") == "saved" and (item.get("pending") or item.get("cleanup"))),
    }
