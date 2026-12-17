"""Review and remove emptied source directories of a completed media organization."""

from __future__ import annotations

import asyncio
import re
from collections import defaultdict
from pathlib import PurePosixPath as Path
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from . import core
from .quark_files import QuarkFiles

if TYPE_CHECKING:
    from .file_organizer import OrganizeRun

_CLEAN_CONCURRENCY = 6
_DELETE_BATCH_SIZE = 50
_OPENLIST_SENTINEL = "openlist"

# Disposable leftover files frequently bundled in netdisk shares (posters/NFO/ads/tiny zips).
# Videos, subtitles (.srt/.ass/.vtt/...), hidden files, .txt notes, and large archives are never auto-deleted.
_JUNK_META_EXT = frozenset({
    ".nfo", ".xml", ".url", ".webloc", ".html", ".htm", ".lnk",
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".ico",
})
_JUNK_DOC_ARCHIVE_EXT = frozenset({
    ".zip", ".rar", ".7z", ".doc", ".docx", ".pdf",
})
_MAX_JUNK_META_BYTES = 10 * 1024 * 1024
_MAX_JUNK_ARCHIVE_BYTES = 5 * 1024 * 1024
_MAX_JUNK_FILES_PER_DIR = 15
_SCRAPER_META_RE = re.compile(
    r"(?i)(?:(?:-thumb|-fanart|-poster|poster|fanart|folder|clearlogo|landscape|banner|backdrop|logo)\.(?:jpg|jpeg|png|webp)|\.(?:nfo|xml))$"
)


def _is_disposable_junk(name: str, size: int) -> bool:
    if not name or name.startswith("."):
        return False
    suffix = Path(name).suffix.lower()
    if suffix in _JUNK_META_EXT:
        return 0 <= size <= _MAX_JUNK_META_BYTES
    if suffix in _JUNK_DOC_ARCHIVE_EXT:
        return 0 <= size <= _MAX_JUNK_ARCHIVE_BYTES
    return False


def _disposable_files(rows: list[dict[str, Any]], *, is_quark: bool) -> list[dict[str, Any]] | None:
    """Return all rows if the directory contains ONLY small disposable junk files; otherwise None."""
    if not rows:
        return []
    non_scraper_count = 0
    for row in rows:
        is_dir = bool(row.get("dir") or row.get("file_type") in (0, "0")) if is_quark else bool(row.get("is_dir"))
        if is_dir:
            return None
        name = str(row.get("file_name" if is_quark else "name") or "")
        size = int(row.get("size") or 0)
        if not _is_disposable_junk(name, size):
            return None
        if not _SCRAPER_META_RE.search(name):
            non_scraper_count += 1
            if non_scraper_count > _MAX_JUNK_FILES_PER_DIR:
                return None
    return rows


def source_directories(run: OrganizeRun, openlist) -> set[Path]:
    sources, targets = set(), set()
    for item in run.items:
        source = Path(item['original_path']).parent
        target = Path(item['new_path']).parent
        targets.update((target, *target.parents))
        if source != target:
            sources.update(p for p in (source, *source.parents) if run.scope in p.parents)
    subscriptions = [Path(openlist._norm(row['save_dir'])) for row in core.list_subscribe() if row.get('save_dir')]
    return {p for p in sources - targets if not any(p.is_relative_to(s) or s.is_relative_to(p) for s in subscriptions)}


async def storage_for(run: OrganizeRun, openlist):
    from .file_organizer import _quark_storage

    if run.status != 'completed':
        raise HTTPException(409, '请先完成文件整理')
    if run.quark_binding:
        storage, binding = await _quark_storage(openlist, run.scope)
        if storage is None or binding != run.quark_binding:
            raise HTTPException(409, '无法核实本次整理的夸克目录')
        return storage
    return openlist


def _by_depth(paths) -> list[list[Path]]:
    groups: dict[int, list[Path]] = defaultdict(list)
    for path in paths:
        groups[len(path.parts)].append(path)
    return [sorted(groups[depth]) for depth in sorted(groups, reverse=True)]


