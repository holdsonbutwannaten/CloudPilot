"""Unified native multi-cloud StorageManager (VFS + driver lifecycle + media directories)."""
from __future__ import annotations

import json
import time
from pathlib import PurePosixPath
from typing import Any

from fastapi import HTTPException

from .. import core
from ..clients import QuarkMount
from .base import BaseDriver, CapacityInfo, FileItem, normalize_rel_path
from .registry import (
    DRIVER_SPECS,
    DRIVER_SPEC_MAP,
    get_driver_spec,
    instantiate_driver,
    mask_addition,
    merge_addition,
)


def normalize_mount_path(path: str) -> str:
    norm = normalize_rel_path(path)
    if norm == "/":
        raise HTTPException(422, "挂载路径不能为根目录 /，例如请填写 /夸克网盘")
    return norm


def normalize_media_dir(path: str | None, fallback: str) -> str:
    raw = (path or "").strip()
    if not raw:
        return fallback
    return normalize_rel_path(raw)


def _paths_overlap(a: str, b: str) -> bool:
    pa = PurePosixPath(a)
    pb = PurePosixPath(b)
    return pa == pb or pa.is_relative_to(pb) or pb.is_relative_to(pa)


def public_mount(row: dict[str, Any]) -> dict[str, Any]:
    driver_id = str(row.get("driver") or "")
    spec = DRIVER_SPEC_MAP.get(driver_id)
    raw_addition = row.get("addition")
    if isinstance(raw_addition, str):
        try:
            raw_addition = json.loads(raw_addition or "{}")
        except Exception:
            raw_addition = {}
    public_add, secrets_set = mask_addition(driver_id, raw_addition if isinstance(raw_addition, dict) else {})
    return {
        "id": row["id"],
        "name": row["name"],
        "driver": driver_id,
        "driver_label": spec.label if spec else driver_id,
        "category": spec.category if spec else "other",
        "tone": spec.tone if spec else "violet",
        "icon_text": spec.icon_text if spec else driver_id[:2].upper(),
        "pansou_type": spec.pansou_type if spec else "",
        "supports_capacity": spec.supports_capacity if spec else False,
        "supports_share_transfer": spec.supports_share_transfer if spec else False,
        "supports_ai_episode_transfer": spec.supports_ai_episode_transfer if spec else False,
        "mount_path": row["mount_path"],
        "is_primary": bool(row.get("is_primary")),
        "disabled": bool(row.get("disabled")),
        "order": int(row.get("sort_order") or 0),
        "movie_dir": row.get("movie_dir") or "/影视/电影",
        "tv_dir": row.get("tv_dir") or "/影视/电视剧",
        "cache_expiration": int(row.get("cache_expiration") or 30),
        "order_by": row.get("order_by") or "",
        "order_direction": row.get("order_direction") or "",
        "extract_folder": row.get("extract_folder") or "",
        "remark": row.get("remark") or "",
        "addition": public_add,
        "secret_fields_set": secrets_set,
        "status": "disabled" if row.get("disabled") else (row.get("status") or "untested"),
        "status_error": "" if row.get("disabled") else (row.get("status_error") or ""),
        "last_checked": float(row.get("last_checked") or 0),
        "created": float(row.get("created") or 0),
        "updated": float(row.get("updated") or 0),
    }


