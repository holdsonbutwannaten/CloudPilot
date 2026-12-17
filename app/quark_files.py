"""Map the mounted path used in the file manager to Quark's file IDs."""

from collections import defaultdict
from pathlib import PurePosixPath
from typing import Any

from fastapi import HTTPException

from .clients import Quark, QuarkMount


class QuarkFiles:
    def __init__(self, mount: QuarkMount):
        self.mount = mount
        self.quark = Quark(mount.credential)
        self._listings: dict[PurePosixPath, dict[str, Any]] = {}
        self._dir_fids: dict[PurePosixPath, str] = {mount.path: mount.root_fid}
        self._versions: dict[PurePosixPath, int] = defaultdict(int)
        self._created_dirs: dict[PurePosixPath, dict[str, dict[str, Any]]] = defaultdict(dict)
        self._renamed_files: dict[PurePosixPath, dict[str, dict[str, Any]]] = defaultdict(dict)

    async def directory_fid(self, path: PurePosixPath) -> str:
        if path == self.mount.path:
            return self.mount.root_fid
        if not path.is_relative_to(self.mount.path):
            raise HTTPException(409, "目录不在此夸克挂载内")
        cached = self._dir_fids.get(path)
        if cached:
            return cached
        entry = self._listings.get(path.parent, {}).get(path.name)
        if not entry or not entry["is_dir"]:
            await self.ls(str(path.parent))
            cached = self._dir_fids.get(path)
            if cached:
                return cached
            entry = self._listings.get(path.parent, {}).get(path.name)
        if not entry or not entry["is_dir"]:
            raise HTTPException(404, "夸克目录已变更")
        self._dir_fids[path] = entry["fid"]
        return entry["fid"]

    async def binding(self, scope: PurePosixPath) -> tuple[str, ...]:
        return (self.mount.server, self.mount.id, str(self.mount.path), self.mount.root_fid,
                await self.directory_fid(scope))

    async def ls(self, path: str, *, per_page: int = 0) -> list[dict[str, Any]]:
        directory = PurePosixPath(path)
        start_version = self._versions[directory]
        items = await self.quark.ls(await self.directory_fid(directory))
        entries = {
            item["file_name"]: {
                "name": item["file_name"], "fid": str(item["fid"]), "size": item.get("size") or 0,
                "is_dir": bool(item.get("dir") or item.get("file_type") in (0, "0")),
                "modified": item.get("updated_at"), "created": item.get("created_at"),
            }
            for item in items if item.get("file_name") and item.get("fid")
        }
        for name, entry in entries.items():
            if entry["is_dir"]:
                self._dir_fids[directory / name] = entry["fid"]

        # Preserve newly created subdirectories that may not yet appear due to
        # concurrent ls() snapshots or Quark server eventual consistency.
        created = self._created_dirs.get(directory)
        if created:
            seen_fids = {entry["fid"] for entry in entries.values()}
            for name, entry in list(created.items()):
                if name in entries or entry["fid"] in seen_fids:
                    created.pop(name, None)
                else:
                    entries[name] = entry

        # If a concurrent rename mutated this directory while ls() was in flight,
        # keep the post-rename name so the stale snapshot cannot revert it.
        if self._versions[directory] != start_version:
            renamed = self._renamed_files.get(directory)
            if renamed:
                by_fid = {entry["fid"]: name for name, entry in entries.items()}
                for fid, entry in renamed.items():
                    old_name = by_fid.get(fid)
                    if old_name and old_name != entry["name"]:
                        entries.pop(old_name, None)
                        entries[entry["name"]] = entry

        self._listings[directory] = entries
        return list(entries.values())[:per_page or None]

    async def mkdir(self, path: str) -> None:
        directory = PurePosixPath(path)
        fid = await self.quark.mkdir(await self.directory_fid(directory.parent), directory.name)
        if not fid:
            raise HTTPException(502, "夸克未确认创建目录")
        fid_str = str(fid)
        entry = {
            "name": directory.name, "fid": fid_str, "size": 0, "is_dir": True,
            "modified": None, "created": None,
        }
        self._versions[directory.parent] += 1
        self._dir_fids[directory] = fid_str
        self._created_dirs[directory.parent][directory.name] = entry
        self._listings.setdefault(directory.parent, {})[directory.name] = entry

    def _file(self, path: PurePosixPath) -> dict[str, Any]:
        entry = self._listings.get(path.parent, {}).get(path.name)
        if not entry or entry["is_dir"]:
            raise HTTPException(409, "夸克文件已变更")
        return entry

    async def _resolve_file(self, path: PurePosixPath) -> dict[str, Any]:
        entry = self._listings.get(path.parent, {}).get(path.name)
        if not entry or entry["is_dir"]:
            await self.ls(str(path.parent))
            entry = self._listings.get(path.parent, {}).get(path.name)
        if not entry or entry["is_dir"]:
            raise HTTPException(409, "夸克文件已变更")
        return entry

    async def rename(self, path: str, name: str) -> None:
        source = PurePosixPath(path)
        entry = await self._resolve_file(source)
        await self.quark.rename(entry["fid"], name)
        updated = {**entry, "name": name}
        self._versions[source.parent] += 1
        self._renamed_files[source.parent][entry["fid"]] = updated
        siblings = self._listings.setdefault(source.parent, {})
        siblings.pop(source.name, None)
        siblings[name] = updated

    async def move(self, src_dir: str, dst_dir: str, names: list[str]) -> list[str]:
        src = PurePosixPath(src_dir)
        dst = PurePosixPath(dst_dir)
        entries = [await self._resolve_file(src / name) for name in names]
        fids = [entry["fid"] for entry in entries]
        dst_fid = await self.directory_fid(dst)
        task_id = await self.quark.start_move(fids, dst_fid)
        self._versions[src] += 1
        self._versions[dst] += 1
        renamed = self._renamed_files.get(src)
        if renamed:
            for fid in fids:
                renamed.pop(fid, None)
        return [task_id] if task_id else []

    async def move_task_finished(self, task_id: str) -> bool:
        return (await self.quark.task_info(task_id)).get("status") in (2, 3)