async def auto_clean(run: OrganizeRun, openlist, storage) -> dict[str, list[str]]:
    """Automatically remove verified-empty (or small-junk-only) source directories bottom-up after apply."""
    candidates = source_directories(run, openlist)
    if not candidates:
        return {'removed': [], 'retained': [], 'unverified': []}
    is_quark = isinstance(storage, QuarkFiles)
    if not is_quark and not callable(getattr(storage, 'remove', None)):
        return {'removed': [], 'retained': [], 'unverified': []}

    removed: list[str] = []
    retained: list[str] = []
    unverified: list[str] = []
    non_empty: set[Path] = set()
    limit = asyncio.Semaphore(_CLEAN_CONCURRENCY)

    for level_paths in _by_depth(candidates):
        if is_quark:
            fresh = QuarkFiles(storage.mount)

            async def inspect_quark(path: Path):
                async with limit:
                    try:
                        fid = await fresh.directory_fid(path)
                        rows = await fresh.quark.ls(fid)
                        if rows:
                            junk = _disposable_files(rows, is_quark=True)
                            if junk is not None:
                                junk_fids = [str(r['fid']) for r in junk if r.get('fid')]
                                if len(junk_fids) == len(junk):
                                    for i in range(0, len(junk_fids), _DELETE_BATCH_SIZE):
                                        await fresh.quark.delete(junk_fids[i:i + _DELETE_BATCH_SIZE])
                                    rows = await fresh.quark.ls(fid)
                        return path, fid, rows, None
                    except HTTPException as exc:
                        return path, None, None, exc.status_code
                    except Exception:
                        return path, None, None, 500

            inspected = await asyncio.gather(*(inspect_quark(p) for p in level_paths))
            empty_by_parent: dict[Path, list[tuple[Path, str]]] = defaultdict(list)
            for path, fid, rows, err in inspected:
                if err == 404:
                    continue
                if rows is None or fid is None:
                    unverified.append(str(path))
                    non_empty.add(path)
                    continue
                if rows:
                    non_empty.add(path)
                    has_direct_leftover = any(
                        (path / str(r.get('file_name') or '')) not in non_empty for r in rows
                    )
                    if has_direct_leftover:
                        retained.append(str(path))
                else:
                    empty_by_parent[path.parent].append((path, fid))

            for parent, entries in empty_by_parent.items():
                for start in range(0, len(entries), _DELETE_BATCH_SIZE):
                    chunk = entries[start:start + _DELETE_BATCH_SIZE]
                    fids = [fid for _, fid in chunk]
                    try:
                        ok = await fresh.quark.delete(fids)
                        parent_fid = await fresh.directory_fid(parent)
                        remaining_fids = {str(row.get('fid')) for row in await fresh.quark.ls(parent_fid)}
                        for path, fid in chunk:
                            if ok and fid not in remaining_fids:
                                removed.append(str(path))
                            else:
                                unverified.append(str(path))
                                non_empty.add(path)
                    except Exception:
                        for path, _ in chunk:
                            unverified.append(str(path))
                            non_empty.add(path)
        else:
            async def inspect_openlist(path: Path):
                async with limit:
                    try:
                        rows = await storage.ls(str(path), per_page=0)
                        if rows:
                            junk = _disposable_files(rows, is_quark=False)
                            if junk is not None:
                                junk_names = [str(r['name']) for r in junk if r.get('name')]
                                if len(junk_names) == len(junk):
                                    for i in range(0, len(junk_names), _DELETE_BATCH_SIZE):
                                        await storage.remove(str(path), junk_names[i:i + _DELETE_BATCH_SIZE])
                                    rows = await storage.ls(str(path), per_page=0)
                        return path, rows, None
                    except HTTPException as exc:
                        return path, None, exc.status_code
                    except Exception:
                        return path, None, 500

            inspected = await asyncio.gather(*(inspect_openlist(p) for p in level_paths))
            empty_by_parent_ol: dict[Path, list[Path]] = defaultdict(list)
            for path, rows, err in inspected:
                if err == 404:
                    continue
                if rows is None:
                    unverified.append(str(path))
                    non_empty.add(path)
                    continue
                if rows:
                    non_empty.add(path)
                    has_direct_leftover = any(
                        (path / str(r.get('name') or '')) not in non_empty for r in rows
                    )
                    if has_direct_leftover:
                        retained.append(str(path))
                else:
                    empty_by_parent_ol[path.parent].append(path)

            for parent, paths_in_parent in empty_by_parent_ol.items():
                for start in range(0, len(paths_in_parent), _DELETE_BATCH_SIZE):
                    chunk = paths_in_parent[start:start + _DELETE_BATCH_SIZE]
                    names = [p.name for p in chunk]
                    try:
                        await storage.remove(str(parent), names)
                        remaining_names = {str(r.get('name')) for r in await storage.ls(str(parent), per_page=0)}
                        for path in chunk:
                            if path.name not in remaining_names:
                                removed.append(str(path))
                            else:
                                unverified.append(str(path))
                                non_empty.add(path)
                    except Exception:
                        for path in chunk:
                            unverified.append(str(path))
                            non_empty.add(path)

    return {'removed': removed, 'retained': retained, 'unverified': unverified}


