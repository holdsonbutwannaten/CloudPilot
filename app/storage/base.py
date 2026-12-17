"""Core types, driver specification schema, and base abstractions for CloudPilot native storages."""
from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Literal

from fastapi import HTTPException

FieldType = Literal["string", "text", "password", "number", "bool", "select"]
DriverCategory = Literal["china", "international", "protocol", "local"]


@dataclass(frozen=True)
class FieldOption:
    label: str
    value: str


@dataclass(frozen=True)
class FieldSpec:
    name: str
    label: str
    type: FieldType = "string"
    required: bool = False
    default: Any = ""
    options: tuple[FieldOption, ...] = ()
    placeholder: str = ""
    help: str = ""
    secret: bool = False
    show_when: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "label": self.label,
            "type": self.type,
            "required": self.required,
            "default": self.default,
            "placeholder": self.placeholder,
            "help": self.help,
            "secret": self.secret,
        }
        if self.options:
            out["options"] = [{"label": o.label, "value": o.value} for o in self.options]
        if self.show_when:
            out["show_when"] = dict(self.show_when)
        return out


@dataclass(frozen=True)
class DriverSpec:
    id: str
    label: str
    category: DriverCategory
    category_label: str
    description: str
    default_mount: str
    tone: str
    icon_text: str
    fields: tuple[FieldSpec, ...]
    pansou_type: str = ""
    supports_capacity: bool = False
    supports_share_transfer: bool = False
    supports_ai_episode_transfer: bool = False
    origin_fields: tuple[str, ...] = ()

    def secret_field_names(self) -> set[str]:
        return {f.name for f in self.fields if f.secret}

    def default_addition(self) -> dict[str, Any]:
        return {f.name: f.default for f in self.fields}

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "category": self.category,
            "category_label": self.category_label,
            "description": self.description,
            "default_mount": self.default_mount,
            "tone": self.tone,
            "icon_text": self.icon_text,
            "pansou_type": self.pansou_type,
            "supports_capacity": self.supports_capacity,
            "supports_share_transfer": self.supports_share_transfer,
            "supports_ai_episode_transfer": self.supports_ai_episode_transfer,
            "fields": [f.to_dict() for f in self.fields],
        }


@dataclass(frozen=True)
class FileItem:
    name: str
    is_dir: bool
    size: int = 0
    modified: str | None = None
    file_id: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def to_vfs_dict(self, full_path: str) -> dict[str, Any]:
        return {
            "name": self.name,
            "is_dir": self.is_dir,
            "size": self.size,
            "modified": self.modified,
            "path": full_path,
            "file_id": self.file_id,
        }


@dataclass(frozen=True)
class CapacityInfo:
    available: bool
    total: int = 0
    used: int = 0
    free: int = 0
    percent: float = 0.0
    member_type: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"available": self.available}
        if self.available:
            out.update({
                "total": self.total,
                "used": self.used,
                "free": self.free,
                "percent": self.percent,
            })
            if self.member_type:
                out["member_type"] = self.member_type
        elif self.error:
            out["error"] = self.error
        return out


def normalize_rel_path(path: str) -> str:
    """Normalize a drive-internal POSIX path so it always starts with '/' and has no trailing '/' (except root)."""
    raw = (path or "/").replace("\\", "/").strip()
    parts = [seg for seg in raw.split("/") if seg and seg != "."]
    if any(seg == ".." for seg in parts):
        raise HTTPException(400, "路径不允许包含 ..")
    return "/" + "/".join(parts)


def split_parent_name(rel_path: str) -> tuple[str, str]:
    norm = normalize_rel_path(rel_path)
    if norm == "/":
        raise HTTPException(400, "不能对根目录执行此操作")
    p = PurePosixPath(norm)
    parent = str(p.parent)
    return (parent if parent.startswith("/") else "/" + parent), p.name


def join_rel(base: str, name: str) -> str:
    b = normalize_rel_path(base)
    n = (name or "").strip("/")
    if not n:
        return b
    return f"/{n}" if b == "/" else f"{b}/{n}"


def compute_capacity(total: int, used: int, *, member_type: str = "") -> CapacityInfo:
    total = max(0, int(total or 0))
    used = max(0, int(used or 0))
    free = max(total - used, 0)
    pct = round(used / total * 100, 1) if total else 0.0
    return CapacityInfo(
        available=True,
        total=total,
        used=used,
        free=free,
        percent=pct,
        member_type=member_type,
    )