class StorageManager:
    """Native VFS unifying all mounted cloud drives under `/` without requiring OpenList."""

    def __init__(self) -> None:
        self._instances: dict[tuple[str, float], BaseDriver] = {}

    def invalidate(self, storage_id: str | None = None) -> None:
        if storage_id is None:
            self._instances.clear()
            return
        for key in list(self._instances):
            if key[0] == storage_id:
                self._instances.pop(key, None)

    def list_specs(self) -> list[dict[str, Any]]:
        return [spec.to_dict() for spec in DRIVER_SPECS]

    def list_mounts(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        rows = core.list_storages()
        if enabled_only:
            rows = [r for r in rows if not r.get("disabled")]
        return rows

    def get_mount(self, storage_id: str) -> dict[str, Any] | None:
        return core.get_storage(storage_id)

    def primary_mount(self) -> dict[str, Any] | None:
        enabled = self.list_mounts(enabled_only=True)
        if not enabled:
            return None
        for row in enabled:
            if row.get("is_primary"):
                return row
        return enabled[0]

    def find_mount_by_driver(self, driver_id: str) -> dict[str, Any] | None:
        enabled = self.list_mounts(enabled_only=True)
        primary = [r for r in enabled if r["driver"] == driver_id and r.get("is_primary")]
        if primary:
            return primary[0]
        matches = [r for r in enabled if r["driver"] == driver_id]
        return matches[0] if matches else None

    def get_driver(self, mount: dict[str, Any]) -> BaseDriver:
        key = (str(mount["id"]), float(mount.get("updated") or 0))
        cached = self._instances.get(key)
        if cached is not None:
            return cached
        self.invalidate(str(mount["id"]))
        raw_add = mount.get("addition")
        addition = json.loads(raw_add) if isinstance(raw_add, str) else dict(raw_add or {})
        drv = instantiate_driver(
            str(mount["driver"]),
            addition,
            mount_id=str(mount["id"]),
            cache_ttl=int(mount.get("cache_expiration") or 30),
        )
        self._instances[key] = drv
        return drv

    def _norm(self, path: str) -> str:
        """Normalize a path: map relative media paths to primary mount if not already prefixed by any mount."""
        p = normalize_rel_path(path or "/")
        if p == "/":
            return "/"
        enabled = self.list_mounts(enabled_only=True)
        for row in enabled:
            mp = row["mount_path"]
            if p == mp or p.startswith(mp + "/"):
                return p
        primary = self.primary_mount()
        if primary:
            mp = primary["mount_path"]
            for base_dir in (primary.get("movie_dir") or "", primary.get("tv_dir") or ""):
                bd = normalize_rel_path(base_dir) if base_dir else ""
                if bd and bd != "/" and (p == bd or p.startswith(bd + "/")):
                    return f"{mp}{p}"
            if p.startswith("/影视/") or p == "/影视":
                return f"{mp}{p}"
        return p

    def resolve_mount(self, vfs_path: str) -> tuple[dict[str, Any], str] | None:
        """Resolve a VFS path (e.g. '/夸克网盘/影视/电影') -> (mount_row, '/影视/电影')."""
        norm = normalize_rel_path(vfs_path)
        if norm == "/":
            return None
        enabled = sorted(
            self.list_mounts(enabled_only=True),
            key=lambda r: len(r["mount_path"]),
            reverse=True,
        )
        for row in enabled:
            mp = row["mount_path"]
            if norm == mp:
                return row, "/"
            if norm.startswith(mp + "/"):
                return row, norm[len(mp):]
        return None

    def strip_mount_prefix(self, vfs_path: str) -> str:
        resolved = self.resolve_mount(vfs_path)
        if resolved is not None:
            return resolved[1]
        return normalize_rel_path(vfs_path)

    def full_vfs_path(self, mount: dict[str, Any], rel_path: str) -> str:
        rel = normalize_rel_path(rel_path)
        mp = mount["mount_path"].rstrip("/")
        return mp if rel == "/" else f"{mp}{rel}"

    # ---------------- Unified VFS operations (compatible with OpenList & FileOrganizer) ----------------

    async def ls(self, path: str = "/", *, per_page: int = 1000) -> list[dict[str, Any]]:
        norm = self._norm(path)
        enabled = self.list_mounts(enabled_only=True)
        resolved = self.resolve_mount(norm)
        if resolved is not None:
            mount, rel = resolved
            drv = self.get_driver(mount)
            items = await drv.ls(rel, per_page=per_page)
            return [
                {
                    "name": it.name,
                    "is_dir": it.is_dir,
                    "size": it.size,
                    "modified": it.modified,
                    "file_id": it.file_id,
                }
                for it in items
            ]

        # Virtual root / intermediate directory listing all mounted drives
        prefix = "" if norm == "/" else norm
        seen: dict[str, dict[str, Any]] = {}
        for row in enabled:
            mp = row["mount_path"]
            if prefix:
                if not mp.startswith(prefix + "/"):
                    continue
                tail = mp[len(prefix) + 1:]
            else:
                tail = mp.lstrip("/")
            if not tail:
                continue
            seg = tail.split("/", 1)[0]
            is_exact_mount = "/" not in tail
            spec = DRIVER_SPEC_MAP.get(row["driver"])
            if seg not in seen or is_exact_mount:
                entry: dict[str, Any] = {
                    "name": seg,
                    "is_dir": True,
                    "size": 0,
                    "modified": None,
                    "is_mount": is_exact_mount,
                }
                if is_exact_mount:
                    entry.update({
                        "storage_id": row["id"],
                        "storage_name": row["name"],
                        "driver": row["driver"],
                        "driver_label": spec.label if spec else row["driver"],
                        "tone": spec.tone if spec else "violet",
                        "icon_text": spec.icon_text if spec else row["driver"][:2].upper(),
                        "is_primary": bool(row.get("is_primary")),
                        "movie_dir": row.get("movie_dir") or "/影视/电影",
                        "tv_dir": row.get("tv_dir") or "/影视/电视剧",
                        "status": row.get("status") or "untested",
                        "mount_path": mp,
                    })
                seen[seg] = entry
        if norm != "/" and not seen:
            raise HTTPException(404, f"挂载目录不存在：{norm}")
        return list(seen.values())

    async def mkdir(self, path: str) -> None:
        norm = self._norm(path)
        resolved = self.resolve_mount(norm)
        if resolved is None:
            raise HTTPException(400, "请在已挂载的网盘目录内新建文件夹")
        mount, rel = resolved
        if rel == "/":
            return
        await self.get_driver(mount).mkdir(rel)

    async def rename(self, path: str, name: str) -> None:
        norm = self._norm(path)
        resolved = self.resolve_mount(norm)
        if resolved is None or resolved[1] == "/":
            raise HTTPException(400, "不能在文件管理中重命名网盘挂载点，请在「系统设置 → 连接」修改")
        mount, rel = resolved
        await self.get_driver(mount).rename(rel, name)

    async def move(self, src_dir: str, dst_dir: str, names: list[str]) -> list[str]:
        src_res = self.resolve_mount(self._norm(src_dir))
        dst_res = self.resolve_mount(self._norm(dst_dir))
        if src_res is None or dst_res is None:
            raise HTTPException(400, "源目录或目标目录不在已挂载网盘内")
        if src_res[0]["id"] != dst_res[0]["id"]:
            raise HTTPException(400, "暂不支持跨不同网盘直接移动文件")
        return await self.get_driver(src_res[0]).move(src_res[1], dst_res[1], names)

    async def move_task_finished(self, task_id: str) -> bool:
        # Check across active Quark/UC/OpenList instances if needed
        for drv in list(self._instances.values()):
            try:
                if await drv.move_task_finished(task_id):
                    return True
            except Exception:
                continue
        return True

    async def copy(self, src_dir: str, dst_dir: str, names: list[str]) -> None:
        src_res = self.resolve_mount(self._norm(src_dir))
        dst_res = self.resolve_mount(self._norm(dst_dir))
        if src_res is None or dst_res is None:
            raise HTTPException(400, "源目录或目标目录不在已挂载网盘内")
        if src_res[0]["id"] != dst_res[0]["id"]:
            raise HTTPException(400, "暂不支持跨不同网盘直接复制文件")
        await self.get_driver(src_res[0]).copy(src_res[1], dst_res[1], names)

    async def remove(self, path: str, names: list[str]) -> None:
        norm = self._norm(path)
        resolved = self.resolve_mount(norm)
        if resolved is None:
            raise HTTPException(400, "不能在文件管理中删除网盘挂载点，请在「系统设置 → 连接」删除")
        mount, rel = resolved
        await self.get_driver(mount).remove(rel, names)

    async def quark_mount(self, scope: PurePosixPath) -> QuarkMount | None:
        """Provide native QuarkMount binding for direct-FID fast organization & cleanup."""
        resolved = self.resolve_mount(str(scope))
        if resolved is None:
            return None
        mount, _ = resolved
        if mount["driver"] != "quark":
            return None
        raw_add = mount.get("addition")
        config = json.loads(raw_add) if isinstance(raw_add, str) else dict(raw_add or {})
        cookie = str(config.get("cookie") or "").strip()
        if not cookie:
            return None
        return QuarkMount(
            "native",
            str(mount["id"]),
            PurePosixPath(mount["mount_path"]),
            str(config.get("root_folder_id") or "0"),
            cookie,
        )

    async def capacity(self, storage_id: str) -> dict[str, Any]:
        mount = self.get_mount(storage_id)
        if mount is None:
            raise HTTPException(404, "网盘连接不存在")
        spec = DRIVER_SPEC_MAP.get(mount["driver"])
        cap: CapacityInfo = await self.get_driver(mount).capacity()
        return {
            **cap.to_dict(),
            "storage_id": mount["id"],
            "storage_name": mount["name"],
            "driver": mount["driver"],
            "driver_label": spec.label if spec else mount["driver"],
            "mount_path": mount["mount_path"],
        }

    # ---------------- Draft Testing & Live Directory Browsing (for Connection UI) ----------------

    def _build_draft_driver(
        self,
        driver_id: str,
        addition: dict[str, Any] | None,
        *,
        storage_id: str | None = None,
    ) -> BaseDriver:
        saved_add: dict[str, Any] | None = None
        saved_driver: str | None = None
        if storage_id:
            existing = self.get_mount(storage_id)
            if existing is not None:
                saved_driver = str(existing["driver"])
                raw = existing.get("addition")
                saved_add = json.loads(raw) if isinstance(raw, str) else dict(raw or {})
        merged = merge_addition(
            driver_id,
            addition,
            saved_add,
            saved_driver=saved_driver,
            require_fields=True,
        )
        return instantiate_driver(driver_id, merged, mount_id=storage_id or "draft")

    async def test_draft(
        self,
        driver_id: str,
        addition: dict[str, Any] | None,
        *,
        storage_id: str | None = None,
        persist_status: bool = False,
    ) -> dict[str, Any]:
        spec = get_driver_spec(driver_id)
        try:
            drv = self._build_draft_driver(driver_id, addition, storage_id=storage_id)
            res = await drv.test()
            if persist_status and storage_id:
                core.update_storage_status(storage_id, "work", "", time.time())
            return {**res, "driver": spec.id, "driver_label": spec.label}
        except HTTPException as exc:
            if persist_status and storage_id:
                core.update_storage_status(storage_id, "error", str(exc.detail), time.time())
            raise
        except Exception as exc:
            if persist_status and storage_id:
                core.update_storage_status(storage_id, "error", str(exc), time.time())
            raise HTTPException(502, f"{spec.label} 连接测试失败：{exc}")

    async def browse_draft(
        self,
        driver_id: str,
        addition: dict[str, Any] | None,
        *,
        path: str = "/",
        storage_id: str | None = None,
        dirs_only: bool = True,
    ) -> dict[str, Any]:
        drv = self._build_draft_driver(driver_id, addition, storage_id=storage_id)
        norm = normalize_rel_path(path)
        items = await drv.ls(norm)
        rows = [
            {
                "name": it.name,
                "is_dir": it.is_dir,
                "size": it.size,
                "path": f"/{it.name}" if norm == "/" else f"{norm}/{it.name}",
            }
            for it in items
            if (it.is_dir or not dirs_only)
        ]
        rows.sort(key=lambda r: (not r["is_dir"], r["name"].lower()))
        return {"path": norm, "items": rows}

    # ---------------- CRUD Validation Helpers ----------------

    def validate_mount_path_unique(self, mount_path: str, *, exclude_id: str | None = None) -> str:
        norm = normalize_mount_path(mount_path)
        for row in self.list_mounts():
            if exclude_id and row["id"] == exclude_id:
                continue
            if _paths_overlap(norm, row["mount_path"]):
                raise HTTPException(409, f"挂载路径「{norm}」与已有挂载「{row['mount_path']}」冲突或重叠")
        return norm


STORAGES = StorageManager()