async def preview(run: OrganizeRun, openlist) -> dict[str, Any]:
    storage = await storage_for(run, openlist)
    directories = sorted(source_directories(run, openlist), key=lambda p: (-len(p.parts), p))
    eligible: dict[Path, str] = {}
    unreadable = 0
    limit = asyncio.Semaphore(_CLEAN_CONCURRENCY)
    is_quark = isinstance(storage, QuarkFiles)

    if is_quark:
        async def inspect(path: Path):
            async with limit:
                try:
                    fid = await storage.directory_fid(path)
                    return fid, await storage.quark.ls(fid)
                except Exception:
                    return None, None

        listings = await asyncio.gather(*(inspect(p) for p in directories))
        for path, (fid, rows) in zip(directories, listings):
            if rows is None or fid is None:
                unreadable += 1
            elif all(row.get('file_name') and row.get('fid') and
                     eligible.get(path / row['file_name']) == str(row['fid']) for row in rows):
                eligible[path] = fid
    else:
        async def inspect_ol(path: Path):
            async with limit:
                try:
                    return await storage.ls(str(path), per_page=0)
                except Exception:
                    return None

        listings = await asyncio.gather(*(inspect_ol(p) for p in directories))
        for path, rows in zip(directories, listings):
            if rows is None:
                unreadable += 1
            elif all(row.get('name') and (path / row['name']) in eligible for row in rows):
                eligible[path] = _OPENLIST_SENTINEL

    return {'directories': {str(p): fid for p, fid in eligible.items()}, 'unreadable': unreadable}


async def clean(run: OrganizeRun, openlist, selected: dict[str, str]) -> dict[str, list[str]]:
    storage = await storage_for(run, openlist)
    candidates = source_directories(run, openlist)
    removed, retained, unverified = [], [], []
    is_quark = isinstance(storage, QuarkFiles)

    valid_paths: list[Path] = []
    for raw_path in sorted(selected, key=lambda p: (-len(Path(p).parts), p)):
        path = Path(raw_path)
        if path not in candidates or str(path) != raw_path:
            retained.append(raw_path)
            continue
        valid_paths.append(path)

    limit = asyncio.Semaphore(_CLEAN_CONCURRENCY)
    for level_paths in _by_depth(valid_paths):
        if is_quark:
            # Re-resolve the full path at each depth level. A directory may have been moved or replaced since review.
            fresh = QuarkFiles(storage.mount)

            async def check_quark(path: Path):
                async with limit:
                    try:
                        fid = await fresh.directory_fid(path)
                        if fid != selected[str(path)] or await fresh.quark.ls(fid):
                            return path, None, 'retained'
                        return path, fid, 'ready'
                    except Exception:
                        return path, None, 'unverified'

            checked = await asyncio.gather(*(check_quark(p) for p in level_paths))
            by_parent: dict[Path, list[tuple[Path, str]]] = defaultdict(list)
            for path, fid, state in checked:
                if state == 'ready' and fid is not None:
                    by_parent[path.parent].append((path, fid))
                elif state == 'retained':
                    retained.append(str(path))
                else:
                    unverified.append(str(path))

            for parent, entries in by_parent.items():
                for start in range(0, len(entries), _DELETE_BATCH_SIZE):
                    chunk = entries[start:start + _DELETE_BATCH_SIZE]
                    fids = [fid for _, fid in chunk]
                    try:
                        ok = await fresh.quark.delete(fids)
                        parent_fid = await fresh.directory_fid(parent)
                        remaining = {str(row.get('fid')) for row in await fresh.quark.ls(parent_fid)}
                        for path, fid in chunk:
                            if ok and fid not in remaining:
                                removed.append(str(path))
                            else:
                                unverified.append(str(path))
                    except Exception:
                        unverified.extend(str(path) for path, _ in chunk)
        else:
            async def check_ol(path: Path):
                async with limit:
                    try:
                        if await storage.ls(str(path), per_page=1):
                            return path, 'retained'
                        return path, 'ready'
                    except Exception:
                        return path, 'unverified'

            checked = await asyncio.gather(*(check_ol(p) for p in level_paths))
            by_parent_ol: dict[Path, list[Path]] = defaultdict(list)
            for path, state in checked:
                if state == 'ready':
                    by_parent_ol[path.parent].append(path)
                elif state == 'retained':
                    retained.append(str(path))
                else:
                    unverified.append(str(path))

            for parent, entries in by_parent_ol.items():
                for start in range(0, len(entries), _DELETE_BATCH_SIZE):
                    chunk = entries[start:start + _DELETE_BATCH_SIZE]
                    try:
                        await storage.remove(str(parent), [p.name for p in chunk])
                        remaining = {str(r.get('name')) for r in await storage.ls(str(parent), per_page=0)}
                        for path in chunk:
                            if path.name not in remaining:
                                removed.append(str(path))
                            else:
                                unverified.append(str(path))
                    except Exception:
                        unverified.extend(str(path) for path in chunk)

    return {'removed': removed, 'retained': retained, 'unverified': unverified}