class BaseDriver(ABC):
    """Unified async interface implemented by every native cloud drive / storage adapter."""

    driver_id: str = ""

    def __init__(self, config: dict[str, Any], *, mount_id: str = "", cache_ttl: int = 30) -> None:
        self.config = dict(config or {})
        self.mount_id = mount_id
        self.cache_ttl = max(0, int(cache_ttl or 0)) * 60

    def cfg(self, key: str, default: Any = "") -> Any:
        val = self.config.get(key)
        if val is None:
            return default
        if isinstance(val, str):
            return val.strip()
        return val

    @abstractmethod
    async def ls(self, rel_path: str = "/", *, per_page: int = 1000) -> list[FileItem]:
        """List directory contents at `rel_path` relative to this mount's root."""

    @abstractmethod
    async def mkdir(self, rel_path: str) -> None:
        """Create directory (and missing parents if appropriate) at `rel_path`."""

    @abstractmethod
    async def rename(self, rel_path: str, new_name: str) -> None:
        """Rename file or folder at `rel_path` to `new_name`."""

    @abstractmethod
    async def move(self, src_dir: str, dst_dir: str, names: list[str]) -> list[str]:
        """Move `names` from `src_dir` into `dst_dir`. Returns async task IDs if any."""

    async def copy(self, src_dir: str, dst_dir: str, names: list[str]) -> None:
        raise HTTPException(501, f"{self.driver_id} 驱动暂不支持云端复制操作")

    @abstractmethod
    async def remove(self, parent_dir: str, names: list[str]) -> None:
        """Delete or trash `names` inside `parent_dir`."""

    async def move_task_finished(self, task_id: str) -> bool:
        return True

    async def capacity(self) -> CapacityInfo:
        return CapacityInfo(available=False, error="当前网盘驱动暂不支持容量查询")

    async def save_share(self, url: str, pwd: str, dst_dir: str) -> tuple[bool, str]:
        raise HTTPException(501, f"{self.driver_id} 驱动暂不支持直接链接转存")

    def parse_share(self, url: str) -> tuple[str, str]:
        raise HTTPException(400, f"链接不是有效的 {self.driver_id} 分享链接")

    def get_quark_like_client(self) -> Any | None:
        """Return a Quark-compatible async client (for Quark & UC AI subscription pipeline)."""
        return None

    async def test(self) -> dict[str, Any]:
        items = await self.ls("/")
        cap = await self.capacity()
        return {
            "ok": True,
            "count": len(items),
            "folders": [i.name for i in items if i.is_dir][:20],
            "capacity": cap.to_dict(),
        }


class IdBasedDriver(BaseDriver):
    """Helper base class for ID-addressed cloud drives (Quark, UC, 115, Aliyun, 123, Tianyi, PikPak, GDrive, etc.)."""

    root_id_key: str = "root_folder_id"
    default_root_id: str = "0"

    def __init__(self, config: dict[str, Any], *, mount_id: str = "", cache_ttl: int = 30) -> None:
        super().__init__(config, mount_id=mount_id, cache_ttl=cache_ttl)
        self._id_cache: dict[str, tuple[float, str]] = {}
        self._cache_lock = asyncio.Lock()

    @property
    def root_id(self) -> str:
        val = str(self.cfg(self.root_id_key, self.default_root_id) or self.default_root_id)
        return val

    def _invalidate(self, rel_path: str | None = None) -> None:
        if rel_path is None:
            self._id_cache.clear()
            return
        norm = normalize_rel_path(rel_path)
        for key in list(self._id_cache):
            if key == norm or key.startswith(norm.rstrip("/") + "/"):
                self._id_cache.pop(key, None)

    @abstractmethod
    async def list_by_id(self, folder_id: str) -> list[FileItem]:
        """List direct children of `folder_id`."""

    @abstractmethod
    async def mkdir_by_id(self, parent_id: str, name: str) -> str:
        """Create folder `name` inside `parent_id` and return its new ID."""

    @abstractmethod
    async def rename_by_id(self, file_id: str, new_name: str, *, is_dir: bool = False) -> None:
        """Rename `file_id` to `new_name`."""

    @abstractmethod
    async def move_by_id(self, file_ids: list[str], to_parent_id: str) -> list[str]:
        """Move `file_ids` into `to_parent_id`."""

    @abstractmethod
    async def remove_by_id(self, file_ids: list[str]) -> None:
        """Delete/trash `file_ids`."""

    async def resolve_dir_id(self, rel_path: str, *, create: bool = False) -> str:
        norm = normalize_rel_path(rel_path)
        if norm == "/":
            return self.root_id
        now = time.monotonic()
        cached = self._id_cache.get(norm)
        if cached and (now - cached[0]) < max(self.cache_ttl, 30):
            return cached[1]
        cur_id = self.root_id
        cur_path = ""
        for seg in norm.strip("/").split("/"):
            cur_path = f"{cur_path}/{seg}"
            seg_cached = self._id_cache.get(cur_path)
            if seg_cached and (now - seg_cached[0]) < max(self.cache_ttl, 30):
                cur_id = seg_cached[1]
                continue
            items = await self.list_by_id(cur_id)
            match = next((it for it in items if it.is_dir and it.name == seg and it.file_id), None)
            if match is None:
                if not create:
                    raise HTTPException(404, f"目录不存在：{cur_path}")
                new_id = await self.mkdir_by_id(cur_id, seg)
                if not new_id:
                    items = await self.list_by_id(cur_id)
                    match = next((it for it in items if it.is_dir and it.name == seg and it.file_id), None)
                    if match is None:
                        raise HTTPException(502, f"未确认创建目录：{cur_path}")
                    new_id = match.file_id
                cur_id = new_id
            else:
                cur_id = match.file_id
            self._id_cache[cur_path] = (time.monotonic(), cur_id)
        return cur_id

    async def resolve_entry(self, rel_path: str) -> tuple[str, FileItem]:
        parent_path, name = split_parent_name(rel_path)
        parent_id = await self.resolve_dir_id(parent_path, create=False)
        items = await self.list_by_id(parent_id)
        match = next((it for it in items if it.name == name and it.file_id), None)
        if match is None:
            raise HTTPException(404, f"文件或目录不存在：{rel_path}")
        return parent_id, match

    async def ls(self, rel_path: str = "/", *, per_page: int = 1000) -> list[FileItem]:
        norm = normalize_rel_path(rel_path)
        folder_id = await self.resolve_dir_id(norm, create=False)
        items = await self.list_by_id(folder_id)
        now = time.monotonic()
        for it in items:
            if it.is_dir and it.file_id:
                self._id_cache[join_rel(norm, it.name)] = (now, it.file_id)
        return items[:per_page] if per_page > 0 else items

    async def mkdir(self, rel_path: str) -> None:
        await self.resolve_dir_id(rel_path, create=True)

    async def rename(self, rel_path: str, new_name: str) -> None:
        _, item = await self.resolve_entry(rel_path)
        await self.rename_by_id(item.file_id, new_name, is_dir=item.is_dir)
        self._invalidate(rel_path)

    async def move(self, src_dir: str, dst_dir: str, names: list[str]) -> list[str]:
        if not names:
            return []
        src_id = await self.resolve_dir_id(src_dir, create=False)
        dst_id = await self.resolve_dir_id(dst_dir, create=True)
        items = await self.list_by_id(src_id)
        by_name = {it.name: it for it in items if it.file_id}
        missing = [n for n in names if n not in by_name]
        if missing:
            raise HTTPException(404, f"源条目不存在：{', '.join(missing[:3])}")
        ids = [by_name[n].file_id for n in names]
        tasks = await self.move_by_id(ids, dst_id)
        self._invalidate(src_dir)
        self._invalidate(dst_dir)
        return tasks

    async def remove(self, parent_dir: str, names: list[str]) -> None:
        if not names:
            return
        parent_id = await self.resolve_dir_id(parent_dir, create=False)
        items = await self.list_by_id(parent_id)
        by_name = {it.name: it for it in items if it.file_id}
        ids = [by_name[n].file_id for n in names if n in by_name]
        if not ids:
            raise HTTPException(404, f"条目不存在：{', '.join(names[:3])}")
        await self.remove_by_id(ids)
        self._invalidate(parent_dir)
