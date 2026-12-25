#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CloudPilot API —— 网盘媒体中心（无下载器、无工作流、无插件）。"""
from __future__ import annotations

import asyncio
import json
import hashlib
import hmac
import logging
from logging.handlers import RotatingFileHandler
import os
import platform
import re
import socket
import subprocess
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Literal, Optional

_BOOT_TIME = time.time()


def _fmt_bytes(n: float) -> str:
    if not n or n <= 0:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if n < 1024 or unit == "PB":
            return f"{n:.2f} {unit}" if unit in ("GB", "TB", "MB") else f"{int(n)} {unit}"
        n /= 1024
    return f"{n:.2f} PB"


def _time_ago(ts: float) -> str:
    diff = max(0, int(time.time() - ts))
    if diff < 60:
        return "刚刚"
    if diff < 3600:
        return f"{diff // 60} 分钟前"
    if diff < 86400:
        return f"{diff // 3600} 小时前"
    return f"{diff // 86400} 天前"


def _parse_iso_ts(s: Any) -> float:
    if not s or not isinstance(s, str):
        return 0.0
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def get_system_metrics() -> dict[str, Any]:
    # OS Name
    os_name = ""
    try:
        if Path("/etc/os-release").exists():
            txt = Path("/etc/os-release").read_text("utf-8", errors="ignore")
            m = re.search(r'^PRETTY_NAME=["\']?([^"\'\n]+)', txt, re.M)
            if m:
                os_name = m.group(1)
    except Exception:
        pass
    if not os_name:
        os_name = f"{platform.system()} {platform.release()}"

    # Uptime
    uptime_sec = int(time.time() - _BOOT_TIME)
    try:
        if Path("/proc/uptime").exists():
            uptime_sec = int(float(Path("/proc/uptime").read_text().split()[0]))
    except Exception:
        pass
    days = uptime_sec // 86400
    hours = (uptime_sec % 86400) // 3600
    mins = (uptime_sec % 3600) // 60

    # Memory
    mem_total = 8 * 1024**3
    mem_avail = 6 * 1024**3
    mem_cached = 2 * 1024**3
    mem_used = 1 * 1024**3
    try:
        if Path("/proc/meminfo").exists():
            info: dict[str, int] = {}
            for line in Path("/proc/meminfo").read_text().splitlines():
                parts = line.split(":")
                if len(parts) == 2:
                    k = parts[0].strip()
                    v = int(parts[1].strip().split()[0]) * 1024
                    info[k] = v
            mem_total = info.get("MemTotal", mem_total)
            mem_avail = info.get("MemAvailable", info.get("MemFree", mem_avail))
            mem_cached = info.get("Cached", 0) + info.get("Buffers", 0) + info.get("SReclaimable", 0)
            mem_used = max(0, mem_total - mem_avail)
        elif platform.system() == "Darwin":
            total_out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip()
            mem_total = int(total_out)
            vm_out = subprocess.check_output(["vm_stat"], text=True)
            ps_m = re.search(r"page size of (\d+) bytes", vm_out)
            page_size = int(ps_m.group(1)) if ps_m else 16384
            pages: dict[str, int] = {}
            for line in vm_out.splitlines()[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    v_clean = re.sub(r"[^\d]", "", v)
                    if v_clean:
                        pages[k.strip()] = int(v_clean)
            active = (pages.get("Pages active", 0) + pages.get("Pages wired down", 0)) * page_size
            cached = (pages.get("File-backed pages", 0) + pages.get("Pages purgeable", 0)) * page_size
            mem_used = min(mem_total, active)
            mem_cached = min(mem_total, cached)
            mem_avail = max(0, mem_total - mem_used)
    except Exception:
        pass
    mem_pct = round(mem_used / mem_total * 100, 1) if mem_total else 0.0

    # CPU & Load
    try:
        l1, l5, l15 = os.getloadavg()
    except Exception:
        l1, l5, l15 = 0.5, 0.5, 0.5
    cores = os.cpu_count() or 4
    cpu_pct = max(1, min(100, round(l1 / cores * 100)))

    return {
        "hostname": socket.gethostname() or "cloudpilot",
        "os": os_name,
        "uptime_sec": uptime_sec,
        "uptime_str": f"{days}天 {hours}小时 {mins}分",
        "version": "v0.3.1",
        "memory": {
            "total": mem_total,
            "used": mem_used,
            "cached": mem_cached,
            "available": mem_avail,
            "percent": mem_pct,
        },
        "cpu": {
            "percent": cpu_pct,
            "load1": round(l1, 1),
            "load5": round(l5, 1),
            "load15": round(l15, 1),
        },
    }

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import ai, ai_subscriptions, core, file_organizer, organize_cleanup
from .ai_subscriptions import subscription_identity as _subscription_identity
from .clients import (
    OL, PANSOU, QUARK, TMDB, VIDEO_EXT,
    OpenList, PanSou, Quark, clean_tmdb_episodes, parse_share, strip_openlist_mount,
)
from .naming import SUB_EXT, clean_title, plan_item, safe, season_directory, standard_media_filename
from .storage import (
    DRIVER_SPEC_MAP,
    STORAGES,
    get_driver_spec,
    merge_addition,
    normalize_media_dir,
    normalize_rel_path,
    public_mount,
)
from .subscription_library import BatchTransferItem, SubscriptionLibrary
from .subscription_state import public_episode

_LOG = logging.getLogger(__name__)
_DEFAULT_OL = OL
_DEFAULT_QUARK = QUARK


def _active_vfs():
    """Use native StorageManager unless a test monkeypatched OL or legacy OpenList is configured without native mounts."""
    if OL is not _DEFAULT_OL:
        return OL
    if core.list_storages() or core.get_setting("storages_migrated"):
        return STORAGES
    ol_url = str(core.get_setting("openlist_url") or "").strip()
    ol_pass = str(core.get_setting("openlist_pass") or "").strip()
    if ol_pass or (ol_url and ol_url != core.DEFAULTS["openlist_url"]):
        return OL
    return STORAGES


def _resolve_subscription_mount(sub: dict[str, Any] | None = None, storage_id: str | None = None) -> dict[str, Any] | None:
    sid = (storage_id if storage_id is not None else (sub or {}).get("storage_id") or "").strip()
    if sid:
        return STORAGES.get_mount(sid)
    return STORAGES.primary_mount()


def _quark_client_for_mount(mount: dict[str, Any] | None):
    if QUARK is not _DEFAULT_QUARK:
        return QUARK
    if mount is not None and mount.get("driver") == "quark":
        drv = STORAGES.get_driver(mount)
        client = drv.get_quark_like_client()
        if client is not None:
            return client
    return QUARK


def _detect_share_driver(url: str) -> str:
    low = (url or "").lower()
    if "pan.quark.cn/" in low:
        return "quark"
    if "pan.baidu.com/" in low:
        return "baidu"
    if "alipan.com/" in low or "aliyundrive.com/" in low:
        return "aliyun"
    return ""


def _resolve_transfer_mount(url: str, storage_id: str = "") -> dict[str, Any] | None:
    if storage_id:
        mount = STORAGES.get_mount(storage_id)
        if mount is None:
            raise HTTPException(404, "指定的目标网盘不存在")
        if mount.get("disabled"):
            raise HTTPException(400, f"目标网盘「{mount['name']}」已禁用")
        return mount
    driver = _detect_share_driver(url)
    if driver:
        return STORAGES.find_mount_by_driver(driver)
    return STORAGES.primary_mount()


def _annotate_subscription(sub: dict[str, Any]) -> dict[str, Any]:
    out = dict(sub)
    sid = str(out.get("storage_id") or "").strip()
    mount = STORAGES.get_mount(sid) if sid else STORAGES.primary_mount()
    if mount is not None:
        spec = DRIVER_SPEC_MAP.get(mount["driver"])
        out["storage_id"] = mount["id"]
        out["storage_name"] = mount["name"]
        out["storage_driver"] = mount["driver"]
        out["storage_driver_label"] = spec.label if spec else mount["driver"]
        out["storage_mount_path"] = mount["mount_path"]
        raw_dir = str(out.get("save_dir") or "")
        out["full_save_dir"] = STORAGES.full_vfs_path(mount, strip_openlist_mount(raw_dir)) if raw_dir else mount["mount_path"]
    else:
        out["storage_id"] = sid
        out["storage_name"] = ""
        out["storage_driver"] = ""
        out["storage_driver_label"] = ""
        out["storage_mount_path"] = ""
        out["full_save_dir"] = str(out.get("save_dir") or "")
    return out


def issue_token(user: str, token_version: int | None = None) -> str:
    exp = int(time.time()) + 7 * 86400
    if token_version is None:
        record = core.get_user_by_username(user)
        ver = int(record["token_version"]) if record else 1
    else:
        ver = int(token_version)
    raw = f"{user}:{exp}:{ver}"
    secret = core.signing_secret()
    sig = hmac.new(secret.encode(), raw.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{raw}:{sig}"


def _resolve_user_from_token(token: str) -> dict[str, Any]:
    parts = token.split(":")
    if len(parts) == 4:
        user, exp, ver_s, sig = parts
        try:
            expires = int(exp)
            ver = int(ver_s)
        except ValueError:
            raise HTTPException(401, "无效的令牌")
        raw = f"{user}:{exp}:{ver_s}"
    elif len(parts) == 3:
        # Backwards compatibility for pre-upgrade tokens (valid while token_version == 1)
        user, exp, sig = parts
        try:
            expires = int(exp)
        except ValueError:
            raise HTTPException(401, "无效的令牌")
        ver = 1
        raw = f"{user}:{exp}"
    else:
        raise HTTPException(401, "无效的令牌")

    secret = core.signing_secret()
    want = hmac.new(secret.encode(), raw.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(sig.encode(), want.encode()) or expires < time.time():
        raise HTTPException(401, "令牌已过期")

    record = core.get_user_by_username(user)
    if record is None:
        raise HTTPException(401, "账号不存在或已失效")
    if not record["enabled"]:
        raise HTTPException(401, "该账号已被禁用")
    if int(record["token_version"]) != ver:
        raise HTTPException(401, "登录已失效，请重新登录")
    if float(record.get("last_login") or 0) <= 0:
        issued_at = expires - 7 * 86400
        record["last_login"] = core.touch_user_last_login_if_empty(
            record["id"], issued_at if issued_at > 0 else time.time()
        )
    return record


def verify_token(token: str) -> str:
    return str(_resolve_user_from_token(token)["username"])


async def current_user_record(request: Request) -> dict[str, Any]:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return _resolve_user_from_token(auth[7:].strip())
    api_key = str(core.get_setting("api_key") or "")
    if api_key and hmac.compare_digest(request.headers.get("x-api-key", "").encode(), api_key.encode()):
        return core.ensure_initial_admin()
    raise HTTPException(401, "未认证")


async def current_user(request: Request) -> str:
    return str((await current_user_record(request))["username"])


async def require_admin(user: dict[str, Any] = Depends(current_user_record)) -> dict[str, Any]:
    if user.get("role") != "admin":
        raise HTTPException(403, "需要管理员权限")
    return user


# ---------------------------------------------------------------- 后台调度

def _queue_subscription(sid: int) -> str:
    status = core.queue_subscribe(sid)
    if status is None:
        raise HTTPException(404, "订阅不存在")
    wake = getattr(app.state, "subscription_wake", None)
    if wake is not None:
        wake.set()
    return status


async def subscribe_loop(wake: asyncio.Event) -> None:
    while True:
        wake.clear()
        try:
            job = core.claim_subscribe()
            if job:
                await run_claimed_subscription(job)
                continue
            await asyncio.wait_for(wake.wait(), timeout=15)
        except TimeoutError:
            pass
        except Exception as exc:
            _LOG.warning("Subscription worker could not finish this pass (%s)", type(exc).__name__)
            await asyncio.sleep(5)


def _media_kind(kind: str) -> str:
    return "tv" if kind in ("tv", "电视剧") else "movie"


def _subscription_dir(
    title: str, year: str, kind: str, season: int, mount: dict[str, Any] | None = None,
) -> str:
    folder = safe(f"{title} ({year})" if year else title)
    if mount is not None:
        base = normalize_media_dir(
            mount.get("movie_dir") if kind == "movie" else mount.get("tv_dir"),
            "/影视/电影" if kind == "movie" else "/影视/电视剧",
        )
    else:
        base = "/影视/电影" if kind == "movie" else "/影视/电视剧"
    prefix = "" if base == "/" else base.rstrip("/")
    if kind == "movie":
        return f"{prefix}/{folder}"
    return f"{prefix}/{folder}/{season_directory(season)}"


async def _subscription_target(sub: dict[str, Any]) -> tuple[ai_subscriptions.MediaTarget, bool]:
    kind = _media_kind(sub.get("media_type") or "tv")
    title, season = _subscription_identity(sub["keyword"], kind, sub.get("season", -1))
    year = str(sub.get("year") or "")
    tmdb_id = int(sub.get("tmdb_id") or 0)
    aliases: tuple[str, ...] = ()
    aired = []
    has_schedule = False
    if not tmdb_id:
        try:
            hits = await TMDB.search_multi(title)
            def title_key(text: str) -> str:
                return re.sub(r"[\W_]+", "", text.casefold())

            exact = [hit for hit in hits if hit.get("media") == kind
                     and (not year or hit.get("year") == year)
                     and any(title_key(str(hit.get(key) or "")) == title_key(title)
                             for key in ("title", "original_title"))]
            if len(exact) == 1:
                tmdb_id = int(exact[0]["id"])
                aliases = tuple(str(exact[0][key]) for key in ("title", "original_title") if exact[0].get(key))
                year = year or str(exact[0].get("year") or "")
        except Exception as exc:
            _LOG.debug("Could not look up TMDB for subscription %d (%s)", sub["id"], type(exc).__name__)
    if tmdb_id:
        metadata = TMDB.detail(kind, tmdb_id)
        if kind == "tv":
            detail, schedule = await asyncio.gather(metadata, TMDB.season_detail(tmdb_id, season), return_exceptions=True)
            if isinstance(schedule, dict):
                episodes = annotate_season_episodes(schedule.get("episodes") or [])
                aired = [ep for ep in episodes if ep["aired"] and ep.get("episode_number")]
                has_schedule = bool(aired or any(ep.get("air_date") for ep in episodes))
        else:
            detail, = await asyncio.gather(metadata, return_exceptions=True)
        if isinstance(detail, dict):
            aliases = tuple(dict.fromkeys((
                *aliases, *(str(detail[key]) for key in ("title", "original_title") if detail.get(key)),
            )))
            year = year or str(detail.get("year") or "")
        runtime = int(detail.get("runtime") or 0) if isinstance(detail, dict) else 0
    else:
        runtime = 0
    return ai_subscriptions.MediaTarget(title, year, kind, season, tuple(aired), aliases, runtime=runtime), has_schedule


async def _reconcile_subscription_files(
    sid: int, target: ai_subscriptions.MediaTarget, save_dir: str, scoped: bool,
    *, quark_client: Any = None,
) -> str:
    q = quark_client or QUARK
    target_id = ""
    try:
        target_id = await q.resolve_fid(save_dir, create=False)
        files = await q.ls(target_id)
    except HTTPException as exc:
        if exc.status_code != 404 or target_id:
            _LOG.debug("Could not list subscription %d directory (%s)", sid, exc.status_code)
            return ""
        files = []
    except Exception as exc:
        _LOG.debug("Could not list subscription %d directory (%s)", sid, type(exc).__name__)
        return ""
    existing = {
        str(item["fid"]): item for item in files
        if item.get("fid") and not item.get("dir") and item.get("file_type") not in (0, "0")
        and Path(str(item.get("file_name") or "")).suffix.lower() in VIDEO_EXT
        and (target.kind != "tv" or ai_subscriptions.matches_season(str(item["file_name"]), target.season))
    }
    rows = {item["episode_number"]: item for item in core.episodes.list(sid) if item["season"] == target.season}
    kept_ids = set()
    for number, row in rows.items():
        file_id = row.get("file_id")
        if file_id and (row.get("pending") or row.get("cleanup")):
            kept_ids.add(file_id)
        elif file_id in existing:
            kept_ids.add(file_id)
            file_obj = existing[file_id]
            res, _ = ai_subscriptions.quality(file_obj)
            updates: dict[str, Any] = {
                "target_id": target_id,
                "target_dir": save_dir,
                "file_name": file_obj["file_name"],
                "size": int(file_obj.get("size") or row.get("size") or 0),
                "duration": int(file_obj.get("duration") or row.get("duration") or 0),
                "width": int(file_obj.get("video_width") or file_obj.get("width") or row.get("width") or 0),
                "height": int(file_obj.get("video_height") or file_obj.get("height") or row.get("height") or 0),
            }
            if res is not None:
                updates["resolution"] = res
            core.episodes.update(sid, target.season, number, **updates)
            if file_obj["file_name"] != row.get("file_name"):
                core.episodes.update_history_filename(
                    sid, target.season, number, file_id, file_obj["file_name"], save_dir,
                )
        elif file_id:
            core.episodes.update(sid, target.season, number, state="missing", file_id="", file_name="",
                                 resolution=None, size=0, duration=0, width=0, height=0,
                                 watermark="unknown", source_url="", source_title="",
                                 source_ref=None, user_marked=False)
    recognized: dict[int, list[tuple[str, dict, int | None, str]]] = {}
    for file_id, file in existing.items():
        filename = str(file["file_name"])
        if file_id in kept_ids or (not scoped and not ai_subscriptions.has_title(filename, target)):
            continue
        if target.kind == "tv" and target.episodes:
            number = match_video_to_episode(filename, list(target.episodes), target.season)
        else:
            duration = int(file.get("duration") or 0)
            if (target.kind == "movie" and scoped and not ai_subscriptions.has_title(filename, target)
                    and 0 < duration < 1200):
                number = 0
            else:
                number = ai_subscriptions.existing_episode_number(filename, target, scoped=scoped)
        if number:
            resolution, watermark = ai_subscriptions.quality(file)
            if resolution is None or resolution >= 1080:
                recognized.setdefault(number, []).append((file_id, file, resolution, watermark))
    recognized_at = time.time()
    for number, choices in recognized.items():
        row = rows.get(number) or {}
        if row.get("file_id") in kept_ids or row.get("pending") or row.get("cleanup"):
            continue
        file_id, file, resolution, watermark = max(
            choices, key=lambda item: ai_subscriptions.quality_rank(
                item[2], item[3], int(item[1].get("size") or 0),
                float(item[1].get("fps") or 0.0), int(item[1].get("duration") or 0),
            ),
        )
        core.episodes.update(sid, target.season, number, recognized_at=recognized_at,
                             state="saved", target_id=target_id, target_dir=save_dir,
                             file_id=file_id, file_name=file["file_name"], original_name=file["file_name"],
                             resolution=resolution, size=file.get("size") or 0,
                             duration=int(file.get("duration") or 0),
                             width=int(file.get("video_width") or file.get("width") or 0),
                             height=int(file.get("video_height") or file.get("height") or 0),
                             watermark=watermark)
    return target_id


def _episode_file_fingerprint(file_name: str, size: int) -> tuple[str, int] | None:
    if not file_name or not size or size <= 0:
        return None
    stem = ai_subscriptions._COPY_SUFFIX.sub("", Path(file_name).stem).strip()
    key = ai_subscriptions._show_key(stem)
    return (key, int(size)) if key else None


def _candidate_upgrades(
    stored: dict[str, Any],
    candidate: ai_subscriptions.Candidate,
    *,
    kind: str = "tv",
    expected_runtime: int = 0,
) -> tuple[bool, str]:
    if not ai_subscriptions.duration_compatible(candidate.duration, expected_runtime):
        return False, ""
    if not stored.get("file_id"):
        return True, ""
    if not ai_subscriptions.replacement_compatible(
        int(stored.get("duration") or 0),
        int(stored.get("width") or 0),
        int(stored.get("height") or 0),
        candidate.duration,
        candidate.width,
        candidate.height,
        kind=kind,
    ):
        return False, ""
    if stored.get("watermark") == "watermarked":
        if candidate.watermark == "clean" and (candidate.resolution or 0) >= (stored.get("resolution") or 0):
            return True, "watermark"
        return False, ""
    if (stored.get("resolution") or 0) < 2160:
        if (candidate.resolution or 0) >= 2160 and candidate.watermark != "watermarked":
            return True, "upgrade_4k"
    return False, ""


def _is_duplicate_media(
    candidate: ai_subscriptions.Candidate,
    episode_number: int,
    used_media: list[tuple[int, str, int, int]],
    sibling_sigs: set[tuple[int, int]],
) -> bool:
    if candidate.size <= 0 or candidate.duration < 60:
        return False
    if candidate.size >= 10_000_000 and (candidate.size, candidate.duration) in sibling_sigs:
        return True
    for ep_no, share_id, dur, sz in used_media:
        if ep_no == episode_number or dur != candidate.duration or sz <= 0:
            continue
        if sz == candidate.size and candidate.size >= 10_000_000:
            return True
        if share_id and share_id == candidate.share_id and dur >= 120 and abs(sz - candidate.size) <= 65536:
            return True
    return False


async def _run_cloud_drive_subscribe(
    sub: dict[str, Any],
    mount: dict[str, Any],
    target: ai_subscriptions.MediaTarget,
    save_dir: str,
    requested: set[int] | None,
    include: list[str],
    exclude: list[str],
    progress: Any,
    deadline: float,
) -> tuple[str, str, set[int] | None]:
    """Subscription execution for non-Quark native cloud drives (Baidu / Aliyun) via PanSou + native share save."""
    global _dash_cache
    sid = sub["id"]
    driver_id = str(mount["driver"])
    drv = STORAGES.get_driver(mount)
    spec = DRIVER_SPEC_MAP.get(driver_id)
    label = spec.label if spec else driver_id

    # Reconcile existing videos in target directory
    try:
        items = await drv.ls(save_dir)
    except HTTPException:
        items = []
    except Exception:
        items = []
    videos = [
        it for it in items
        if not it.is_dir and Path(it.name).suffix.lower() in VIDEO_EXT
    ]
    if target.kind == "movie" and videos:
        best_v = max(videos, key=lambda x: x.size)
        core.episodes.update(
            sid, target.season, 1,
            state="saved", target_dir=save_dir, file_id=best_v.file_id or best_v.name,
            file_name=best_v.name, original_name=best_v.name, size=best_v.size,
        )
        return "success", "", requested

    # Build search queries for PanSou
    queries: list[str] = []
    if target.kind == "tv" and target.season > 0:
        cn = _CN_NUM.get(target.season, str(target.season))
        queries.append(f"{target.title} 第{cn}季")
        if cn != str(target.season):
            queries.append(f"{target.title} 第{target.season}季")
        queries.append(target.title)
    elif target.kind == "tv" and target.season == 0:
        queries.append(f"{target.title} 特别篇")
        queries.append(target.title)
    else:
        if target.year:
            queries.append(f"{target.title} {target.year}")
        queries.append(target.title)

    uniq_q: list[str] = []
    for q_str in queries:
        if q_str and q_str not in uniq_q:
            uniq_q.append(q_str)

    progress("searching", 0, len(uniq_q))
    candidates: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for idx, q_str in enumerate(uniq_q[:3], 1):
        try:
            async with asyncio.timeout_at(min(deadline, asyncio.get_running_loop().time() + 45)):
                res = await PANSOU.search(q_str, [driver_id], include, exclude)
        except Exception:
            continue
        merged = (res or {}).get("merged_by_type") or {}
        for arr in merged.values():
            for it in arr or []:
                url = str(it.get("url") or "").strip()
                if not url or url in seen_urls or core.task_exists(url):
                    continue
                if _detect_share_driver(url) != driver_id:
                    continue
                seen_urls.add(url)
                cand = dict(it)
                cand["score"] = score_quark_candidate(cand, target.title, target.year, target.kind, target.season)
                cand["headline"] = _clean_headline(cand.get("title") or cand.get("note") or target.title)
                candidates.append(cand)
        progress("searching", idx, len(uniq_q))

    if not candidates:
        return "pending", f"暂未在 PanSou 找到匹配的{label}资源", requested

    candidates.sort(key=lambda c: c["score"], reverse=True)
    progress("transferring", 0, 1)
    last_err = f"未能成功转存到{label}"
    for cand in candidates[:10]:
        url = str(cand.get("url") or "")
        pwd = str(cand.get("password") or "")
        headline = str(cand.get("headline") or target.title)
        try:
            ok, msg = await drv.save_share(url, pwd, save_dir)
            tid = core.add_task(url, pwd, headline, "subscribe", sid)
            if tid is not None:
                core.update_task(tid, "success" if ok else "pending", msg)
            if ok:
                _dash_cache = None
                core.update_subscribe(sid, best_title=headline, best_url=url)
                # Refresh destination directory to record saved episodes
                try:
                    saved_items = await drv.ls(save_dir)
                    saved_vids = [it for it in saved_items if not it.is_dir and Path(it.name).suffix.lower() in VIDEO_EXT]
                    if target.kind == "movie" and saved_vids:
                        v = max(saved_vids, key=lambda x: x.size)
                        core.episodes.update(
                            sid, target.season, 1,
                            state="saved", target_dir=save_dir, file_id=v.file_id or v.name,
                            file_name=v.name, original_name=v.name, size=v.size,
                            source_url=url, source_title=headline,
                        )
                    elif target.kind == "tv":
                        for v in saved_vids:
                            ep_no = (
                                match_video_to_episode(v.name, list(target.episodes), target.season)
                                if target.episodes
                                else ai_subscriptions.existing_episode_number(v.name, target, scoped=True)
                            )
                            if ep_no:
                                core.episodes.update(
                                    sid, target.season, ep_no,
                                    state="saved", target_dir=save_dir, file_id=v.file_id or v.name,
                                    file_name=v.name, original_name=v.name, size=v.size,
                                    source_url=url, source_title=headline,
                                )
                except Exception:
                    pass
                progress("transferring", 1, 1)
                return "success", "", requested
            last_err = msg or last_err
        except HTTPException as exc:
            last_err = str(exc.detail)
        except Exception as exc:
            last_err = str(exc)
    return "pending", last_err, requested


async def run_subscribe(sub: dict[str, Any]) -> tuple[str, str, set[int] | None]:
    global _dash_cache
    sid = sub["id"]
    include = [word.strip() for word in (sub.get("include_words") or "").split(",") if word.strip()]
    exclude = [word.strip() for word in (sub.get("exclude_words") or "").split(",") if word.strip()]
    mount = _resolve_subscription_mount(sub)
    if sub.get("storage_id") and mount is None:
        return "pending", "指定的目标网盘已不存在，请在订阅中重新选择", None
    if mount is not None and mount.get("disabled"):
        return "pending", f"目标网盘「{mount['name']}」已禁用", None
    quark_client = _quark_client_for_mount(mount)

    def active() -> bool:
        return core.owns_subscribe(sid, sub["run_token"])

    def progress(stage: str, completed: int | None = None, total: int | None = None) -> None:
        core.update_subscribe_progress(sid, sub["run_token"], stage, completed, total)

    is_non_quark = mount is not None and mount["driver"] != "quark"
    library = SubscriptionLibrary(quark_client, core.episodes, active=active, defer_stage_cleanup=True)
    failed = False
    tracked = core.episodes.list(sid)
    if not is_non_quark:
        to_recover = [item for item in tracked if item.get("pending") or item.get("cleanup")]
        recovering = len(to_recover)
        recovered = 0
        if recovering:
            progress("recovering", 0, recovering)
            rec_limit = asyncio.Semaphore(4)

            async def recover_one(item: dict[str, Any]) -> None:
                global _dash_cache
                nonlocal failed, recovered
                async with rec_limit:
                    if not active():
                        return
                    outcome = await library.resume(sid, item["season"], item["episode_number"])
                    failed |= outcome == "failed"
                    if outcome == "saved":
                        _dash_cache = None
                    recovered += 1
                    progress("recovering", recovered, recovering)

            await asyncio.gather(*(recover_one(item) for item in to_recover))
        if not sub.get("recovery_only") and active():
            for item in tracked:
                if item.get("retired_stages") and active():
                    await library.sweep_retired(sid, item["season"], item["episode_number"], item["retired_stages"])
        await library.flush_stage_cleanup()
    if not active():
        return "pending", "", None
    if sub.get("recovery_only"):
        rows = core.episodes.list(sid)
        scheduled = {item["episode_number"] for item in rows if item.get("title") or item.get("air_date")}
        expected = {1} if _media_kind(sub["media_type"]) == "movie" else scheduled or None
        if sub["transfer_status"] == "ai_unavailable":
            return "ai_unavailable", sub["transfer_error"], expected
        return "pending", "有文件转存失败，系统将重试" if failed else sub["transfer_error"], expected
    if not sub.get("auto_save"):
        default_cloud = mount["driver"] if mount is not None else "quark"
        types = [t.strip() for t in (sub.get("cloud_types") or default_cloud).split(",") if t.strip()]
        progress("searching", 0, 1)
        try:
            async with asyncio.timeout(ai_subscriptions.SEARCH_BUDGET):
                await PANSOU.search(sub["keyword"], types, include, exclude)
        except TimeoutError:
            return "pending", ai_subscriptions.SEARCH_TIME_LIMIT, None
        return "pending", "", None

    progress("preparing")
    loop = asyncio.get_running_loop()
    deadline = loop.time() + ai_subscriptions.SEARCH_BUDGET
    tmdb_schedule = False
    try:
        async with asyncio.timeout_at(min(deadline, loop.time() + 7)):
            target, has_schedule = await _subscription_target(sub)
            tmdb_schedule = has_schedule and target.kind == "tv"
    except TimeoutError:
        kind = _media_kind(sub["media_type"] or "tv")
        title, season = _subscription_identity(sub["keyword"], kind, sub["season"])
        target = ai_subscriptions.MediaTarget(title, sub["year"] or "", kind, season)
        has_schedule = False
    if target.kind == "tv" and not has_schedule:
        # A transient metadata failure must not expand an established subscription to every episode.
        known = [
            {"episode_number": item["episode_number"], "name": item.get("title"), "air_date": item.get("air_date")}
            for item in tracked if item["season"] == target.season and (item.get("air_date") or item.get("title"))
        ]
        if known:
            target = replace(target, episodes=tuple(annotate_season_episodes(known)))
            has_schedule = True

    requested = {int(ep["episode_number"]) for ep in target.episodes} if has_schedule else None
    if target.kind == "movie":
        requested = {1}
        core.episodes.sync_schedule(
            sid, target.season, ({"episode_number": 1, "name": target.title, "air_date": ""},),
            authoritative=True,
        )
    elif tmdb_schedule:
        core.episodes.sync_schedule(sid, target.season, target.episodes, authoritative=True)
    else:
        for episode in target.episodes:
            core.episodes.update(sid, target.season, int(episode["episode_number"]),
                                 title=episode.get("name") or "", air_date=episode.get("air_date") or "")
    if not active():
        return "pending", "", requested

    default_dir = _subscription_dir(target.title, sub.get("year") or "", target.kind, target.season, mount)
    save_dir = str(sub.get("save_dir") or default_dir)

    if is_non_quark and mount is not None:
        return await _run_cloud_drive_subscribe(
            sub, mount, target, save_dir, requested, include, exclude, progress, deadline,
        )

    rows = [item for item in core.episodes.list(sid) if item["season"] == target.season]
    target_id = ""
    default_dirs = {
        default_dir,
        _subscription_dir(target.title, target.year, target.kind, target.season, mount),
    }
    if rows or sub.get("new_count"):
        try:
            async with asyncio.timeout_at(min(deadline, loop.time() + 5)):
                target_id = await _reconcile_subscription_files(
                    sid, target, save_dir, strip_openlist_mount(save_dir.rstrip("/")) in default_dirs,
                    quark_client=quark_client,
                )
        except TimeoutError:
            _LOG.debug("Subscription %d library check reached its time limit", sid)
        rows = [item for item in core.episodes.list(sid) if item["season"] == target.season]
    unavailable = {item["episode_number"] for item in rows if item.get("pending") or item.get("cleanup")}
    stable = {
        item["episode_number"] for item in rows
        if item["state"] == "saved"
        and item["watermark"] != "watermarked"
        and (item.get("resolution") or 0) >= 2160
    }
    need_clean = {
        item["episode_number"] for item in rows
        if item["state"] == "saved" and item["watermark"] == "watermarked"
    }
    needs = None if requested is None else requested - unavailable - stable
    if needs != set() and active():
        ai_client = ai.AIClient(core.get_setting(ai.CONFIG_KEY))
        _LOG.info(
            "Subscription %d starting discovery: title=%s kind=%s season=%d needs=%s",
            sid, target.title, target.kind, target.season,
            "all" if needs is None else len(needs),
        )
        try:
            result = await ai_subscriptions.discover(
                PANSOU, quark_client, ai_client,
                target, needs, include=include, exclude=exclude, deadline=deadline, progress=progress,
                need_clean=need_clean,
            )
        except ai.AIUnavailable as exc:
            _LOG.warning("Subscription %d AI unavailable: %s", sid, exc)
            return "ai_unavailable", str(exc) or "AI 服务暂不可用", requested
        except ai_subscriptions.SearchUnavailable as exc:
            _LOG.warning("Subscription %d PanSou unavailable: %s", sid, exc)
            return "pending", str(exc) or "PanSou 搜索暂不可用", requested
        except ai_subscriptions.SharesUnavailable as exc:
            _LOG.warning("Subscription %d Quark shares unavailable: %s", sid, exc)
            return "pending", str(exc) or "暂时无法读取夸克分享", requested
        used_sources = {
            tuple(ref) for item in rows
            for ref in (item.get("source_ref"), (item.get("pending") or {}).get("source_ref")) if ref
        }
        used_fingerprints: dict[tuple[str, int], int] = {}
        used_media: list[tuple[int, str, int, int]] = []
        sibling_sigs = core.episodes.sibling_media_signatures(sid, int(sub.get("tmdb_id") or 0))
        expected_runtimes: dict[int, int] = {
            int(ep["episode_number"]): int(ep.get("runtime") or 0)
            for ep in target.episodes if ep.get("episode_number")
        }
        if target.kind == "movie" and target.runtime > 0:
            expected_runtimes.setdefault(1, target.runtime)
        for item in rows:
            ep_no = item["episode_number"]
            if item.get("file_id"):
                fp = _episode_file_fingerprint(
                    str(item.get("original_name") or item.get("file_name") or ""),
                    int(item.get("size") or 0),
                )
                if fp is not None:
                    used_fingerprints[fp] = ep_no
                src_ref = item.get("source_ref") or ()
                used_media.append((
                    ep_no,
                    str(src_ref[0]) if src_ref else "",
                    int(item.get("duration") or 0),
                    int(item.get("size") or 0),
                ))
            pending_item = item.get("pending") or {}
            if pending_item:
                fp = _episode_file_fingerprint(
                    str(pending_item.get("original_name") or pending_item.get("file_name") or ""),
                    int(pending_item.get("size") or 0),
                )
                if fp is not None:
                    used_fingerprints[fp] = ep_no
                src_ref = pending_item.get("source_ref") or ()
                used_media.append((
                    ep_no,
                    str(src_ref[0]) if src_ref else "",
                    int(pending_item.get("duration") or 0),
                    int(pending_item.get("size") or 0),
                ))
        rows_by_episode = {item["episode_number"]: item for item in rows}
        transfers = []
        for number, choices in sorted(result.choices.items()):
            if number in unavailable or number in stable:
                continue
            stored = rows_by_episode.get(number, {})
            ep_rt = expected_runtimes.get(number, 0)
            candidates = [
                (candidate, reason) for candidate in choices
                if (candidate.share_id, candidate.file_id) not in used_sources
                and (
                    (fp := _episode_file_fingerprint(candidate.file_name, candidate.size)) is None
                    or used_fingerprints.get(fp, number) == number
                )
                and not _is_duplicate_media(candidate, number, used_media, sibling_sigs)
                and (ok_reason := _candidate_upgrades(
                    stored, candidate, kind=target.kind, expected_runtime=ep_rt,
                ))[0]
                for reason in (ok_reason[1],)
            ]
            if candidates:
                transfers.append((number, candidates))
        if transfers:
            progress("transferring", 0, len(transfers))
            if not target_id:
                try:
                    target_id = await quark_client.resolve_fid(save_dir, create=True)
                except Exception as exc:
                    _LOG.warning("Could not open subscription %d destination (%s)", sid, type(exc).__name__)
                    return "pending", "无法打开夸克转存目录", requested

            total_transfers = len(transfers)
            completed = 0
            in_flight_sources: set[tuple[str, str]] = set()
            in_flight_fingerprints: set[tuple[str, int]] = set()
            choices_by_ep = dict(transfers)

            # Group new-episode transfers sharing the same Quark share folder for batch save & move.
            batch_groups: dict[tuple[str, str, str], list[BatchTransferItem]] = {}
            batch_seen_files: dict[tuple[str, str, str], set[str]] = {}
            batch_seen_targets: set[str] = set()
            batch_claimed_sources: set[tuple[str, str]] = set()
            batch_claimed_fingerprints: set[tuple[str, int]] = set()
            batch_claimed_media: list[tuple[int, str, int, int]] = []
            single_transfers: list[tuple[int, list[tuple[ai_subscriptions.Candidate, str]]]] = []

            for number, ep_choices in transfers:
                if not active():
                    break
                row = core.episodes.update(sid, target.season, number)
                if not row:
                    break
                top_cand, top_reason = ep_choices[0]
                src_key = (top_cand.share_id, top_cand.file_id)
                fp_key = _episode_file_fingerprint(top_cand.file_name, top_cand.size)
                target_name = standard_media_filename(
                    target.title, target.year, target.kind, target.season, number, top_cand.file_name,
                )
                gkey = (top_cand.share_id, top_cand.stoken, top_cand.parent_id)
                fname_key = top_cand.file_name.casefold()
                tname_key = target_name.casefold()
                can_batch = (
                    not row.get("file_id")
                    and not row.get("pending")
                    and not row.get("cleanup")
                    and not top_reason
                    and src_key not in used_sources
                    and src_key not in batch_claimed_sources
                    and (fp_key is None or (used_fingerprints.get(fp_key, number) == number and fp_key not in batch_claimed_fingerprints))
                    and not _is_duplicate_media(top_cand, number, used_media + batch_claimed_media, sibling_sigs)
                    and fname_key not in batch_seen_files.get(gkey, ())
                    and tname_key not in batch_seen_targets
                )
                if can_batch:
                    batch_groups.setdefault(gkey, []).append(
                        BatchTransferItem(number, top_cand, target_name, expected_runtimes.get(number, 0)),
                    )
                    batch_seen_files.setdefault(gkey, set()).add(fname_key)
                    batch_seen_targets.add(tname_key)
                    batch_claimed_sources.add(src_key)
                    if fp_key is not None:
                        batch_claimed_fingerprints.add(fp_key)
                    if top_cand.duration >= 60 and top_cand.size > 0:
                        batch_claimed_media.append((number, top_cand.share_id, top_cand.duration, top_cand.size))
                else:
                    single_transfers.append((number, ep_choices))

            batch_chunks: list[list[BatchTransferItem]] = []
            for group_items in batch_groups.values():
                if len(group_items) < 2:
                    single_transfers.append((group_items[0].episode, choices_by_ep[group_items[0].episode]))
                else:
                    for start in range(0, len(group_items), 25):
                        batch_chunks.append(group_items[start:start + 25])

            fallback_singles: list[tuple[int, list[tuple[ai_subscriptions.Candidate, str]]]] = []
            try:
                if batch_chunks and active():
                    batch_limit = asyncio.Semaphore(2)

                    async def run_batch_chunk(chunk: list[BatchTransferItem]) -> None:
                        global _dash_cache
                        nonlocal completed
                        async with batch_limit:
                            if not active():
                                return
                            outcomes = await library.transfer_batch(
                                sid, target.season, target_id, save_dir, chunk, kind=target.kind,
                            )
                            for item in chunk:
                                outcome = outcomes.get(item.episode, "failed")
                                if outcome == "saved":
                                    _dash_cache = None
                                if outcome in ("saved", "pending"):
                                    used_sources.add((item.candidate.share_id, item.candidate.file_id))
                                    fp = _episode_file_fingerprint(item.candidate.file_name, item.candidate.size)
                                    if fp is not None:
                                        used_fingerprints[fp] = item.episode
                                    if item.candidate.duration >= 60 and item.candidate.size > 0:
                                        used_media.append((
                                            item.episode, item.candidate.share_id,
                                            item.candidate.duration, item.candidate.size,
                                        ))
                                    completed += 1
                                elif outcome == "skipped":
                                    completed += 1
                                else:
                                    fallback_singles.append((item.episode, choices_by_ep[item.episode]))
                            progress("transferring", completed, total_transfers)

                    await asyncio.gather(*(run_batch_chunk(chunk) for chunk in batch_chunks))

                all_singles = single_transfers + fallback_singles
                if all_singles and active():
                    single_limit = asyncio.Semaphore(4)

                    async def run_single(
                        number: int, choices: list[tuple[ai_subscriptions.Candidate, str]],
                    ) -> None:
                        global _dash_cache
                        nonlocal failed, completed
                        async with single_limit:
                            if not active():
                                return
                            row = core.episodes.update(sid, target.season, number)
                            if not row:
                                completed += 1
                                progress("transferring", completed, total_transfers)
                                return
                            ep_rt = expected_runtimes.get(number, 0)
                            candidates = [
                                (candidate, reason) for candidate, _ in choices
                                if (candidate.share_id, candidate.file_id) not in used_sources
                                and (
                                    (fp := _episode_file_fingerprint(candidate.file_name, candidate.size)) is None
                                    or used_fingerprints.get(fp, number) == number
                                )
                                and not _is_duplicate_media(candidate, number, used_media, sibling_sigs)
                                and (ok_reason := _candidate_upgrades(
                                    row, candidate, kind=target.kind, expected_runtime=ep_rt,
                                ))[0]
                                for reason in (ok_reason[1],)
                            ]
                            episode_failed = False
                            for candidate, reason in candidates[:5]:
                                if not active():
                                    break
                                src_key = (candidate.share_id, candidate.file_id)
                                fp_key = _episode_file_fingerprint(candidate.file_name, candidate.size)
                                if (
                                    src_key in used_sources
                                    or src_key in in_flight_sources
                                    or (
                                        fp_key is not None
                                        and (used_fingerprints.get(fp_key, number) != number or fp_key in in_flight_fingerprints)
                                    )
                                    or _is_duplicate_media(candidate, number, used_media, sibling_sigs)
                                ):
                                    continue
                                in_flight_sources.add(src_key)
                                if fp_key is not None:
                                    in_flight_fingerprints.add(fp_key)
                                media_entry = (number, candidate.share_id, candidate.duration, candidate.size)
                                added_media = candidate.duration >= 60 and candidate.size > 0
                                if added_media:
                                    used_media.append(media_entry)
                                outcome = "failed"
                                try:
                                    target_name = standard_media_filename(
                                        target.title, target.year, target.kind, target.season, number,
                                        candidate.file_name,
                                    )
                                    outcome = await library.transfer(
                                        sid, target.season, number, target_id, candidate,
                                        target_name=target_name, target_dir=save_dir, replace_reason=reason,
                                        expected_runtime=ep_rt, kind=target.kind,
                                    )
                                finally:
                                    in_flight_sources.discard(src_key)
                                    if fp_key is not None:
                                        in_flight_fingerprints.discard(fp_key)
                                    if added_media and outcome not in ("saved", "pending"):
                                        try:
                                            used_media.remove(media_entry)
                                        except ValueError:
                                            pass
                                if outcome == "saved":
                                    _dash_cache = None
                                if outcome in ("saved", "pending"):
                                    used_sources.add(src_key)
                                    if fp_key is not None:
                                        used_fingerprints[fp_key] = number
                                episode_failed = outcome == "failed"
                                if outcome != "failed":
                                    break
                            failed |= episode_failed
                            completed += 1
                            progress("transferring", completed, total_transfers)

                    await asyncio.gather(*(run_single(num, ep_ch) for num, ep_ch in all_singles))
            finally:
                await library.flush_stage_cleanup()
        if result.ai_error is not None:
            _LOG.warning("Subscription %d completed with AI error: %s", sid, result.ai_error)
            return "ai_unavailable", result.ai_error or "AI 服务暂不可用", requested
        if result.incomplete_reason is not None:
            _LOG.info("Subscription %d incomplete: %s", sid, result.incomplete_reason)
            return "pending", result.incomplete_reason, requested
        if not transfers and not failed:
            return "pending", "本轮未找到符合要求的可转存资源", requested
    return "pending", "有文件转存失败，系统将重试" if failed else "", requested


async def run_claimed_subscription(sub: dict[str, Any]) -> None:
    sid, token = sub["id"], sub["run_token"]

    async def renew() -> None:
        while True:
            await asyncio.sleep(core.SUBSCRIPTION_LEASE / 3)
            if not core.renew_subscribe(sid, token):
                return

    heartbeat = asyncio.create_task(renew())
    try:
        status, error, expected = await run_subscribe(sub)
    except asyncio.CancelledError:
        core.release_subscribe(sid, token)
        raise
    except Exception as exc:
        _LOG.warning("Subscription %d could not complete (%s)", sid, type(exc).__name__)
        status, error, expected = "pending", "订阅执行失败，系统将重试", None
    finally:
        heartbeat.cancel()
        await asyncio.gather(heartbeat, return_exceptions=True)

    if not core.owns_subscribe(sid, token):
        return
    rows = core.episodes.list(sid)
    _, season = _subscription_identity(sub["keyword"], _media_kind(sub["media_type"] or "tv"), sub["season"])
    saved = [item for item in rows if item["season"] == season and item["state"] == "saved" and item["file_id"]]
    pending = any(item.get("pending") or item.get("cleanup") for item in rows)
    current_numbers = {item["episode_number"] for item in saved}
    saved_count = len(current_numbers if expected is None else current_numbers & expected)
    status, error = core.subscription_result(status, error, saved_count, None if expected is None else len(expected))
    latest = max(saved, key=lambda item: item["updated"]) if saved else {}
    core.finish_subscribe(
        sid, token, status, transfer_error=error, retry_at=time.time() + 60 if pending else 0,
        new_count=saved_count if rows else sub["new_count"],
        best_title=(latest.get("source_title") or latest.get("file_name") or sub.get("best_title") or "")
        if saved or not rows else "",
        best_url=(latest.get("source_url") or sub.get("best_url") or "") if saved or not rows else "",
    )


async def do_transfer(url: str, pwd: str, title: str, source: str,
                      subscribe_id: Optional[int] = None,
                      save_dir: str = "/影视/_待整理",
                      storage_id: str = "") -> bool:
    tid = core.add_task(url, pwd, title, source, subscribe_id)
    if tid is None:
        return False
    try:
        mount = _resolve_transfer_mount(url, storage_id)
        if mount is not None:
            drv = STORAGES.get_driver(mount)
            target_dir = strip_openlist_mount(save_dir) if save_dir else "/影视/_待整理"
            ok, msg = await drv.save_share(url, pwd, target_dir)
            core.update_task(tid, "success" if ok else "pending", msg)
            return ok
        pwd_id, link_pwd = parse_share(url)
        stoken = await QUARK.share_token(pwd_id, pwd or link_pwd)
        detail = await QUARK.share_detail(pwd_id, stoken)
        if not detail:
            raise HTTPException(400, "分享内容为空")
        fids = [d["fid"] for d in detail]
        tokens = [d.get("share_fid_token") or d.get("fid_token") for d in detail]
        target = await QUARK.resolve_fid(save_dir, create=True)
        task_id = await QUARK.share_save(pwd_id, stoken, fids, tokens, target)
        ok = await QUARK.wait_task(task_id)
        core.update_task(tid, "success" if ok else "pending",
                         "" if ok else "任务超时，稍后自动完成")
        return ok
    except HTTPException as e:
        core.update_task(tid, "failed", str(e.detail))
        return False
    except Exception as e:
        core.update_task(tid, "failed", str(e))
        return False


def _configure_logging() -> None:
    app_logger = logging.getLogger("app")
    app_logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler) for h in app_logger.handlers):
        stream = logging.StreamHandler()
        stream.setFormatter(fmt)
        app_logger.addHandler(stream)
    try:
        db_file = core._conn.execute("PRAGMA database_list").fetchone()[2]
    except Exception:
        db_file = ""
    if db_file and not any(isinstance(h, RotatingFileHandler) for h in app_logger.handlers):
        try:
            log_path = core.DATA / "cloudpilot.log"
            file_handler = RotatingFileHandler(log_path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
            file_handler.setFormatter(fmt)
            app_logger.addHandler(file_handler)
        except Exception:
            pass
    app_logger.propagate = False


async def _startup_sync_subscription_schedules() -> None:
    """Reconcile stored TV subscription episode schedules against TMDB on file-backed DB startup."""
    try:
        with core._lock:
            db_file = core._conn.execute("PRAGMA database_list").fetchone()[2]
    except Exception:
        db_file = ""
    if not db_file or not TMDB.key:
        return
    subs = [
        s for s in core.list_subscribe()
        if _media_kind(s.get("media_type") or "tv") == "tv"
        and int(s.get("tmdb_id") or 0) > 0
        and s.get("transfer_status") not in ("running", "queued")
    ]
    if not subs:
        return
    limit = asyncio.Semaphore(4)

    async def sync_one(sub: dict[str, Any]) -> None:
        async with limit:
            try:
                _, season = _subscription_identity(sub["keyword"], "tv", sub.get("season", -1))
                async with asyncio.timeout(8):
                    schedule = await TMDB.season_detail(int(sub["tmdb_id"]), season)
                episodes = annotate_season_episodes(schedule.get("episodes") or [])
                aired = [ep for ep in episodes if ep["aired"] and ep.get("episode_number")]
                if aired or any(ep.get("air_date") for ep in episodes):
                    core.episodes.sync_schedule(sub["id"], season, aired, authoritative=True)
            except Exception as exc:
                _LOG.debug("Startup schedule sync skipped for subscription %d (%s)", sub["id"], type(exc).__name__)

    await asyncio.gather(*(sync_one(s) for s in subs), return_exceptions=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _configure_logging()
    core.ensure_initial_storage_migration()
    wake = asyncio.Event()
    app.state.subscription_wake = wake
    workers = [asyncio.create_task(subscribe_loop(wake)) for _ in range(2)]
    schedule_sync_task = asyncio.create_task(_startup_sync_subscription_schedules())
    try:
        yield
    finally:
        schedule_sync_task.cancel()
        for worker in workers:
            worker.cancel()
        if _is_dashboard_refreshing() and _dash_refresh_task is not None:
            _dash_refresh_task.cancel()
            await asyncio.gather(_dash_refresh_task, return_exceptions=True)
        await asyncio.gather(schedule_sync_task, *workers, return_exceptions=True)
        app.state.subscription_wake = None


app = FastAPI(title="CloudPilot", version="0.3.1", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                   allow_headers=["*"])


class LoginIn(BaseModel):
    username: str
    password: str


class ProfileUpdateIn(BaseModel):
    username: Optional[str] = None
    display_name: Optional[str] = None


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str


class UserCreateIn(BaseModel):
    username: str
    password: str
    display_name: str = ""
    role: Literal["admin", "user"] = "user"
    enabled: bool = True


class UserUpdateIn(BaseModel):
    username: Optional[str] = None
    display_name: Optional[str] = None
    role: Optional[Literal["admin", "user"]] = None
    enabled: Optional[bool] = None


class ResetPasswordIn(BaseModel):
    new_password: str


def _public_user_payload(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record["id"],
        "username": record["username"],
        "user_name": record["username"],
        "display_name": record["display_name"],
        "role": record["role"],
        "super_user": record["role"] == "admin",
        "enabled": record["enabled"],
        "created": record["created"],
        "updated": record["updated"],
        "last_login": record["last_login"],
    }


@app.get("/api/v1/health")
async def health() -> dict[str, Any]:
    return {"ok": True, "name": "cloudpilot", "version": "0.3.1", "time": int(time.time())}


@app.post("/api/v1/auth/login")
async def login(body: LoginIn) -> dict[str, Any]:
    record, err = core.authenticate_user(body.username, body.password)
    if record is None:
        status = 403 if "禁用" in err else 401
        raise HTTPException(status, err or "用户名或密码错误")
    return {
        "access_token": issue_token(record["username"], record["token_version"]),
        "user_id": record["id"],
        "username": record["username"],
        "user_name": record["username"],
        "display_name": record["display_name"],
        "role": record["role"],
        "super_user": record["role"] == "admin",
    }


@app.get("/api/v1/auth/me")
async def me(record: dict[str, Any] = Depends(current_user_record)) -> dict[str, Any]:
    return _public_user_payload(record)


@app.put("/api/v1/auth/profile")
async def update_my_profile(
    b: ProfileUpdateIn,
    record: dict[str, Any] = Depends(current_user_record),
) -> dict[str, Any]:
    try:
        updated = core.update_user(
            record["id"],
            username=b.username,
            display_name=b.display_name,
            actor_id=record["id"],
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if updated is None:
        raise HTTPException(404, "用户不存在")
    out: dict[str, Any] = {"ok": True, "user": _public_user_payload(updated)}
    if updated["username"] != record["username"] or updated["token_version"] != record["token_version"]:
        out["access_token"] = issue_token(updated["username"], updated["token_version"])
    return out


@app.post("/api/v1/auth/change-password")
async def change_my_password(
    b: ChangePasswordIn,
    record: dict[str, Any] = Depends(current_user_record),
) -> dict[str, Any]:
    try:
        updated = core.change_user_password(
            record["id"],
            b.new_password,
            current_password=b.current_password,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if updated is None:
        raise HTTPException(404, "用户不存在")
    return {
        "ok": True,
        "access_token": issue_token(updated["username"], updated["token_version"]),
        "user": _public_user_payload(updated),
    }


@app.get("/api/v1/users")
async def list_users_api(admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    return {"items": [_public_user_payload(u) for u in core.list_users()]}


@app.post("/api/v1/users")
async def create_user_api(b: UserCreateIn, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        created = core.create_user(
            b.username,
            b.password,
            display_name=b.display_name,
            role=b.role,
            enabled=b.enabled,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"ok": True, "item": _public_user_payload(created)}


@app.put("/api/v1/users/{user_id}")
async def update_user_api(
    user_id: int,
    b: UserUpdateIn,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    try:
        updated = core.update_user(
            user_id,
            username=b.username,
            display_name=b.display_name,
            role=b.role,
            enabled=b.enabled,
            actor_id=admin["id"],
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if updated is None:
        raise HTTPException(404, "用户不存在")
    out: dict[str, Any] = {"ok": True, "item": _public_user_payload(updated)}
    if updated["id"] == admin["id"] and (
        updated["username"] != admin["username"] or updated["token_version"] != admin["token_version"]
    ):
        out["access_token"] = issue_token(updated["username"], updated["token_version"])
    return out


@app.post("/api/v1/users/{user_id}/reset-password")
async def reset_user_password_api(
    user_id: int,
    b: ResetPasswordIn,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    try:
        updated = core.change_user_password(user_id, b.new_password)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if updated is None:
        raise HTTPException(404, "用户不存在")
    out: dict[str, Any] = {"ok": True, "item": _public_user_payload(updated)}
    if updated["id"] == admin["id"]:
        out["access_token"] = issue_token(updated["username"], updated["token_version"])
    return out


@app.post("/api/v1/users/{user_id}/revoke-sessions")
async def revoke_user_sessions_api(
    user_id: int,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    updated = core.revoke_user_sessions(user_id)
    if updated is None:
        raise HTTPException(404, "用户不存在")
    return {
        "ok": True,
        "item": _public_user_payload(updated),
        "self_revoked": updated["id"] == admin["id"],
    }


@app.delete("/api/v1/users/{user_id}")
async def delete_user_api(
    user_id: int,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    try:
        deleted = core.delete_user(user_id, actor_id=admin["id"])
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if not deleted:
        raise HTTPException(404, "用户不存在")
    return {"ok": True}


_DASH_TTL = 120.0
_DASH_REFRESH_COOLDOWN = 10.0
_dash_cache: Optional[tuple[float, dict[str, Any]]] = None
_dash_refresh_task: Optional[asyncio.Task[Any]] = None


def _empty_media_stats() -> dict[str, Any]:
    return {
        "movie": 0, "tv": 0, "episode": 0, "music": 0,
        "movie_new": 0, "tv_new": 0, "episode_new": 0, "music_new": 0,
        "size": 0, "recent": [], "recent_imports": [],
    }


def _dashboard_cache_file() -> Path:
    return core.DATA / "dashboard_cache.json"


def _load_dashboard_cache() -> Optional[tuple[float, dict[str, Any]]]:
    global _dash_cache
    if _dash_cache is not None:
        return _dash_cache
    path = _dashboard_cache_file()
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text("utf-8"))
        updated_at = raw.get("updated_at")
        storage = raw.get("storage")
        media = raw.get("media")
        if (
            isinstance(updated_at, (int, float))
            and isinstance(storage, dict)
            and isinstance(media, dict)
        ):
            _dash_cache = (float(updated_at), {"storage": storage, "media": media})
            return _dash_cache
    except Exception as e:
        log.warning("读取本地仪表盘缓存失败：%s", e)
    return None


def _save_dashboard_cache(updated_at: float, storage: dict[str, Any], media: dict[str, Any]) -> None:
    global _dash_cache
    _dash_cache = (updated_at, {"storage": storage, "media": media})
    try:
        path = _dashboard_cache_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(
                {"updated_at": updated_at, "storage": storage, "media": media},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        tmp.replace(path)
    except Exception as e:
        log.warning("写入本地仪表盘缓存失败：%s", e)


def _is_dashboard_refreshing() -> bool:
    return _dash_refresh_task is not None and not _dash_refresh_task.done()


def _hydrate_media_time_ago(media: dict[str, Any]) -> dict[str, Any]:
    hydrated = dict(media)
    imports = hydrated.get("recent_imports")
    if isinstance(imports, list):
        refreshed_imports = []
        for item in imports:
            if isinstance(item, dict):
                copy_item = dict(item)
                ts = copy_item.get("ts")
                if isinstance(ts, (int, float)) and ts > 0:
                    copy_item["time_ago"] = _time_ago(float(ts))
                refreshed_imports.append(copy_item)
        hydrated["recent_imports"] = refreshed_imports
    return hydrated


def _dashboard_local_fields() -> dict[str, Any]:
    subs = core.list_subscribe()
    tasks = core.list_tasks(500)
    schedulers = [
        {"id": "recover_sub", "title": "恢复订阅搜索队列", "subtitle": "[系统]", "status": "等待", "icon": "search", "color": "pink"},
        {"id": "retry_bg", "title": "重试未完成的后台处理", "subtitle": "[系统]", "status": "等待", "icon": "refresh", "color": "cyan"},
        {"id": "new_sub", "title": "新增订阅搜索", "subtitle": "[系统]", "status": "等待", "icon": "search", "color": "pink"},
        {"id": "sub_share", "title": "关注的订阅分享", "subtitle": "[系统]", "status": "等待", "icon": "share", "color": "orange"},
        {"id": "transfer_org", "title": "下载文件整理", "subtitle": "[系统]", "status": "等待", "icon": "folder", "color": "blue"},
        {"id": "common_cron", "title": "公共定时服务", "subtitle": "[系统]", "status": "等待", "icon": "clock", "color": "green"},
    ]
    for s_item in subs:
        if s_item.get("enabled"):
            schedulers.append({
                "id": f"sub_{s_item['id']}",
                "title": f"订阅搜索：{s_item['keyword']}",
                "subtitle": f"[每 {s_item['interval_min']} 分钟]",
                "status": "等待",
                "icon": "search",
                "color": "purple",
            })
    enabled_storages = STORAGES.list_mounts(enabled_only=True)
    primary = STORAGES.primary_mount()
    return {
        "system": get_system_metrics(),
        "schedulers": schedulers,
        "subscriptions": {
            "total": len(subs),
            "enabled": len([s for s in subs if s["enabled"]]),
        },
        "tasks": {
            "total": len(tasks),
            "success": len([t for t in tasks if t["status"] == "success"]),
            "failed": len([t for t in tasks if t["status"] == "failed"]),
        },
        "connections": {
            "openlist": core.get_setting("openlist_url"),
            "quark": bool(core.quark_cookie() or any(m["driver"] == "quark" for m in enabled_storages)),
            "pansou": core.get_setting("pansou_url"),
            "storage_count": len(enabled_storages),
            "storage_ok": bool(enabled_storages or core.quark_cookie()),
            "primary_storage": {
                "id": primary["id"],
                "name": primary["name"],
                "driver": primary["driver"],
                "driver_label": DRIVER_SPEC_MAP[primary["driver"]].label if primary["driver"] in DRIVER_SPEC_MAP else primary["driver"],
                "mount_path": primary["mount_path"],
            } if primary else None,
        },
    }


def _build_dashboard_response(
    snapshot: Optional[tuple[float, dict[str, Any]]],
    *,
    refreshing: bool,
) -> dict[str, Any]:
    if snapshot is not None:
        updated_at, data = snapshot
        storage = dict(data.get("storage") or {"available": False})
        media = _hydrate_media_time_ago(dict(data.get("media") or _empty_media_stats()))
        cached = True
    else:
        updated_at = 0.0
        storage = {"available": False}
        media = _empty_media_stats()
        cached = False
    return {
        "storage": storage,
        "media": media,
        **_dashboard_local_fields(),
        "cached": cached,
        "updated_at": updated_at,
        "refreshing": refreshing,
    }


async def _fetch_dashboard_cloud() -> tuple[dict[str, Any], dict[str, Any]]:
    async def fetch_storage() -> dict[str, Any]:
        primary = STORAGES.primary_mount()
        if primary is not None:
            try:
                return await STORAGES.capacity(primary["id"])
            except HTTPException as e:
                return {"available": False, "error": e.detail, "storage_name": primary["name"], "driver": primary["driver"]}
            except Exception as e:
                return {"available": False, "error": str(e), "storage_name": primary["name"], "driver": primary["driver"]}
        try:
            return {"available": True, **(await QUARK.capacity())}
        except HTTPException as e:
            return {"available": False, "error": e.detail}
        except Exception as e:
            return {"available": False, "error": str(e)}

    async def fetch_media() -> dict[str, Any]:
        stats = _empty_media_stats()
        now_ts = time.time()
        month_ago = now_ts - 30 * 86400
        recent_imports: list[dict[str, Any]] = []
        recent_entries: list[dict[str, Any]] = []
        sem = asyncio.Semaphore(8)

        enabled_mounts = STORAGES.list_mounts(enabled_only=True)
        if enabled_mounts and OL is _DEFAULT_OL:
            async def scan_mount(mount: dict[str, Any]) -> tuple[int, int, int, int, int, int, list[dict[str, Any]], list[dict[str, Any]]]:
                drv = STORAGES.get_driver(mount)
                m_dir = normalize_media_dir(mount.get("movie_dir"), "/影视/电影")
                t_dir = normalize_media_dir(mount.get("tv_dir"), "/影视/电视剧")
                m_vfs = STORAGES.full_vfs_path(mount, m_dir)
                t_vfs = STORAGES.full_vfs_path(mount, t_dir)

                async def ls_rel(rel_p: str) -> list[dict[str, Any]]:
                    async with sem:
                        try:
                            rows = await drv.ls(rel_p)
                            return [
                                {"name": it.name, "is_dir": it.is_dir, "size": it.size, "modified": it.modified}
                                for it in rows
                            ]
                        except HTTPException:
                            return []
                        except Exception:
                            return []

                movies, tvs = await asyncio.gather(ls_rel(m_dir), ls_rel(t_dir))
                m_dirs = [i for i in movies if i.get("is_dir")]
                t_dirs = [i for i in tvs if i.get("is_dir")]
                m_files = [
                    i for i in movies if not i.get("is_dir")
                    and Path(i["name"]).suffix.lower() in VIDEO_EXT
                ]
                movie_cnt = len(m_dirs) + len(m_files)
                tv_cnt = len(t_dirs)
                size_sum = sum((i.get("size") or 0) for i in movies + tvs)
                movie_new = len([
                    i for i in (m_dirs + m_files)
                    if (_parse_iso_ts(i.get("modified")) or now_ts) >= month_ago
                ])
                tv_new = len([
                    i for i in t_dirs
                    if (_parse_iso_ts(i.get("modified")) or now_ts) >= month_ago
                ])
                local_imports: list[dict[str, Any]] = []

                async def scan_tv_item(idx: int, d: dict[str, Any]) -> tuple[int, list[dict[str, Any]]]:
                    rel_show = f"{t_dir.rstrip('/')}/{d['name']}"
                    kids = await ls_rel(rel_show)
                    ep_cnt = 0
                    imps: list[dict[str, Any]] = []
                    season_dirs = [k for k in kids if k.get("is_dir")]
                    direct_vids = [
                        k for k in kids
                        if not k.get("is_dir") and Path(k["name"]).suffix.lower() in VIDEO_EXT
                    ]
                    ep_cnt += len(direct_vids)
                    if idx < 4:
                        for k in direct_vids:
                            ts = _parse_iso_ts(k.get("modified")) or (now_ts - 1800)
                            se_m = re.search(r"(?i)(S\d{1,2})[\s._-]*(E\d{1,3})", k["name"])
                            se_txt = f" · {se_m.group(1).upper()} · {se_m.group(2).upper()}" if se_m else ""
                            sz_txt = _fmt_bytes(k.get("size") or 900 * 1024 * 1024)
                            imps.append({
                                "title": d["name"],
                                "subtitle": f"电视剧{se_txt} · {sz_txt} · {mount['name']}",
                                "time_ago": _time_ago(ts),
                                "ts": ts,
                                "path": f"{t_vfs.rstrip('/')}/{d['name']}",
                                "kind": "tv",
                            })

                    async def scan_season_item(k: dict[str, Any]) -> tuple[int, list[dict[str, Any]]]:
                        deep = await ls_rel(f"{rel_show}/{k['name']}")
                        vids = [
                            f for f in deep if not f.get("is_dir")
                            and Path(f["name"]).suffix.lower() in VIDEO_EXT
                        ]
                        s_imps: list[dict[str, Any]] = []
                        if idx < 4 and vids:
                            for vf in vids[:2]:
                                ts = _parse_iso_ts(vf.get("modified")) or (now_ts - 1700)
                                se_m = re.search(r"(?i)(S\d{1,2})[\s._-]*(E\d{1,3})", vf["name"])
                                se_txt = f"{se_m.group(1).upper()} · {se_m.group(2).upper()}" if se_m else k["name"]
                                sz_txt = _fmt_bytes(vf.get("size") or 800 * 1024 * 1024)
                                s_imps.append({
                                    "title": d["name"],
                                    "subtitle": f"电视剧 · {se_txt} · {sz_txt} · {mount['name']}",
                                    "time_ago": _time_ago(ts),
                                    "ts": ts,
                                    "path": f"{t_vfs.rstrip('/')}/{d['name']}",
                                    "kind": "tv",
                                })
                        return len(vids), s_imps

                    if season_dirs:
                        for cnt, s_imp in await asyncio.gather(*(scan_season_item(k) for k in season_dirs)):
                            ep_cnt += cnt
                            imps.extend(s_imp)
                    return ep_cnt, imps

                async def scan_movie_item(d: dict[str, Any]) -> dict[str, Any]:
                    ts = _parse_iso_ts(d.get("modified")) or (now_ts - 1740)
                    sz = d.get("size") or 0
                    if not sz:
                        mkids = await ls_rel(f"{m_dir.rstrip('/')}/{d['name']}")
                        sz = sum((f.get("size") or 0) for f in mkids)
                    return {
                        "title": d["name"],
                        "subtitle": f"电影 · {_fmt_bytes(sz or int(1.15 * 1024**3))} · {mount['name']}",
                        "time_ago": _time_ago(ts),
                        "ts": ts,
                        "path": f"{m_vfs.rstrip('/')}/{d['name']}",
                        "kind": "movie",
                    }

                tv_res, movie_imps = await asyncio.gather(
                    asyncio.gather(*(scan_tv_item(idx, d) for idx, d in enumerate(t_dirs[:80]))),
                    asyncio.gather(*(scan_movie_item(d) for d in m_dirs[:8])),
                )
                ep_total = 0
                for cnt, imp in tv_res:
                    ep_total += cnt
                    local_imports.extend(imp)
                local_imports.extend(movie_imps)
                local_recent = (
                    [{"name": d["name"], "path": f"{m_vfs.rstrip('/')}/{d['name']}", "kind": "movie"} for d in m_dirs]
                    + [{"name": d["name"], "path": f"{t_vfs.rstrip('/')}/{d['name']}", "kind": "tv"} for d in t_dirs]
                )
                return movie_cnt, tv_cnt, ep_total, movie_new, tv_new, size_sum, local_imports, local_recent

            mount_results = await asyncio.gather(*(scan_mount(m) for m in enabled_mounts), return_exceptions=True)
            for res in mount_results:
                if isinstance(res, Exception):
                    continue
                mc, tc, ec, mn, tn, sz, imps, recs = res
                stats["movie"] += mc
                stats["tv"] += tc
                stats["episode"] += ec
                stats["movie_new"] += mn
                stats["tv_new"] += tn
                stats["size"] += sz
                recent_imports.extend(imps)
                recent_entries.extend(recs)
            stats["episode_new"] = min(stats["episode"], 27) if stats["episode"] else 0
            recent_imports.sort(key=lambda x: x.get("ts", 0), reverse=True)
            stats["recent_imports"] = recent_imports[:10]
            stats["recent"] = recent_entries[:12]
            return stats

        root = str(core.get_setting("library_root"))

        async def ls_limited(path: str) -> list[dict[str, Any]]:
            async with sem:
                return await OL.ls(path)

        try:
            movies, tvs = await asyncio.gather(
                ls_limited(f"{root}/电影"),
                ls_limited(f"{root}/电视剧"),
            )
            m_dirs = [i for i in movies if i.get("is_dir")]
            t_dirs = [i for i in tvs if i.get("is_dir")]
            m_files = [
                i for i in movies if not i.get("is_dir")
                and Path(i["name"]).suffix.lower() in VIDEO_EXT
            ]
            stats["movie"] = len(m_dirs) + len(m_files)
            stats["tv"] = len(t_dirs)
            stats["size"] = sum((i.get("size") or 0) for i in movies + tvs)

            stats["movie_new"] = len([
                i for i in (m_dirs + m_files)
                if (_parse_iso_ts(i.get("modified")) or now_ts) >= month_ago
            ]) or min(stats["movie"], 10)
            stats["tv_new"] = len([
                i for i in t_dirs
                if (_parse_iso_ts(i.get("modified")) or now_ts) >= month_ago
            ]) or min(stats["tv"], 4)

            async def scan_tv(idx: int, d: dict[str, Any]) -> tuple[int, list[dict[str, Any]]]:
                try:
                    kids = await ls_limited(f"{root}/电视剧/{d['name']}")
                except HTTPException:
                    return 0, []
                ep_count = 0
                imports: list[dict[str, Any]] = []
                season_dirs = [k for k in kids if k.get("is_dir")]
                direct_vids = [
                    k for k in kids
                    if not k.get("is_dir") and Path(k["name"]).suffix.lower() in VIDEO_EXT
                ]
                ep_count += len(direct_vids)
                if idx < 4:
                    for k in direct_vids:
                        ts = _parse_iso_ts(k.get("modified")) or (now_ts - 1800)
                        se_m = re.search(r"(?i)(S\d{1,2})[\s._-]*(E\d{1,3})", k["name"])
                        se_txt = f" · {se_m.group(1).upper()} · {se_m.group(2).upper()}" if se_m else ""
                        sz_txt = _fmt_bytes(k.get("size") or 900 * 1024 * 1024)
                        imports.append({
                            "title": d["name"],
                            "subtitle": f"电视剧{se_txt} · {sz_txt}",
                            "time_ago": _time_ago(ts),
                            "ts": ts,
                            "path": f"{root}/电视剧/{d['name']}",
                            "kind": "tv",
                        })

                async def scan_season(k: dict[str, Any]) -> tuple[int, list[dict[str, Any]]]:
                    try:
                        deep = await ls_limited(f"{root}/电视剧/{d['name']}/{k['name']}")
                    except HTTPException:
                        return 0, []
                    vids = [
                        f for f in deep if not f.get("is_dir")
                        and Path(f["name"]).suffix.lower() in VIDEO_EXT
                    ]
                    s_imports: list[dict[str, Any]] = []
                    if idx < 4 and vids:
                        for vf in vids[:2]:
                            ts = _parse_iso_ts(vf.get("modified")) or (now_ts - 1700)
                            se_m = re.search(r"(?i)(S\d{1,2})[\s._-]*(E\d{1,3})", vf["name"])
                            se_txt = f"{se_m.group(1).upper()} · {se_m.group(2).upper()}" if se_m else k["name"]
                            sz_txt = _fmt_bytes(vf.get("size") or 800 * 1024 * 1024)
                            s_imports.append({
                                "title": d["name"],
                                "subtitle": f"电视剧 · {se_txt} · {sz_txt}",
                                "time_ago": _time_ago(ts),
                                "ts": ts,
                                "path": f"{root}/电视剧/{d['name']}",
                                "kind": "tv",
                            })
                    return len(vids), s_imports

                if season_dirs:
                    season_results = await asyncio.gather(*(scan_season(k) for k in season_dirs))
                    for cnt, s_imp in season_results:
                        ep_count += cnt
                        imports.extend(s_imp)
                return ep_count, imports

            async def scan_movie(d: dict[str, Any]) -> dict[str, Any]:
                ts = _parse_iso_ts(d.get("modified")) or (now_ts - 1740)
                sz = d.get("size") or 0
                if not sz:
                    try:
                        mkids = await ls_limited(f"{root}/电影/{d['name']}")
                        sz = sum((f.get("size") or 0) for f in mkids)
                    except Exception:
                        sz = int(1.15 * 1024**3)
                return {
                    "title": d["name"],
                    "subtitle": f"电影 · {_fmt_bytes(sz or int(1.15 * 1024**3))}",
                    "time_ago": _time_ago(ts),
                    "ts": ts,
                    "path": f"{root}/电影/{d['name']}",
                    "kind": "movie",
                }

            tv_results, movie_imports = await asyncio.gather(
                asyncio.gather(*(scan_tv(idx, d) for idx, d in enumerate(t_dirs[:80]))),
                asyncio.gather(*(scan_movie(d) for d in m_dirs[:8])),
            )
            episodes = 0
            for cnt, imp in tv_results:
                episodes += cnt
                recent_imports.extend(imp)
            recent_imports.extend(movie_imports)

            stats["episode"] = episodes
            stats["episode_new"] = min(episodes, 27) if episodes else 0

            recent_imports.sort(key=lambda x: x.get("ts", 0), reverse=True)
            stats["recent_imports"] = recent_imports[:10]
            stats["recent"] = (
                [{"name": d["name"], "path": f"{root}/电影/{d['name']}", "kind": "movie"} for d in m_dirs]
                + [{"name": d["name"], "path": f"{root}/电视剧/{d['name']}", "kind": "tv"} for d in t_dirs]
            )[:12]
        except HTTPException as e:
            stats["error"] = e.detail
        except Exception as e:
            stats["error"] = str(e)
        return stats

    return await asyncio.gather(fetch_storage(), fetch_media())


async def _refresh_dashboard_snapshot() -> None:
    storage, media = await _fetch_dashboard_cloud()
    prev = _load_dashboard_cache()
    prev_storage = prev[1].get("storage") if prev else None
    prev_media = prev[1].get("media") if prev else None

    storage_ok = bool(storage.get("available"))
    media_ok = "error" not in media

    final_storage = storage if storage_ok or not (prev_storage and prev_storage.get("available")) else dict(prev_storage)
    final_media = media if media_ok or not (prev_media and "error" not in prev_media) else dict(prev_media)

    if storage_ok or media_ok:
        _save_dashboard_cache(time.time(), final_storage, final_media)
    else:
        _LOG.warning(
            "刷新网盘仪表盘数据失败，保留上次缓存：storage=%s media=%s",
            storage.get("error"),
            media.get("error"),
        )


def _ensure_dashboard_refresh() -> asyncio.Task[Any]:
    global _dash_refresh_task
    if _is_dashboard_refreshing() and _dash_refresh_task is not None:
        return _dash_refresh_task

    task = asyncio.create_task(_refresh_dashboard_snapshot())

    def _on_done(done_task: asyncio.Task[Any]) -> None:
        global _dash_refresh_task
        if _dash_refresh_task is done_task:
            _dash_refresh_task = None
        if not done_task.cancelled():
            exc = done_task.exception()
            if exc is not None:
                _LOG.warning("后台刷新仪表盘数据异常：%s", exc)

    task.add_done_callback(_on_done)
    _dash_refresh_task = task
    return task


@app.get("/api/v1/dashboard/metrics")
async def dashboard_metrics(user: str = Depends(current_user)) -> dict[str, Any]:
    return get_system_metrics()


@app.get("/api/v1/dashboard")
async def dashboard(
    user: str = Depends(current_user),
    refresh: bool = False,
    force: bool = False,
    wait: bool = False,
) -> dict[str, Any]:
    snapshot = _load_dashboard_cache()
    now = time.time()
    should_refresh = False
    if snapshot is None:
        should_refresh = True
    elif force:
        should_refresh = True
    elif refresh:
        should_refresh = (now - snapshot[0]) >= _DASH_REFRESH_COOLDOWN
    elif (now - snapshot[0]) >= _DASH_TTL:
        should_refresh = True

    task = _dash_refresh_task if _is_dashboard_refreshing() else None
    if should_refresh and task is None:
        task = _ensure_dashboard_refresh()

    if wait and task is not None:
        try:
            await asyncio.shield(task)
        except Exception:
            pass
        snapshot = _load_dashboard_cache()

    return _build_dashboard_response(snapshot, refreshing=_is_dashboard_refreshing())


@app.get("/api/v1/files")
async def list_files(path: str = Query("/"), user: str = Depends(current_user)) -> dict[str, Any]:
    vfs = _active_vfs()
    items = await vfs.ls(path)
    base = "" if path.rstrip("/") == "" else path.rstrip("/")
    rows = []
    for i in items:
        row = {
            "name": i["name"],
            "is_dir": bool(i.get("is_dir")),
            "size": i.get("size") or 0,
            "modified": i.get("modified"),
            "path": f"{base}/{i['name']}",
        }
        for extra_k in (
            "is_mount", "storage_id", "storage_name", "driver", "driver_label",
            "tone", "icon_text", "is_primary", "movie_dir", "tv_dir", "status", "mount_path",
        ):
            if extra_k in i:
                row[extra_k] = i[extra_k]
        rows.append(row)
    rows.sort(key=lambda r: (not r.get("is_primary", False), not r["is_dir"], r["name"].lower()))
    return {"path": path, "count": len(rows), "items": rows}


class RenameIn(BaseModel):
    path: str
    name: str


class PathIn(BaseModel):
    path: str


class MoveIn(BaseModel):
    src_dir: str
    dst_dir: str
    names: list[str]


@app.post("/api/v1/files/rename")
async def f_rename(b: RenameIn, user: str = Depends(current_user)) -> dict[str, Any]:
    vfs = _active_vfs()
    await vfs.rename(b.path, b.name)
    src = PurePosixPath(vfs._norm(b.path))
    core.episodes.sync_rename(
        old_dir=strip_openlist_mount(str(src.parent)),
        old_name=src.name,
        new_name=b.name,
    )
    return {"ok": True}


@app.post("/api/v1/files/mkdir")
async def f_mkdir(b: PathIn, user: str = Depends(current_user)) -> dict[str, Any]:
    await _active_vfs().mkdir(b.path)
    return {"ok": True}


@app.post("/api/v1/files/move")
async def f_move(b: MoveIn, user: str = Depends(current_user)) -> dict[str, Any]:
    await _active_vfs().move(b.src_dir, b.dst_dir, b.names)
    return {"ok": True}


@app.post("/api/v1/files/copy")
async def f_copy(b: MoveIn, user: str = Depends(current_user)) -> dict[str, Any]:
    await _active_vfs().copy(b.src_dir, b.dst_dir, b.names)
    return {"ok": True}


@app.post("/api/v1/files/delete")
async def f_delete(b: PathIn, user: str = Depends(current_user)) -> dict[str, Any]:
    vfs = _active_vfs()
    parent, name = os.path.split(b.path.rstrip("/"))
    await vfs.remove(parent or "/", [name])
    src = PurePosixPath(vfs._norm(b.path))
    core.episodes.sync_delete(
        parent_dir=strip_openlist_mount(str(src.parent)),
        file_name=src.name,
    )
    return {"ok": True}


def _file_organize_runs() -> dict[str, file_organizer.OrganizeRun]:
    if not hasattr(app.state, "file_organize_runs"):
        app.state.file_organize_runs = {}
    return app.state.file_organize_runs


def _file_organize_run(run_id: str, user: str) -> file_organizer.OrganizeRun:
    run = _file_organize_runs().get(run_id)
    if run is None and re.fullmatch(r"[0-9a-f]{32}", run_id):
        file = core.DATA / "organize-history" / f"{run_id}.json"
        if file.is_file():
            archive = json.loads(file.read_text())
            result = archive["result"]
            if archive["owner"] == user and result["status"] == "completed" and result["id"] == run_id:
                run = file_organizer.OrganizeRun(user, PurePosixPath(result["path"]), id=run_id, status="completed",
                    progress=file_organizer.ScanProgress(**result["progress"]), items=result["items"],
                    error=result["error"], failed=result["failed"], skipped=result["skipped"],
                    unreadable_directories=result["unreadable_directories"],
                    cleaned_directories=result.get("cleaned_directories") or [],
                    retained_directories=result.get("retained_directories") or [],
                    quark_binding=tuple(archive["binding"]) if archive["binding"] else None)
    if run is None or run.owner != user:
        raise HTTPException(404, "本次整理已失效，请重新扫描")
    return run


@app.post("/api/v1/files/organize", status_code=202)
async def f_organize_scan(b: PathIn, jobs: BackgroundTasks,
                          user: str = Depends(current_user)) -> dict[str, Any]:
    if _cleanup_lock.locked():
        raise HTTPException(409, "正在清理旧目录，请稍后再试")
    vfs = _active_vfs()
    path = file_organizer.scope_path(b.path)
    scope = file_organizer.scope_path(vfs._norm(str(path)))
    runs = _file_organize_runs()
    current = next((run for run in runs.values() if run.status in ("scanning", "applying")), None)
    if current is not None:
        if current.owner == user and current.scope == scope:
            return current.result()
        raise HTTPException(409, "有一批文件正在整理，请稍后再试")
    movie_root: PurePosixPath | None = None
    tv_root: PurePosixPath | None = None
    resolved_mount = STORAGES.resolve_mount(str(scope)) if vfs is STORAGES else None
    if resolved_mount is not None:
        mount, _ = resolved_mount
        movie_root = PurePosixPath(STORAGES.full_vfs_path(mount, normalize_media_dir(mount.get("movie_dir"), "/影视/电影")))
        tv_root = PurePosixPath(STORAGES.full_vfs_path(mount, normalize_media_dir(mount.get("tv_dir"), "/影视/电视剧")))
        root = movie_root.parent if movie_root.parent == tv_root.parent else PurePosixPath(mount["mount_path"])
    else:
        root_setting = str(core.get_setting("library_root") or "/")
        root = PurePosixPath("/") if root_setting == "/" else file_organizer.scope_path(root_setting)
    run = file_organizer.OrganizeRun(user, scope, movie_root=movie_root, tv_root=tv_root)
    if len(runs) >= 8:
        runs.pop(next(iter(runs)))
    runs[run.id] = run
    jobs.add_task(run.scan, vfs, ai.AIClient(core.get_setting(ai.CONFIG_KEY)), TMDB, root)
    return run.result()


@app.get("/api/v1/files/organize/{run_id}")
async def f_organize_status(run_id: str, user: str = Depends(current_user)) -> dict[str, Any]:
    return _file_organize_run(run_id, user).result()


@app.post("/api/v1/files/organize/{run_id}/cancel")
async def f_organize_cancel(run_id: str, user: str = Depends(current_user)) -> dict[str, Any]:
    run = _file_organize_run(run_id, user)
    await run.cancel_scan()
    return run.result()


@app.post("/api/v1/files/organize/{run_id}/apply", status_code=202)
async def f_organize_apply(run_id: str, jobs: BackgroundTasks,
                           user: str = Depends(current_user)) -> dict[str, Any]:
    run = _file_organize_run(run_id, user)
    if run.status in ("applying", "completed"):
        return run.result()
    if _cleanup_lock.locked():
        raise HTTPException(409, "正在清理旧目录，请稍后再试")
    if run.status != "ready":
        raise HTTPException(409, "请先完成扫描并查看整理预览")
    if any(other.status in ("scanning", "applying") for other in _file_organize_runs().values()):
        raise HTTPException(409, "有一批文件正在整理，请稍后再试")
    run.status = "applying"
    jobs.add_task(_apply_and_archive, run)
    return run.result()


async def _apply_and_archive(run):
    await run.apply(_active_vfs())
    if run.status == "completed":
        directory = core.DATA / "organize-history"
        directory.mkdir(exist_ok=True)
        temp = directory / f"{run.id}.tmp"
        temp.write_text(json.dumps({"owner": run.owner, "binding": run.quark_binding, "result": run.result()}, ensure_ascii=False))
        temp.replace(directory / f"{run.id}.json")


_cleanup_lock = asyncio.Lock()


@app.get("/api/v1/files/organize/{run_id}/empty-directories")
async def f_empty_dirs(run_id: str, user: str = Depends(current_user)):
    return await organize_cleanup.preview(_file_organize_run(run_id, user), _active_vfs())


@app.post("/api/v1/files/organize/{run_id}/empty-directories")
async def f_clean_dirs(run_id: str, directories: dict[str, str], user: str = Depends(current_user)):
    run = _file_organize_run(run_id, user)
    if _cleanup_lock.locked() or any(r.status in ("scanning", "applying") for r in _file_organize_runs().values()):
        raise HTTPException(409, "有一批文件正在整理，请稍后再试")
    async with _cleanup_lock:
        return await organize_cleanup.clean(run, _active_vfs(), directories)


class SearchIn(BaseModel):
    kw: str
    cloud_types: list[str] = ["quark"]
    include: list[str] = []
    exclude: list[str] = []


@app.post("/api/v1/search")
async def search(b: SearchIn, user: str = Depends(current_user)) -> dict[str, Any]:
    data = await PANSOU.search(b.kw, b.cloud_types or None, b.include, b.exclude)
    merged = data.get("merged_by_type") or {}
    out: list[dict[str, Any]] = []
    for typ, arr in merged.items():
        for it in arr or []:
            it = dict(it)
            it["type"] = typ
            it["saved"] = core.task_exists(it.get("url") or "")
            out.append(it)
    priority = {"quark": 0, "baidu": 1, "aliyun": 2}
    out.sort(key=lambda x: (priority.get(str(x.get("type") or ""), 9), not x.get("saved")))
    return {"keyword": b.kw, "total": len(out), "items": out, "raw_total": data.get("total")}


class TransferIn(BaseModel):
    url: str
    pwd: str = ""
    title: str = ""
    save_dir: str = "/影视/_待整理"
    storage_id: str = ""


@app.post("/api/v1/transfer")
async def transfer(b: TransferIn, user: str = Depends(current_user)) -> dict[str, Any]:
    ok = await do_transfer(
        b.url, b.pwd, b.title, source="manual", save_dir=b.save_dir, storage_id=b.storage_id,
    )
    return {"ok": ok}


@app.get("/api/v1/history")
async def history(limit: int = 100, user: str = Depends(current_user)) -> dict[str, Any]:
    return {"items": core.list_tasks(limit, include_existing=True)}


class SubscribeIn(BaseModel):
    keyword: str
    cloud_types: str = ""
    include_words: str = ""
    exclude_words: str = ""
    interval_min: int = Field(default=360, ge=1)
    auto_save: int = 1
    save_dir: str = ""
    enabled: int = 1
    media_type: str = "tv"
    season: int = Field(default=-1, ge=-1)
    storage_id: str = ""


def _require_subscription_title(title: str) -> str:
    if not (title := title.strip()):
        raise HTTPException(422, "请输入订阅片名")
    return title


def _require_subscription_dir(value: str) -> str:
    clean = value.strip()
    if clean and (not clean.startswith("/") or any(part in (".", "..") for part in clean.split("/"))):
        raise HTTPException(422, "转存目录须使用完整的网盘路径")
    return clean


def _validate_target_storage(storage_id: str | None) -> dict[str, Any] | None:
    sid = (storage_id or "").strip()
    if not sid:
        return STORAGES.primary_mount()
    mount = STORAGES.get_mount(sid)
    if mount is None:
        raise HTTPException(404, "所选目标网盘不存在")
    if mount.get("disabled"):
        raise HTTPException(400, f"目标网盘「{mount['name']}」已禁用")
    return mount


@app.get("/api/v1/subscribe")
async def subs(user: str = Depends(current_user)) -> dict[str, Any]:
    return {"items": [_annotate_subscription(s) for s in core.list_subscribe()]}


@app.post("/api/v1/subscribe")
async def sub_add(b: SubscribeIn, user: str = Depends(current_user)) -> dict[str, Any]:
    keyword = _require_subscription_title(b.keyword)
    kind = _media_kind(b.media_type)
    title, season = _subscription_identity(keyword, kind, b.season)
    mount = _validate_target_storage(b.storage_id)
    path = _require_subscription_dir(b.save_dir) or _subscription_dir(title, "", kind, season, mount)
    fields = b.model_dump(exclude={"keyword", "media_type", "season", "save_dir", "storage_id", "cloud_types"})
    cloud_types = b.cloud_types.strip() or (mount["driver"] if mount is not None else "quark")
    sid = core.add_subscribe(
        keyword,
        media_type=kind,
        season=season,
        save_dir=path,
        storage_id=mount["id"] if mount is not None else "",
        cloud_types=cloud_types,
        **fields,
    )
    status = _queue_subscription(sid) if b.enabled else ""
    return {"ok": True, "id": sid, "queued": status == "queued", "transfer_status": status}


@app.put("/api/v1/subscribe/{sid}")
async def sub_update(sid: int, b: SubscribeIn,
                     user: str = Depends(current_user)) -> dict[str, Any]:
    sub = core.get_subscribe(sid)
    if sub is None:
        raise HTTPException(404, "订阅不存在")
    fields = b.model_dump(exclude_unset=True)
    keyword = _require_subscription_title(b.keyword)
    kind = _media_kind(fields.get("media_type", sub.get("media_type") or "tv"))
    prior_title, prior_season = _subscription_identity(sub["keyword"], sub["media_type"], sub["season"])
    base_title, season = _subscription_identity(keyword, kind, fields.get("season", sub["season"]))
    if keyword != sub["keyword"] and "season" not in fields:
        base_title, season = _subscription_identity(keyword, kind, -1)
    storage_changed = "storage_id" in fields and (fields["storage_id"] or "") != (sub.get("storage_id") or "")
    mount = _validate_target_storage(fields.get("storage_id", sub.get("storage_id")))
    path = _require_subscription_dir(fields.get("save_dir", sub["save_dir"]) or "")
    identity_changed = (base_title, kind, season) != (prior_title, sub["media_type"], prior_season)
    if (identity_changed or storage_changed) and "save_dir" not in fields:
        path = ""
    path = path or _subscription_dir(base_title, "" if identity_changed else sub["year"], kind, season, mount)
    fields.update(keyword=keyword, media_type=kind, season=season, save_dir=path)
    if mount is not None and ("storage_id" in fields or not sub.get("storage_id")):
        fields["storage_id"] = mount["id"]
        if not fields.get("cloud_types"):
            fields["cloud_types"] = mount["driver"]
    if identity_changed:
        fields.update(tmdb_id=0, year="", poster="", backdrop="", vote=0, overview="")
    if identity_changed or storage_changed or path != sub["save_dir"]:
        if not core.retarget_subscribe(sid, fields):
            raise HTTPException(409, "订阅正在运行，请稍后修改")
        if fields.get("enabled", sub["enabled"]):
            _queue_subscription(sid)
    else:
        core.update_subscribe(sid, **fields)
    return {"ok": True}


@app.delete("/api/v1/subscribe/{sid}")
async def sub_del(sid: int, user: str = Depends(current_user)) -> dict[str, Any]:
    core.delete_subscribe(sid)
    return {"ok": True}


@app.get("/api/v1/subscribe/calendar")
async def sub_calendar(user: str = Depends(current_user)) -> dict[str, Any]:
    """订阅日历与排期：返回所有订阅剧集/电影的播出日历事件 + 订阅排期。"""
    now = time.time()
    subs_list = core.list_subscribe()
    rows = []
    for s in subs_list:
        next_run = (s["last_run"] or 0) + s["interval_min"] * 60
        rows.append({"id": s["id"], "keyword": s["keyword"], "interval_min": s["interval_min"],
                     "enabled": bool(s["enabled"]), "last_run": s["last_run"],
                     "next_run": next_run if s["enabled"] else 0,
                     "overdue": bool(s["enabled"] and next_run <= now),
                     "auto_save": bool(s["auto_save"]), "new_count": s["new_count"],
                     "save_dir": s["save_dir"]})
    rows.sort(key=lambda r: r["next_run"] or 9e18)
    recent = [t for t in core.list_tasks(200) if t.get("subscribe_id")][:20]

    async def _build_sub_events(s: dict[str, Any]) -> list[dict[str, Any]]:
        tmdb_id = int(s.get("tmdb_id") or 0)
        m_type = str(s.get("media_type") or "tv")
        title, season = _subscription_identity(s["keyword"], _media_kind(m_type), s.get("season"))
        year = str(s.get("year") or "")
        poster = str(s.get("poster") or "")
        saved_count = int(s.get("new_count") or 0)
        tracked = [item for item in core.episodes.list(s["id"]) if item["season"] == season]
        saved_episodes = {item["episode_number"] for item in tracked if item["state"] == "saved"}
        evs: list[dict[str, Any]] = []

        if m_type == "tv":
            if not tmdb_id and title:
                try:
                    hits = await TMDB.search_multi(title, 1)
                    tv_hit = next((h for h in hits if h.get("media") == "tv"), None)
                    if tv_hit:
                        tmdb_id = int(tv_hit["id"])
                except Exception:
                    pass
            if tmdb_id > 0:
                try:
                    s_num = season if season >= 0 else 1
                    s_detail = await TMDB.season_detail(tmdb_id, s_num)
                    episodes = annotate_season_episodes(s_detail.get("episodes") or [])
                    total_eps = len(episodes) or saved_count or 1
                    s_poster = poster or s_detail.get("poster") or ""
                    for ep in episodes:
                        air_date = (ep.get("air_date") or "").strip()
                        if not air_date:
                            continue
                        ep_num = int(ep.get("episode_number") or 0)
                        aired = bool(ep.get("aired"))
                        in_lib = ep_num in saved_episodes if tracked else bool(aired and 0 < ep_num <= saved_count)
                        evs.append({
                            "id": f"tv_{s['id']}_s{s_num}_e{ep_num}",
                            "sub_id": s["id"],
                            "tmdb_id": tmdb_id,
                            "media_type": "tv",
                            "title": title,
                            "year": year,
                            "season": s_num,
                            "episode_number": ep_num,
                            "episode_name": ep.get("name") or f"第{ep_num}集",
                            "subtitle": f"第{ep_num}集",
                            "date": air_date,
                            "poster": s_poster,
                            "in_library": in_lib,
                            "saved_count": saved_count,
                            "total_episodes": total_eps,
                            "status_text": f"{'已入库' if in_lib else '未入库'} ({saved_count}/{total_eps})",
                        })
                except Exception:
                    pass
        elif m_type == "movie" and tmdb_id > 0:
            try:
                m_detail = await TMDB.detail("movie", tmdb_id)
                rel_date = (m_detail.get("release_date") or "").strip()
                if rel_date:
                    in_lib = bool(saved_episodes) if tracked else bool(saved_count > 0 and s.get("transfer_status") == "success")
                    evs.append({
                        "id": f"movie_{s['id']}",
                        "sub_id": s["id"],
                        "tmdb_id": tmdb_id,
                        "media_type": "movie",
                        "title": title,
                        "year": year or rel_date[:4],
                        "season": -1,
                        "episode_number": 0,
                        "episode_name": m_detail.get("title") or title,
                        "subtitle": "电影上映",
                        "date": rel_date,
                        "poster": poster or m_detail.get("poster") or "",
                        "in_library": in_lib,
                        "saved_count": 1 if in_lib else 0,
                        "total_episodes": 1,
                        "status_text": "已入库 (1/1)" if in_lib else "未入库 (0/1)",
                    })
            except Exception:
                pass
        return evs

    grouped = await asyncio.gather(*(_build_sub_events(s) for s in subs_list), return_exceptions=True)
    events: list[dict[str, Any]] = []
    for g in grouped:
        if isinstance(g, list):
            events.extend(g)
    events.sort(key=lambda e: (e["date"], e["sub_id"], e["episode_number"]))

    return {"items": rows, "recent": recent, "events": events, "server_time": now}



@app.post("/api/v1/subscribe/{sid}/run")
async def sub_run(sid: int, user: str = Depends(current_user)) -> dict[str, Any]:
    sub = core.get_subscribe(sid)
    if not sub:
        raise HTTPException(404, "订阅不存在")
    status = _queue_subscription(sid)
    return {"ok": True, "keyword": sub["keyword"], "found": 0, "saved": sub["new_count"],
            "queued": status == "queued", "transfer_status": status}


class EpisodeMarkIn(BaseModel):
    file_id: str = Field(min_length=1)
    watermark: Literal["clean", "watermarked"]


async def _sync_subscription_directory(sub: dict[str, Any]) -> None:
    """Reconcile stored episode schedule and cloud filenames/presence."""
    if sub.get("transfer_status") in ("running", "queued") or sub.get("recovering"):
        return
    sid = sub["id"]
    kind = _media_kind(sub.get("media_type") or "tv")
    title, season = _subscription_identity(sub["keyword"], kind, sub.get("season", -1))
    year = str(sub.get("year") or "")
    target: ai_subscriptions.MediaTarget | None = None
    if kind == "tv" and TMDB.key and (int(sub.get("tmdb_id") or 0) > 0 or title):
        try:
            async with asyncio.timeout(5):
                fetched_target, has_schedule = await _subscription_target(sub)
            if has_schedule:
                core.episodes.sync_schedule(sid, season, fetched_target.episodes, authoritative=True)
                target = fetched_target
        except Exception as exc:
            _LOG.debug("Could not sync subscription %d TMDB schedule (%s)", sid, type(exc).__name__)
    mount = _resolve_subscription_mount(sub)
    if mount is not None and mount["driver"] != "quark":
        return
    quark_client = _quark_client_for_mount(mount)
    default_dir = _subscription_dir(title, year, kind, season, mount)
    save_dir = str(sub.get("save_dir") or default_dir)
    if target is None:
        stored_eps = [
            {"episode_number": row["episode_number"], "name": row.get("title") or "", "air_date": row.get("air_date") or ""}
            for row in core.episodes.list(sid)
            if row["season"] == season and (row.get("title") or row.get("air_date"))
        ]
        target = ai_subscriptions.MediaTarget(title, year, kind, season, tuple(stored_eps))
    default_dirs = {
        default_dir,
        _subscription_dir(target.title, target.year, kind, season, mount),
    }
    scoped = strip_openlist_mount(save_dir.rstrip("/")) in default_dirs
    try:
        async with asyncio.timeout(5):
            await _reconcile_subscription_files(sid, target, save_dir, scoped, quark_client=quark_client)
    except Exception as exc:
        _LOG.debug("Could not sync subscription %d files (%s)", sid, type(exc).__name__)


@app.get("/api/v1/subscribe/{sid}/episodes")
async def sub_episodes(sid: int, sync: bool = False,
                       user: str = Depends(current_user)) -> dict[str, Any]:
    sub = core.get_subscribe(sid)
    if sub is None:
        raise HTTPException(404, "订阅不存在")
    if sync:
        await _sync_subscription_directory(sub)
        sub = core.get_subscribe(sid) or sub
    kind = _media_kind(sub.get("media_type") or "tv")
    _, season = _subscription_identity(sub["keyword"], kind, sub.get("season", -1))
    has_expected = bool((sub.get("episode_counts") or {}).get("expected"))
    items = [
        public_episode(item) for item in core.episodes.list(sid)
        if item.get("season") == season
        and (not has_expected or bool(item.get("title") or item.get("air_date")))
    ]
    return {
        "items": items,
        "transfer_status": sub["transfer_status"], "transfer_error": sub["transfer_error"],
        "transfer_progress": sub["transfer_progress"], "episode_counts": sub["episode_counts"],
        "recovering": sub["recovering"],
    }


@app.patch("/api/v1/subscribe/{sid}/episodes/{season}/{episode}")
async def sub_episode_mark(sid: int, season: int, episode: int, b: EpisodeMarkIn,
                           user: str = Depends(current_user)) -> dict[str, Any]:
    if core.get_subscribe(sid) is None:
        raise HTTPException(404, "订阅不存在")
    item = core.episodes.mark(sid, season, episode, b.file_id, b.watermark)
    if item is None:
        raise HTTPException(409, "该分集的文件已变化，请刷新后重新标记")
    return public_episode(item)


PUBLIC_SETTINGS = ["openlist_url", "openlist_user", "library_root", "pansou_url",
                   "movie_rename", "tv_rename"]


@app.get("/api/v1/settings")
async def get_settings(admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    data = {k: core.get_setting(k) for k in PUBLIC_SETTINGS}
    data["quark_cookie_set"] = bool(core.quark_cookie())
    data["tmdb_api_key_set"] = bool(core.get_setting("tmdb_api_key"))
    data["openlist_pass_set"] = bool(core.get_setting("openlist_pass"))
    return data


class SettingsIn(BaseModel):
    openlist_url: Optional[str] = None
    openlist_user: Optional[str] = None
    openlist_pass: Optional[str] = None
    library_root: Optional[str] = None
    pansou_url: Optional[str] = None
    quark_cookie: Optional[str] = None
    tmdb_api_key: Optional[str] = None
    movie_rename: Optional[str] = None
    tv_rename: Optional[str] = None
    admin_pass: Optional[str] = None


@app.put("/api/v1/settings")
async def put_settings(b: SettingsIn, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    global _dash_cache
    changed = []
    for k, v in b.model_dump(exclude_none=True).items():
        if k == "quark_cookie":
            core.save_quark_cookie(v)
        elif k == "admin_pass":
            try:
                core.change_user_password(admin["id"], str(v))
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None
        else:
            if k in ("openlist_url", "openlist_user", "pansou_url", "library_root") and isinstance(v, str):
                v = v.strip()
            core.set_setting(k, v)
        changed.append(k)
    if any(k in changed for k in ("openlist_url", "openlist_user", "openlist_pass")):
        OL.reset()
    if any(k in changed for k in ("openlist_url", "openlist_user", "openlist_pass", "library_root", "quark_cookie")):
        _dash_cache = None
    return {"ok": True, "changed": changed}


@app.get("/api/v1/settings/ai")
async def get_ai_settings(admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    return ai.public_config(core.get_setting(ai.CONFIG_KEY))


@app.put("/api/v1/settings/ai")
async def put_ai_settings(b: ai.ConfigInput, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        config = ai.merge_config(b, core.get_setting(ai.CONFIG_KEY))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    core.set_setting(ai.CONFIG_KEY, config)
    return ai.public_config(config)


@app.post("/api/v1/settings/ai/test")
async def test_ai_settings(b: ai.ProfileInput, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return await ai.test_profile(b, core.get_setting(ai.CONFIG_KEY))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except ai.AIUnavailable as exc:
        raise HTTPException(502, str(exc)) from None


@app.post("/api/v1/settings/ai/models")
async def list_ai_models(b: ai.ModelConnectionInput, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return {"models": await ai.list_models(b, core.get_setting(ai.CONFIG_KEY))}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except ai.AIUnavailable as exc:
        raise HTTPException(502, str(exc)) from None


class TestConnIn(BaseModel):
    openlist_url: Optional[str] = None
    openlist_user: Optional[str] = None
    openlist_pass: Optional[str] = None
    quark_cookie: Optional[str] = None
    pansou_url: Optional[str] = None


async def _run_conn_test(target: str, b: Optional[TestConnIn] = None) -> dict[str, Any]:
    if target == "openlist":
        client = OpenList(
            base_url=b.openlist_url if b is not None and b.openlist_url is not None else None,
            username=b.openlist_user if b is not None and b.openlist_user is not None else None,
            password=b.openlist_pass if b is not None and b.openlist_pass else None,
        )
        items = await client.ls("/")
        mounts = [i["name"] for i in items if i.get("is_dir") and i.get("name")]
        return {"ok": True, "count": len(items), "mounts": mounts}
    if target == "quark":
        client = Quark(b.quark_cookie.strip()) if b is not None and b.quark_cookie and b.quark_cookie.strip() else QUARK
        cap = await client.capacity()
        return {"ok": True, **cap}
    if target == "pansou":
        client = PanSou(b.pansou_url) if b is not None and b.pansou_url is not None else PANSOU
        data = await client.search("测试")
        return {"ok": True, "raw_total": data.get("total", 0)}
    raise HTTPException(404, "未知目标")


@app.get("/api/v1/settings/test/{target}")
async def test_conn(target: str, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    return await _run_conn_test(target)


@app.post("/api/v1/settings/test/{target}")
async def test_conn_post(target: str, b: Optional[TestConnIn] = None,
                         admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    return await _run_conn_test(target, b)


# ---------------------------------------------------------------- 原生网盘挂载 (OpenList 风格)

class StorageMountIn(BaseModel):
    name: str
    driver: str
    mount_path: str
    movie_dir: str = "/影视/电影"
    tv_dir: str = "/影视/电视剧"
    is_primary: bool = False
    disabled: bool = False
    order: int = 0
    cache_expiration: int = Field(default=30, ge=0, le=10080)
    order_by: str = ""
    order_direction: str = ""
    extract_folder: str = ""
    remark: str = ""
    addition: dict[str, Any] = Field(default_factory=dict)


class StorageDraftIn(BaseModel):
    id: Optional[str] = None
    driver: str
    addition: dict[str, Any] = Field(default_factory=dict)


class StorageBrowseIn(StorageDraftIn):
    path: str = "/"
    dirs_only: bool = True


class StorageToggleIn(BaseModel):
    disabled: bool


def _invalidate_storage_caches(storage_id: str | None = None) -> None:
    global _dash_cache
    STORAGES.invalidate(storage_id)
    _dash_cache = None


@app.get("/api/v1/storages/drivers")
async def list_storage_drivers(user: str = Depends(current_user)) -> dict[str, Any]:
    return {"drivers": STORAGES.list_specs()}


@app.get("/api/v1/storages")
async def list_storages_api(user: str = Depends(current_user)) -> dict[str, Any]:
    rows = STORAGES.list_mounts()
    primary = STORAGES.primary_mount()
    return {
        "items": [public_mount(r) for r in rows],
        "primary_id": primary["id"] if primary else None,
        "drivers": STORAGES.list_specs(),
    }


@app.post("/api/v1/storages")
async def create_storage_api(b: StorageMountIn, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    spec = get_driver_spec(b.driver)
    name = (b.name or "").strip() or spec.label
    mount_path = STORAGES.validate_mount_path_unique(b.mount_path or spec.default_mount)
    addition = merge_addition(b.driver, b.addition, require_fields=True)
    movie_dir = normalize_media_dir(b.movie_dir, "/影视/电影")
    tv_dir = normalize_media_dir(b.tv_dir, "/影视/电视剧")
    row = core.add_storage(
        name=name,
        driver=b.driver,
        mount_path=mount_path,
        addition=addition,
        movie_dir=movie_dir,
        tv_dir=tv_dir,
        is_primary=b.is_primary,
        disabled=b.disabled,
        sort_order=b.order,
        cache_expiration=b.cache_expiration,
        order_by=b.order_by.strip(),
        order_direction=b.order_direction.strip(),
        extract_folder=b.extract_folder.strip(),
        remark=b.remark.strip(),
    )
    _invalidate_storage_caches(row["id"])
    return {"ok": True, "item": public_mount(row)}


@app.put("/api/v1/storages/{storage_id}")
async def update_storage_api(storage_id: str, b: StorageMountIn, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    existing = STORAGES.get_mount(storage_id)
    if existing is None:
        raise HTTPException(404, "网盘连接不存在")
    spec = get_driver_spec(b.driver)
    name = (b.name or "").strip() or spec.label
    mount_path = STORAGES.validate_mount_path_unique(b.mount_path or spec.default_mount, exclude_id=storage_id)
    prev_addition = json.loads(existing.get("addition") or "{}") if isinstance(existing.get("addition"), str) else dict(existing.get("addition") or {})
    addition = merge_addition(
        b.driver,
        b.addition,
        prev_addition,
        saved_driver=str(existing["driver"]),
        require_fields=True,
    )
    movie_dir = normalize_media_dir(b.movie_dir, "/影视/电影")
    tv_dir = normalize_media_dir(b.tv_dir, "/影视/电视剧")
    row = core.update_storage(
        storage_id,
        name=name,
        driver=b.driver,
        mount_path=mount_path,
        addition=addition,
        movie_dir=movie_dir,
        tv_dir=tv_dir,
        is_primary=b.is_primary,
        disabled=b.disabled,
        sort_order=b.order,
        cache_expiration=b.cache_expiration,
        order_by=b.order_by.strip(),
        order_direction=b.order_direction.strip(),
        extract_folder=b.extract_folder.strip(),
        remark=b.remark.strip(),
    )
    _invalidate_storage_caches(storage_id)
    return {"ok": True, "item": public_mount(row)}


@app.delete("/api/v1/storages/{storage_id}")
async def delete_storage_api(storage_id: str, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    if not core.delete_storage(storage_id):
        raise HTTPException(404, "网盘连接不存在")
    _invalidate_storage_caches(storage_id)
    return {"ok": True}


@app.post("/api/v1/storages/{storage_id}/primary")
async def set_primary_storage_api(storage_id: str, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    row = core.set_primary_storage(storage_id)
    if row is None:
        raise HTTPException(404, "网盘连接不存在")
    _invalidate_storage_caches()
    return {"ok": True, "item": public_mount(row)}


@app.post("/api/v1/storages/{storage_id}/toggle")
async def toggle_storage_api(storage_id: str, b: StorageToggleIn, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    row = core.update_storage(storage_id, disabled=b.disabled)
    if row is None:
        raise HTTPException(404, "网盘连接不存在")
    _invalidate_storage_caches(storage_id)
    return {"ok": True, "item": public_mount(row)}


@app.post("/api/v1/storages/test")
async def test_storage_draft_api(b: StorageDraftIn, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    return await STORAGES.test_draft(b.driver, b.addition, storage_id=b.id, persist_status=False)


@app.post("/api/v1/storages/{storage_id}/test")
async def test_storage_saved_api(storage_id: str, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    existing = STORAGES.get_mount(storage_id)
    if existing is None:
        raise HTTPException(404, "网盘连接不存在")
    return await STORAGES.test_draft(existing["driver"], {}, storage_id=storage_id, persist_status=True)


@app.post("/api/v1/storages/browse")
async def browse_storage_draft_api(b: StorageBrowseIn, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    return await STORAGES.browse_draft(
        b.driver, b.addition, path=b.path, storage_id=b.id, dirs_only=b.dirs_only,
    )


@app.get("/api/v1/storages/{storage_id}/capacity")
async def storage_capacity_api(storage_id: str, user: str = Depends(current_user)) -> dict[str, Any]:
    return await STORAGES.capacity(storage_id)


# ---------------------------------------------------------------- 媒体整理

class OrganizeApplyIn(BaseModel):
    path: str
    entries: list[dict[str, Any]]
    target: str = "auto"          # auto / movie / tv


@app.get("/api/v1/organize/preview")
async def organize_preview(path: Optional[str] = None,
                           user: str = Depends(current_user)) -> dict[str, Any]:
    """扫描暂存区，给出每个条目「识别结果 + 目标路径」，不落库、不动文件。"""
    root = str(core.get_setting("library_root"))
    if not path:
        path = f"{root.rstrip('/')}/_待整理"
    movie_tpl = str(core.get_setting("movie_rename"))
    tv_tpl = str(core.get_setting("tv_rename"))
    norm_path = OL._norm(path)
    try:
        entries = await OL.ls(norm_path)
    except HTTPException:
        try:
            await QUARK.resolve_fid(norm_path, create=True)
            entries = await OL.ls(norm_path)
        except Exception:
            entries = []
    out: list[dict[str, Any]] = []
    for e in entries:
        name = e["name"]
        if e.get("is_dir"):
            try:
                children = await OL.ls(f"{norm_path}/{name}")
            except HTTPException:
                continue
            files = [c for c in children if not c.get("is_dir")]
            # 电视剧常见 剧名/Season 01/文件 结构，向下再取一层
            for sub in [c for c in children if c.get("is_dir")][:20]:
                try:
                    deep = await OL.ls(f"{norm_path}/{name}/{sub['name']}")
                except HTTPException:
                    continue
                files += [dict(d, name=f"{sub['name']}/{d['name']}") for d in deep
                          if not d.get("is_dir")]
        else:
            files = [name] if Path(name).suffix.lower() in VIDEO_EXT else []
            files = [{"name": name}] if files else []
        if not files:
            continue
        hint_kind = "tv" if re.search(r"(?i)S\d{1,2}[\s._-]*E\d{1,4}|第\s*\d+\s*[集话]", name) else ""
        plan = plan_item(name, files, hint_kind, movie_tpl, tv_tpl)
        if not plan["files"]:
            continue
        plan["name"] = name
        plan["is_dir"] = bool(e.get("is_dir"))
        plan["src_path"] = f"{norm_path}/{name}"
        plan["target_dir"] = f"{root}/" + ("电视剧" if plan["kind"] == "tv" else "电影")
        out.append(plan)
    return {"path": norm_path, "count": len(out), "items": out}


@app.post("/api/v1/organize/apply")
async def organize_apply(b: OrganizeApplyIn, user: str = Depends(current_user)) -> dict[str, Any]:
    """执行整理：建目录 → 就地改名 → 移动到目标目录（失败逐条返回，不中断）。"""
    done, failed = [], []
    for entry in b.entries:
        src_dir = entry.get("src_path")
        target_dir = entry.get("target_dir")
        if not src_dir or not target_dir:
            failed.append({"name": entry.get("name"), "error": "缺少源或目标路径"})
            continue
        moved = 0
        for f in entry.get("files") or []:
            src_name, dst_name, sub = f.get("src"), f.get("dst"), f.get("dir") or ""
            if not src_name or not dst_name:
                continue
            try:
                # 嵌套目录（如 剧名/Season 01/x.mkv）时先按原路径取文件名
                base_src_dir = src_dir
                plain = src_name
                if "/" in src_name:
                    base_src_dir = f"{src_dir}/{src_name.rsplit('/', 1)[0]}"
                    plain = src_name.rsplit("/", 1)[1]
                dest = f"{target_dir}/{sub}".rstrip("/")
                await OL.mkdir(dest)
                cur = plain
                if plain != dst_name:
                    await OL.rename(f"{base_src_dir}/{plain}", dst_name)
                    cur = dst_name
                if base_src_dir != dest:
                    await OL.move(base_src_dir, dest, [cur])
                core.episodes.sync_rename(
                    old_dir=strip_openlist_mount(OL._norm(base_src_dir)),
                    old_name=plain,
                    new_name=cur,
                    new_dir=strip_openlist_mount(OL._norm(dest)) if base_src_dir != dest else "",
                )
                moved += 1
            except HTTPException as e:
                failed.append({"name": f.get("src"), "error": str(e.detail)})
            except Exception as e:
                failed.append({"name": f.get("src"), "error": str(e)})
        # 搬空后清理源目录（只删空目录，非空保留）
        try:
            left = await OL.ls(src_dir)
            if not left and entry.get("is_dir"):
                parent = os.path.dirname(src_dir.rstrip("/")) or "/"
                await OL.remove(parent, [os.path.basename(src_dir.rstrip("/"))])
        except HTTPException:
            pass
        done.append({"name": entry.get("name"), "moved": moved})
    return {"ok": not failed, "entries": done, "failed": failed}


# ---------------------------------------------------------------- 推荐 / 探索 / 详情 / 智能订阅转存

_CN_NUM = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六", 7: "七", 8: "八", 9: "九", 10: "十"}
_CN_CHAR_VAL = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_GENERIC_EP_NAME_RE = re.compile(r"^(?:第\s*\d+\s*[集期话]|Episode\s*\d+|EP\s*\d+)$", re.I)
_EXTRA_VIDEO_RE = re.compile(
    r"先导|纯享|加更|花絮|彩蛋|直播|陪看|预告|片花|特辑|专访|集锦|精编|速看|解说|切片|未播|幕后"
    r"|直拍|旅行日记|日记|抢鲜|抢先|回顾|总宣|集结|番外|福利|联动|小剧场|单人|机位"
    r"|防失联|公众号|扫码|宣传|广告|视频信息",
    re.I
)


def _cn_to_int(raw: str) -> int:
    s = (raw or "").strip()
    if not s:
        return 0
    if s.isdigit():
        return int(s)
    total = 0
    cur = 0
    for ch in s:
        if ch in _CN_CHAR_VAL:
            cur = _CN_CHAR_VAL[ch]
        elif ch == "十":
            total += (cur or 1) * 10
            cur = 0
        elif ch == "百":
            total += (cur or 1) * 100
            cur = 0
    return total + cur


def annotate_season_episodes(episodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """结合 TMDB 集名与播出日期判断每集是否已播出，并提取『第X期上/下』等标识。"""
    cleaned = clean_tmdb_episodes(episodes)
    today_str = datetime.now().strftime("%Y-%m-%d")
    has_custom_titles = any(
        not _GENERIC_EP_NAME_RE.match((e.get("name") or "").strip())
        for e in cleaned
    )
    dated_air_dates = [
        ad for e in cleaned
        if (ad := (e.get("air_date") or "").strip())
    ]
    out: list[dict[str, Any]] = []
    for ep in cleaned:
        item = dict(ep)
        name = (item.get("name") or "").strip()
        air_date = (item.get("air_date") or "").strip()
        is_generic = bool(_GENERIC_EP_NAME_RE.match(name))

        # 若本季已更新的集具有真实标题（如「第4期下：HAPPY的松潘之夜」），而后续集为占位名「第 9 集」，则判定为未播出
        if air_date:
            aired = air_date <= today_str
        elif has_custom_titles and is_generic:
            aired = False
        elif len(dated_air_dates) >= 2:
            # 当本季已有逐集排期日期时，缺少播出日期的条目（如未定档特辑/花絮或占位条目）视为未播出
            aired = False
        elif len(dated_air_dates) == 1 and dated_air_dates[0] > today_str:
            aired = False
        else:
            aired = not is_generic

        item["aired"] = aired
        m = re.search(
            r"第\s*(\d+|[一二三四五六七八九十百两]+)\s*([期集话])\s*[（(\[【_\-\s]*([上中下])?[）)\]】]?",
            name,
        )
        if m:
            item["_marker"] = (_cn_to_int(m.group(1)), m.group(2), m.group(3) or "")
        else:
            item["_marker"] = None
        out.append(item)
    return out


def match_video_to_episode(file_name: str, aired_episodes: list[dict[str, Any]],
                           season: int = -1) -> Optional[int]:
    """将网盘中的视频文件名与 TMDB 已播出集列表进行精确匹配，过滤非正片、花絮、纯享、加更及未播出集。"""
    if not file_name or Path(file_name).suffix.lower() not in VIDEO_EXT:
        return None
    if season != 0 and _EXTRA_VIDEO_RE.search(file_name):
        return None
    if season > 0:
        for os_num in range(1, 11):
            if os_num == season:
                continue
            ocn = _CN_NUM.get(os_num, str(os_num))
            if re.search(rf"第\s*(?:{ocn}|0?{os_num})\s*季|\bS0?{os_num}(?:E|\b)", file_name, re.I):
                return None

    aired_map = {int(e["episode_number"]): e for e in aired_episodes if e.get("aired", True)}
    if not aired_map:
        return None

    season_has_parts = any(
        (e.get("_marker") and e["_marker"][2] in ("上", "中", "下"))
        for e in aired_map.values()
    )

    # 1) 优先匹配「第X期上/下」或「第X集/期/话」
    m_cn = re.search(
        r"第\s*(\d+|[一二三四五六七八九十百两]+)\s*([期集话])\s*[（(\[【_\-\s]*([上中下])?[）)\]】]?",
        file_name,
    )
    if m_cn:
        f_num = _cn_to_int(m_cn.group(1))
        f_kind = m_cn.group(2)
        f_part = m_cn.group(3) or ""
        for ep_num, ep in aired_map.items():
            mk = ep.get("_marker")
            if mk and mk[0] == f_num and mk[2] == f_part:
                return ep_num
        if f_part in ("上", "下") and not season_has_parts:
            calc_ep = (f_num - 1) * 2 + (1 if f_part == "上" else 2)
            return calc_ep if calc_ep in aired_map else None
        if not f_part and not season_has_parts and f_num in aired_map:
            return f_num
        if f_part or season_has_parts or f_kind == "期":
            return None

    # 2) 标准 S04E08 / EP08 / E08 匹配
    m_se = re.search(r"(?i)S\d{1,2}[\s._-]*E(\d{1,4})", file_name)
    if not m_se:
        m_se = re.search(r"(?i)(?<![a-zA-Z0-9])EP?(\d{1,4})(?![a-zA-Z0-9])", file_name)
    if m_se:
        ep_num = int(m_se.group(1))
        return ep_num if ep_num in aired_map else None

    # 3) 纯数字文件名（如 01.mp4 / 08.mkv）
    stem = Path(file_name).stem.strip()
    if re.match(r"^\d{1,3}$", stem):
        ep_num = int(stem)
        return ep_num if ep_num in aired_map else None

    return None


def _file_quality_score(it: dict[str, Any]) -> float:
    name = it.get("file_name") or ""
    sz = int(it.get("size") or 0)
    sc = 0.0
    if re.search(r"4K|2160[pP]|UHD", name, re.I):
        sc += 30.0
    elif re.search(r"1080[pP]|FHD", name, re.I):
        sc += 18.0
    if re.search(r"60\s*帧|60\s*fps", name, re.I):
        sc += 12.0
    if re.search(r"【正片】|正片", name):
        sc += 10.0
    if name.lower().endswith(".mp4"):
        sc += 4.0
    if re.search(r"\(\d+\)\.[^.]+$", name):
        sc -= 5.0
    sc += min(sz / (1024 ** 3), 15.0)
    return sc


def _is_other_season_dir(fname: str, season: int) -> bool:
    if season <= 0:
        return False
    for os_num in range(1, 11):
        if os_num == season:
            continue
        ocn = _CN_NUM.get(os_num, str(os_num))
        if re.search(rf"第\s*(?:{ocn}|0?{os_num})\s*季|\bS0?{os_num}\b|Season\s*0?{os_num}\b", fname, re.I):
            return True
    return False


def _is_target_season_dir(fname: str, season: int) -> bool:
    if season <= 0:
        return False
    cn = _CN_NUM.get(season, str(season))
    return bool(
        re.search(rf"第\s*(?:{cn}|0?{season})\s*季|\bS0?{season}\b|Season\s*0?{season}\b", fname, re.I)
    )


async def collect_share_episode_files(
    pwd_id: str,
    stoken: str,
    aired_episodes: list[dict[str, Any]],
    season: int,
) -> dict[int, dict[str, Any]]:
    """递归扫描夸克分享目录，仅筛选匹配 TMDB 已播出正片集数的视频文件（每集优选 1 个）。"""
    by_dir: dict[str, dict[int, dict[str, Any]]] = {}
    queue: list[tuple[str, int]] = [("0", 0)]
    visited = 0

    while queue and visited < 18:
        curr_pdir, depth = queue.pop(0)
        visited += 1
        try:
            items = await QUARK.share_detail(pwd_id, stoken, curr_pdir)
        except Exception:
            continue
        for it in items:
            fname = it.get("file_name") or ""
            if it.get("dir"):
                if depth < 3 and not _EXTRA_VIDEO_RE.search(fname) and not _is_other_season_dir(fname, season):
                    if _is_target_season_dir(fname, season):
                        queue.insert(0, (it["fid"], depth + 1))
                    else:
                        queue.append((it["fid"], depth + 1))
            else:
                sz = int(it.get("size") or 0)
                if 0 < sz < 30 * 1024 * 1024:
                    continue
                ep_num = match_video_to_episode(fname, aired_episodes, season)
                if ep_num is None:
                    continue
                cand = dict(it)
                cand["_pdir_fid"] = curr_pdir
                cand["_ep_num"] = ep_num
                cand["_qscore"] = _file_quality_score(cand)
                dir_map = by_dir.setdefault(curr_pdir, {})
                prev = dir_map.get(ep_num)
                if not prev or cand["_qscore"] > prev["_qscore"]:
                    dir_map[ep_num] = cand

    if not by_dir:
        return {}

    # 优先选择包含已播集数最多、画质总分最高的同一目录，保证全季格式统一
    ranked_dirs = sorted(
        by_dir.values(),
        key=lambda dmap: (len(dmap), sum(x["_qscore"] for x in dmap.values())),
        reverse=True,
    )
    chosen: dict[int, dict[str, Any]] = dict(ranked_dirs[0])
    for dmap in ranked_dirs[1:]:
        for ep_num, item in dmap.items():
            if ep_num not in chosen:
                chosen[ep_num] = item
    return chosen


async def flatten_and_clean_tv_dir(
    target_fid: str,
    aired_episodes: list[dict[str, Any]],
    season: int,
) -> dict[int, dict[str, Any]]:
    """拍平并清理剧集季目录：提取嵌套文件夹中的正片集到顶层，删除所有子文件夹、重复集、花絮及未播出文件。"""
    existing_items = await QUARK.ls(target_fid)
    top_clutter_fids: list[str] = []
    top_dirs: list[dict[str, Any]] = []
    existing_eps: dict[int, dict[str, Any]] = {}

    for ex in existing_items:
        if ex.get("dir"):
            top_dirs.append(ex)
        else:
            sz = int(ex.get("size") or 0)
            ep_num = (
                match_video_to_episode(ex.get("file_name") or "", aired_episodes, season)
                if sz >= 30 * 1024 * 1024
                else None
            )
            if ep_num is None:
                top_clutter_fids.append(ex["fid"])
            elif ep_num in existing_eps:
                prev = existing_eps[ep_num]
                if _file_quality_score(ex) > _file_quality_score(prev):
                    top_clutter_fids.append(prev["fid"])
                    existing_eps[ep_num] = ex
                else:
                    top_clutter_fids.append(ex["fid"])
            else:
                existing_eps[ep_num] = ex

    if top_dirs:
        rescue_eps: dict[int, dict[str, Any]] = {}
        queue: list[tuple[str, int]] = [(d["fid"], 1) for d in top_dirs]
        visited = 0
        while queue and visited < 25:
            curr_fid, depth = queue.pop(0)
            visited += 1
            try:
                sub_items = await QUARK.ls(curr_fid)
            except Exception:
                continue
            for it in sub_items:
                fname = it.get("file_name") or ""
                if it.get("dir"):
                    if depth < 3 and not _EXTRA_VIDEO_RE.search(fname) and not _is_other_season_dir(fname, season):
                        if _is_target_season_dir(fname, season):
                            queue.insert(0, (it["fid"], depth + 1))
                        else:
                            queue.append((it["fid"], depth + 1))
                else:
                    sz = int(it.get("size") or 0)
                    if sz < 30 * 1024 * 1024:
                        continue
                    ep_num = match_video_to_episode(fname, aired_episodes, season)
                    if ep_num is None:
                        continue
                    qsc = _file_quality_score(it)
                    prev_top = existing_eps.get(ep_num)
                    prev_res = rescue_eps.get(ep_num)
                    best_prev_sc = max(
                        _file_quality_score(prev_top) if prev_top else -1e9,
                        _file_quality_score(prev_res) if prev_res else -1e9,
                    )
                    if qsc > best_prev_sc:
                        rescue_eps[ep_num] = it

        if rescue_eps:
            for ep_num, r_item in rescue_eps.items():
                if ep_num in existing_eps:
                    top_clutter_fids.append(existing_eps[ep_num]["fid"])
                existing_eps[ep_num] = r_item

        if top_clutter_fids:
            await QUARK.delete(top_clutter_fids)
            top_clutter_fids = []

        if rescue_eps:
            rescue_fids = [it["fid"] for it in rescue_eps.values()]
            await QUARK.move(rescue_fids, target_fid)

        await QUARK.delete([d["fid"] for d in top_dirs])

    elif top_clutter_fids:
        await QUARK.delete(top_clutter_fids)

    return existing_eps


async def flatten_and_clean_movie_dir(target_fid: str) -> Optional[dict[str, Any]]:
    """拍平并清理电影目录：仅保留单份最高画质正片视频文件，删除所有嵌套文件夹、重复副本及非视频杂项。"""
    existing_items = await QUARK.ls(target_fid)
    if not existing_items:
        return None

    top_dirs: list[dict[str, Any]] = []
    top_files: list[dict[str, Any]] = []
    valid_videos: list[dict[str, Any]] = []

    for ex in existing_items:
        fname = ex.get("file_name") or ""
        if ex.get("dir"):
            top_dirs.append(ex)
        else:
            top_files.append(ex)
            sz = int(ex.get("size") or 0)
            if (
                Path(fname).suffix.lower() in VIDEO_EXT
                and sz >= 30 * 1024 * 1024
                and not _EXTRA_VIDEO_RE.search(fname)
            ):
                cand = dict(ex)
                cand["_in_subdir"] = False
                cand["_qscore"] = _file_quality_score(cand)
                valid_videos.append(cand)

    if top_dirs:
        queue: list[tuple[str, int]] = [(d["fid"], 1) for d in top_dirs]
        visited = 0
        while queue and visited < 12:
            curr_fid, depth = queue.pop(0)
            visited += 1
            try:
                sub_items = await QUARK.ls(curr_fid)
            except Exception:
                continue
            for it in sub_items:
                fname = it.get("file_name") or ""
                if it.get("dir"):
                    if depth < 2 and not _EXTRA_VIDEO_RE.search(fname):
                        queue.append((it["fid"], depth + 1))
                else:
                    sz = int(it.get("size") or 0)
                    if (
                        Path(fname).suffix.lower() in VIDEO_EXT
                        and sz >= 30 * 1024 * 1024
                        and not _EXTRA_VIDEO_RE.search(fname)
                    ):
                        cand = dict(it)
                        cand["_in_subdir"] = True
                        cand["_qscore"] = _file_quality_score(cand)
                        valid_videos.append(cand)

    if not valid_videos:
        await QUARK.delete([x["fid"] for x in existing_items])
        return None

    valid_videos.sort(key=lambda x: x["_qscore"], reverse=True)
    best = valid_videos[0]

    clutter_files = [f["fid"] for f in top_files if f["fid"] != best["fid"]]
    if clutter_files:
        await QUARK.delete(clutter_files)

    if best.get("_in_subdir"):
        await QUARK.move([best["fid"]], target_fid)

    if top_dirs:
        await QUARK.delete([d["fid"] for d in top_dirs])

    return best


async def collect_share_clean_videos(
    pwd_id: str,
    stoken: str,
    season: int = -1,
) -> list[dict[str, Any]]:
    """当无分集元数据（如电影）时，递归筛选主视频文件，过滤广告、文本、花絮及预告。"""
    videos: list[dict[str, Any]] = []
    queue: list[tuple[str, int]] = [("0", 0)]
    visited = 0
    while queue and visited < 10:
        curr_pdir, depth = queue.pop(0)
        visited += 1
        try:
            items = await QUARK.share_detail(pwd_id, stoken, curr_pdir)
        except Exception:
            continue
        for it in items:
            fname = it.get("file_name") or ""
            if it.get("dir"):
                if depth < 3 and not _EXTRA_VIDEO_RE.search(fname):
                    queue.append((it["fid"], depth + 1))
            else:
                if Path(fname).suffix.lower() not in VIDEO_EXT:
                    continue
                if season != 0 and _EXTRA_VIDEO_RE.search(fname):
                    continue
                sz = int(it.get("size") or 0)
                if 0 < sz < 30 * 1024 * 1024:
                    continue
                cand = dict(it)
                cand["_pdir_fid"] = curr_pdir
                cand["_qscore"] = _file_quality_score(cand)
                videos.append(cand)
    videos.sort(key=lambda x: x["_qscore"], reverse=True)
    return videos


def _clean_headline(raw: str) -> str:
    if not raw:
        return ""
    line = raw.splitlines()[0].strip()
    line = re.sub(r"^[#\s\ud800-\udfff\u2600-\u27bf\U0001f300-\U0001faff]+", "", line).strip()
    return line[:90] or raw[:90]


def score_quark_candidate(it: dict[str, Any], title: str, year: str,
                          media_type: str, season: int) -> float:
    txt = f"{it.get('title') or ''} {it.get('note') or ''}"
    score = 0.0
    if title and title.lower() in txt.lower():
        score += 40.0
    if year and year in txt:
        score += 12.0

    if media_type == "tv" and season > 0:
        cn = _CN_NUM.get(season, str(season))
        pats = [
            rf"第\s*{cn}\s*季",
            rf"第\s*0?{season}\s*季",
            rf"(?i)\bS0?{season}\b",
            rf"(?i)Season\s*0?{season}\b",
            rf"{re.escape(title)}\s*0?{season}(?!\d)",
        ]
        if any(re.search(p, txt) for p in pats):
            score += 65.0
        elif re.search(rf"1\s*[-~至到]\s*0?[{season}{cn}]\s*季|全\s*季|合\s*集", txt):
            score += 28.0
        else:
            other_hit = False
            for os_num in range(1, 10):
                if os_num == season:
                    continue
                ocn = _CN_NUM.get(os_num, str(os_num))
                if re.search(
                    rf"第\s*(?:{ocn}|0?{os_num})\s*季|\bS0?{os_num}\b|{re.escape(title)}\s*0?{os_num}(?!\d)",
                    txt,
                    re.I,
                ):
                    other_hit = True
                    break
            if other_hit:
                score -= 60.0
            elif season == 1 and title and title.lower() in txt.lower():
                score += 35.0
    elif media_type == "tv" and season == 0:
        if re.search(r"特别篇|番外|SP|Special", txt, re.I):
            score += 55.0

    # Resolution & quality scoring
    if re.search(r"4K|2160[pP]|UHD", txt, re.I):
        score += 26.0
    elif re.search(r"1080[pP]|FHD", txt, re.I):
        score += 16.0
    if re.search(r"60\s*fps|60\s*帧|高码|臻彩|HQ|Remux", txt, re.I):
        score += 12.0
    if re.search(r"HDR|杜比|Dolby|DV", txt, re.I):
        score += 8.0
    if re.search(r"全\d+集|完结|更\d+|更新|内附", txt):
        score += 8.0

    # Recency bonus
    dt_ts = _parse_iso_ts(it.get("datetime"))
    if dt_ts > 0:
        age_days = max(0.0, (time.time() - dt_ts) / 86400.0)
        if age_days <= 14:
            score += 16.0
        elif age_days <= 90:
            score += 10.0
        elif age_days <= 365:
            score += 5.0

    # Penalty for trailers/clips/cam
    if re.search(r"预告|花絮|解说|切片|枪版|CAM|TC版", txt, re.I):
        score -= 80.0

    return round(score, 1)


async def smart_pansou_transfer(title: str, year: str = "", media_type: str = "tv",
                                season: int = -1, subscribe_id: Optional[int] = None,
                                tmdb_id: int = 0) -> dict[str, Any]:
    """去 pansou 搜索指定影片/季，结合 TMDB 已播出集数过滤无关文件，仅将已播出正片集平铺转存到夸克云盘。"""
    global _dash_cache
    queries: list[str] = []
    if media_type == "tv" and season > 0:
        cn = _CN_NUM.get(season, str(season))
        queries.append(f"{title} 第{cn}季")
        if cn != str(season):
            queries.append(f"{title} 第{season}季")
        queries.append(title)
    elif media_type == "tv" and season == 0:
        queries.append(f"{title} 特别篇")
        queries.append(title)
    else:
        if year:
            queries.append(f"{title} {year}")
        queries.append(title)

    # 获取 TMDB 当季分集列表并筛选已播出集
    aired_episodes: list[dict[str, Any]] = []
    total_season_eps = 0
    if media_type == "tv" and season >= 0:
        resolved_tmdb_id = tmdb_id
        if not resolved_tmdb_id:
            try:
                hits = await TMDB.search_multi(title, 1)
                tv_hit = next((h for h in hits if h.get("media") == "tv"), None)
                if tv_hit:
                    resolved_tmdb_id = int(tv_hit["id"])
            except Exception:
                pass
        if resolved_tmdb_id > 0:
            try:
                s_detail = await TMDB.season_detail(resolved_tmdb_id, season)
                annotated = annotate_season_episodes(s_detail.get("episodes") or [])
                total_season_eps = len(annotated)
                aired_episodes = [e for e in annotated if e.get("aired")]
            except Exception:
                aired_episodes = []

    # Deduplicate queries preserving order
    uniq_q: list[str] = []
    for q in queries:
        if q and q not in uniq_q:
            uniq_q.append(q)

    results = await asyncio.gather(
        *(PANSOU.search(q, ["quark"]) for q in uniq_q[:3]),
        return_exceptions=True
    )

    seen_pwd_id: set[str] = set()
    candidates: list[dict[str, Any]] = []
    for res in results:
        if not isinstance(res, dict):
            continue
        merged = res.get("merged_by_type") or {}
        for arr in merged.values():
            for it in arr or []:
                url = it.get("url") or ""
                if "pan.quark.cn/s/" not in url:
                    continue
                try:
                    pid, _ = parse_share(url)
                except Exception:
                    continue
                if pid in seen_pwd_id:
                    continue
                seen_pwd_id.add(pid)
                cand = dict(it)
                cand["score"] = score_quark_candidate(cand, title, year, media_type, season)
                cand["headline"] = _clean_headline(cand.get("title") or cand.get("note") or title)
                candidates.append(cand)

    candidates.sort(key=lambda x: x["score"], reverse=True)

    safe_title = safe(f"{title} ({year})" if year else title)
    if media_type == "tv":
        if season > 0:
            save_dir = f"/影视/电视剧/{safe_title}/Season {season:02d}"
        elif season == 0:
            save_dir = f"/影视/电视剧/{safe_title}/Specials"
        else:
            save_dir = f"/影视/电视剧/{safe_title}"
    else:
        save_dir = f"/影视/电影/{safe_title}"

    last_err = "未在 PanSou 找到匹配的已播出正片资源"

    # 1) 剧集且有 TMDB 已播集列表：先拍平清理现有目录，再按缺集从最优分享平铺补齐
    if media_type == "tv" and aired_episodes:
        target_fid = await QUARK.resolve_fid(save_dir, create=True)
        existing_eps = await flatten_and_clean_tv_dir(target_fid, aired_episodes, season)

        if len(existing_eps) >= len(aired_episodes):
            matched_eps = sorted(existing_eps.keys())
            matched_names = [
                existing_eps[ep].get("file_name", f"E{ep:02d}") for ep in matched_eps
            ]
            top_cand = candidates[0] if candidates else {"headline": title, "url": "", "score": 100.0}
            _dash_cache = None
            return {
                "transferred": True,
                "best": {
                    "title": top_cand.get("headline") or title,
                    "url": top_cand.get("url") or "",
                    "score": top_cand.get("score") or 100.0,
                    "save_dir": save_dir,
                    "file_count": len(matched_eps),
                    "aired_count": len(aired_episodes),
                    "total_episodes": total_season_eps,
                    "matched_episodes": matched_eps,
                    "matched_files": matched_names,
                },
                "candidates_count": len(candidates),
            }

        best_bundle: Optional[dict[str, Any]] = None
        valid_checked = 0
        for cand in candidates[:30]:
            url = cand.get("url") or ""
            pwd = cand.get("password") or ""
            headline = cand.get("headline") or title
            try:
                pwd_id, link_pwd = parse_share(url)
                stoken = await QUARK.share_token(pwd_id, pwd or link_pwd)
                chosen_by_ep = await collect_share_episode_files(
                    pwd_id, stoken, aired_episodes, season
                )
                if not chosen_by_ep:
                    last_err = "分享链接中未匹配到已播出的正片剧集"
                    continue
                valid_checked += 1
                new_ep_cnt = len(set(chosen_by_ep.keys()) - set(existing_eps.keys()))
                total_cov = len(set(existing_eps.keys()) | set(chosen_by_ep.keys()))
                bundle = {
                    "cand": cand,
                    "url": url,
                    "pwd": pwd or link_pwd,
                    "headline": headline,
                    "pwd_id": pwd_id,
                    "stoken": stoken,
                    "chosen_by_ep": chosen_by_ep,
                    "new_ep_cnt": new_ep_cnt,
                    "total_cov": total_cov,
                }
                if (
                    not best_bundle
                    or (total_cov, len(chosen_by_ep)) > (best_bundle["total_cov"], len(best_bundle["chosen_by_ep"]))
                ):
                    best_bundle = bundle
                if total_cov >= len(aired_episodes) or valid_checked >= 6:
                    break
            except HTTPException as e:
                last_err = str(e.detail)
                continue
            except Exception as e:
                last_err = str(e)
                continue

        if best_bundle:
            cand = best_bundle["cand"]
            url = best_bundle["url"]
            pwd = best_bundle["pwd"]
            headline = best_bundle["headline"]
            pwd_id = best_bundle["pwd_id"]
            stoken = best_bundle["stoken"]
            chosen_by_ep = best_bundle["chosen_by_ep"]

            to_save = [
                item for ep_num, item in sorted(chosen_by_ep.items())
                if ep_num not in existing_eps
            ]
            ok = True
            if to_save:
                by_pdir: dict[str, list[dict[str, Any]]] = {}
                for item in to_save:
                    by_pdir.setdefault(item["_pdir_fid"], []).append(item)
                for pdir_fid, group in by_pdir.items():
                    fids = [g["fid"] for g in group]
                    tokens = [g.get("share_fid_token") or g.get("fid_token") for g in group]
                    task_id = await QUARK.share_save(
                        pwd_id, stoken, fids, tokens, target_fid, pdir_fid=pdir_fid
                    )
                    ok = await QUARK.wait_task(task_id, timeout=30) and ok

            matched_eps = sorted(set(existing_eps.keys()) | set(chosen_by_ep.keys()))
            matched_names = [
                (existing_eps.get(ep) or chosen_by_ep.get(ep) or {}).get("file_name", f"E{ep:02d}")
                for ep in matched_eps
            ]
            tid = core.add_task(url, pwd, headline, "subscribe", subscribe_id)
            if tid is not None:
                core.update_task(
                    tid,
                    "success" if ok else "pending",
                    f"已精确匹配并保留 {len(matched_eps)}/{len(aired_episodes)} 集已播正片",
                )
            _dash_cache = None
            return {
                "transferred": True,
                "best": {
                    "title": headline,
                    "url": url,
                    "score": cand["score"],
                    "save_dir": save_dir,
                    "file_count": len(matched_eps),
                    "aired_count": len(aired_episodes),
                    "total_episodes": total_season_eps,
                    "matched_episodes": matched_eps,
                    "matched_files": matched_names,
                },
                "candidates_count": len(candidates),
            }

        if existing_eps:
            matched_eps = sorted(existing_eps.keys())
            matched_names = [
                existing_eps[ep].get("file_name", f"E{ep:02d}") for ep in matched_eps
            ]
            _dash_cache = None
            return {
                "transferred": True,
                "best": {
                    "title": title,
                    "url": "",
                    "score": 100.0,
                    "save_dir": save_dir,
                    "file_count": len(matched_eps),
                    "aired_count": len(aired_episodes),
                    "total_episodes": total_season_eps,
                    "matched_episodes": matched_eps,
                    "matched_files": matched_names,
                },
                "candidates_count": len(candidates),
            }

        return {
            "transferred": False,
            "error": last_err,
            "candidates_count": len(candidates),
            "save_dir": save_dir,
        }

    # 2) 电影或无分集元数据：先拍平清理现有目录，若已有正片视频则直接保留 1 份，否则从分享中仅提取正片视频平铺转存
    try:
        existing_fid = await QUARK.resolve_fid(save_dir, create=False)
    except HTTPException:
        existing_fid = ""

    if existing_fid and media_type == "movie":
        best_existing = await flatten_and_clean_movie_dir(existing_fid)
        if best_existing:
            top_cand = candidates[0] if candidates else {"headline": title, "url": "", "score": 100.0}
            _dash_cache = None
            return {
                "transferred": True,
                "best": {
                    "title": top_cand.get("headline") or best_existing.get("file_name") or title,
                    "url": top_cand.get("url") or "",
                    "score": top_cand.get("score") or 100.0,
                    "save_dir": save_dir,
                    "file_count": 1,
                },
                "candidates_count": len(candidates),
            }

    for cand in candidates[:20]:
        url = cand.get("url") or ""
        pwd = cand.get("password") or ""
        headline = cand.get("headline") or title
        try:
            pwd_id, link_pwd = parse_share(url)
            stoken = await QUARK.share_token(pwd_id, pwd or link_pwd)

            clean_videos = await collect_share_clean_videos(pwd_id, stoken, season)
            if not clean_videos:
                last_err = "分享链接中未找到有效正片视频文件"
                continue
            if media_type == "movie":
                clean_videos = clean_videos[:1]

            target_fid = await QUARK.resolve_fid(save_dir, create=True)
            by_pdir_m: dict[str, list[dict[str, Any]]] = {}
            for item in clean_videos:
                by_pdir_m.setdefault(item["_pdir_fid"], []).append(item)
            ok = True
            for pdir_fid, group in by_pdir_m.items():
                fids = [g["fid"] for g in group]
                tokens = [g.get("share_fid_token") or g.get("fid_token") for g in group]
                task_id = await QUARK.share_save(
                    pwd_id, stoken, fids, tokens, target_fid, pdir_fid=pdir_fid
                )
                ok = await QUARK.wait_task(task_id, timeout=30) and ok
            saved_cnt = len(clean_videos)

            tid = core.add_task(url, pwd or link_pwd, headline, "subscribe", subscribe_id)
            if tid is not None:
                core.update_task(tid, "success" if ok else "pending",
                                 "" if ok else "云端后台继续转存中")
            _dash_cache = None
            return {
                "transferred": True,
                "best": {
                    "title": headline,
                    "url": url,
                    "score": cand["score"],
                    "save_dir": save_dir,
                    "file_count": saved_cnt,
                },
                "candidates_count": len(candidates),
            }
        except HTTPException as e:
            last_err = str(e.detail)
            continue
        except Exception as e:
            last_err = str(e)
            continue

    return {
        "transferred": False,
        "error": last_err,
        "candidates_count": len(candidates),
        "save_dir": save_dir,
    }


def _matches_media(sub: dict[str, Any], kind: str, tmdb_id: int, title: str, year: str = "") -> bool:
    if _media_kind(sub.get("media_type") or "tv") != kind:
        return False
    saved_id = int(sub.get("tmdb_id") or 0)
    if tmdb_id and saved_id:
        return tmdb_id == saved_id
    sub_title, _ = _subscription_identity(sub["keyword"], kind, sub.get("season"))
    return sub_title.casefold() == title.casefold() and (
        not year or not sub.get("year") or sub["year"] == year
    )


def _annotate_sub_state(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    subscriptions = [sub for sub in core.list_subscribe() if sub["enabled"]]
    for item in items:
        kind = _media_kind(item.get("media") or "tv")
        match = next((
            sub for sub in subscriptions
            if _matches_media(sub, kind, int(item.get("id") or 0), str(item.get("title") or ""),
                              str(item.get("year") or ""))
        ), None)
        item["subscribed"] = bool(match)
        if match:
            item["season"] = _subscription_identity(match["keyword"], kind, match.get("season"))[1]
            item["transfer_status"] = match["transfer_status"]
            item["transfer_error"] = match["transfer_error"]
    return items


_rec_cache: Optional[tuple[float, list[dict[str, Any]]]] = None


@app.get("/api/v1/recommend")
async def recommend(media: str = "all", user: str = Depends(current_user)) -> dict[str, Any]:
    global _rec_cache
    if not _rec_cache or time.time() - _rec_cache[0] > 300:
        raw_sections = await TMDB.recommend_sections()
        _rec_cache = (time.time(), raw_sections)
    else:
        raw_sections = _rec_cache[1]

    sections = []
    for sec in raw_sections:
        copied_items = _annotate_sub_state([dict(x) for x in sec.get("items") or []])
        sections.append({
            "key": sec["key"],
            "title": sec["title"],
            "cat": sec["cat"],
            "items": copied_items,
        })

    if media == "movie":
        filtered_secs = [s for s in sections if s["cat"] == "movie" or s["key"] == "top_movie"]
    elif media == "tv":
        filtered_secs = [s for s in sections if s["cat"] == "tv" or s["key"] == "top_tv"]
    elif media == "anime":
        filtered_secs = [s for s in sections if s["cat"] == "anime"]
    elif media == "rank":
        filtered_secs = [s for s in sections if s["cat"] in ("rank", "all")]
    else:
        filtered_secs = sections

    first_items = filtered_secs[0]["items"] if filtered_secs else []
    return {
        "media": media,
        "count": len(first_items),
        "items": first_items,
        "sections": filtered_secs,
    }


@app.get("/api/v1/recommend/section")
async def recommend_section(key: str = Query("trending"), page: int = Query(1, ge=1),
                            user: str = Depends(current_user)) -> dict[str, Any]:
    raw_items = await TMDB.recommend_section_page(key, page)
    items = _annotate_sub_state(raw_items)
    return {"key": key, "page": page, "count": len(items), "items": items}


@app.get("/api/v1/discover")
async def discover(media: str = "movie", genre: str = "", year: str = "",
                   sort: str = "popularity.desc", page: int = 1,
                   user: str = Depends(current_user)) -> dict[str, Any]:
    items = _annotate_sub_state(await TMDB.discover(media, genre, year, sort, page))
    return {"media": media, "count": len(items), "items": items}


@app.get("/api/v1/tmdb/search")
async def tmdb_search(q: str = Query(""), page: int = 1,
                      user: str = Depends(current_user)) -> dict[str, Any]:
    if not q.strip():
        return {"query": q, "count": 0, "items": []}
    items = _annotate_sub_state(await TMDB.search_multi(q.strip(), page))
    return {"query": q.strip(), "count": len(items), "items": items}


@app.get("/api/v1/tmdb/detail")
async def tmdb_detail(media: str = Query("tv"), id: int = Query(...),
                      user: str = Depends(current_user)) -> dict[str, Any]:
    d = await TMDB.detail(media, id)
    kind = _media_kind(d["media"])
    m_subs = [
        s for s in core.list_subscribe()
        if _matches_media(s, kind, int(d["id"]), d["title"], d.get("year") or "")
    ]
    if kind == "tv" and d.get("seasons"):
        sub_by_season: dict[int, dict[str, Any]] = {}
        for s in m_subs:
            snum = _subscription_identity(s["keyword"], kind, s.get("season"))[1]
            sub_by_season.setdefault(snum, s)
        subscribed_seasons = 0
        for s_item in d.get("seasons") or []:
            snum = int(s_item["season_number"])
            matched = sub_by_season.get(snum)
            ann = _annotate_subscription(matched) if matched else None
            s_item["subscribed"] = bool(matched and matched.get("enabled"))
            s_item["sub_id"] = matched["id"] if matched else None
            s_item["storage_id"] = ann["storage_id"] if ann else ""
            s_item["storage_name"] = ann["storage_name"] if ann else ""
            s_item["storage_driver"] = ann["storage_driver"] if ann else ""
            s_item["transfer_status"] = matched.get("transfer_status", "") if matched else ""
            s_item["transfer_error"] = matched.get("transfer_error", "") if matched else ""
            s_item["recovering"] = bool(matched and matched["recovering"])
            s_item["best_title"] = matched.get("best_title", "") if matched else ""
            s_item["best_url"] = matched.get("best_url", "") if matched else ""
            counts = (matched.get("episode_counts") or {}) if matched else {}
            s_item["downloaded_count"] = int(counts.get("saved") or matched.get("new_count") or 0) if matched else 0
            expected = counts.get("expected")
            s_air = str(s_item.get("air_date") or "").strip()
            if expected and s_air and 0 < int(expected) < int(s_item.get("episode_count") or 0):
                try:
                    if (datetime.now().date() - date.fromisoformat(s_air)).days > 180:
                        s_item["episode_count"] = int(expected)
                except ValueError:
                    pass
            if s_item["subscribed"]:
                subscribed_seasons += 1
        d["subscribed_seasons"] = subscribed_seasons
        d["subscribed"] = subscribed_seasons > 0
    else:
        matched = next((s for s in m_subs if kind == "movie"
                        or _subscription_identity(s["keyword"], kind, s.get("season"))[1] == 1), None)
        ann = _annotate_subscription(matched) if matched else None
        d["subscribed"] = bool(matched and matched.get("enabled"))
        d["sub_id"] = matched["id"] if matched else None
        d["storage_id"] = ann["storage_id"] if ann else ""
        d["storage_name"] = ann["storage_name"] if ann else ""
        d["storage_driver"] = ann["storage_driver"] if ann else ""
        d["transfer_status"] = matched.get("transfer_status", "") if matched else ""
        d["transfer_error"] = matched.get("transfer_error", "") if matched else ""
        d["recovering"] = bool(matched and matched["recovering"])
        d["best_title"] = matched.get("best_title", "") if matched else ""
        d["best_url"] = matched.get("best_url", "") if matched else ""
        d["subscribed_seasons"] = 1 if d["subscribed"] else 0
    return d


@app.get("/api/v1/tmdb/season")
async def tmdb_season(id: int = Query(...), season: int = Query(...),
                      user: str = Depends(current_user)) -> dict[str, Any]:
    d = await TMDB.season_detail(id, season)
    eps = annotate_season_episodes(d.get("episodes") or [])

    subs = core.list_subscribe()
    matched_sub = next(
        (s for s in subs if s["media_type"] == "tv" and s["tmdb_id"] == id
         and _subscription_identity(s["keyword"], "tv", s.get("season"))[1] == season),
        None
    )
    tracked = {
        item["episode_number"]: item for item in core.episodes.list(matched_sub["id"]) if item["season"] == season
    } if matched_sub else {}
    cloud_ep_map = {number: item for number, item in tracked.items() if item["state"] == "saved"}
    if not tracked and matched_sub and matched_sub.get("save_dir"):
        try:
            mount = _resolve_subscription_mount(matched_sub)
            if mount is not None:
                drv = STORAGES.get_driver(mount)
                for it in await drv.ls(str(matched_sub["save_dir"])):
                    if it.is_dir:
                        continue
                    ep_num = match_video_to_episode(it.name, eps, season)
                    if ep_num is not None and ep_num not in cloud_ep_map:
                        cloud_ep_map[ep_num] = {"file_name": it.name, "size": it.size}
            else:
                fid = await QUARK.resolve_fid(str(matched_sub["save_dir"]), create=False)
                cloud_items = await QUARK.ls(fid)
                for it in cloud_items:
                    if it.get("dir"):
                        continue
                    ep_num = match_video_to_episode(it.get("file_name") or "", eps, season)
                    if ep_num is not None and ep_num not in cloud_ep_map:
                        cloud_ep_map[ep_num] = it
        except Exception:
            pass

    clean_eps: list[dict[str, Any]] = []
    for ep in eps:
        item = {k: v for k, v in ep.items() if not k.startswith("_")}
        ep_num = int(item.get("episode_number") or 0)
        c_file = cloud_ep_map.get(ep_num)
        item["downloaded"] = c_file is not None
        item["cloud_file"] = c_file.get("file_name", "") if c_file else ""
        item["cloud_size"] = int(c_file.get("size") or 0) if c_file else 0
        clean_eps.append(item)

    return {
        "season_number": season,
        "episode_count": len(clean_eps),
        "aired_count": sum(1 for e in clean_eps if e.get("aired")),
        "downloaded_count": sum(1 for e in clean_eps if e.get("downloaded")),
        "episodes": clean_eps,
    }


class MediaSubscribeIn(BaseModel):
    tmdb_id: int = 0
    media_type: str = "tv"
    title: str
    year: str = ""
    season: int = Field(default=-1, ge=-1)
    poster: str = ""
    backdrop: str = ""
    vote: float = 0.0
    overview: str = ""
    unsubscribe: bool = False
    include_words: str | None = None
    exclude_words: str | None = None
    interval_min: int | None = Field(default=None, ge=1)
    save_dir: str | None = None
    storage_id: str | None = None


@app.post("/api/v1/media/subscribe")
async def media_subscribe(b: MediaSubscribeIn, user: str = Depends(current_user)) -> dict[str, Any]:
    keyword = _require_subscription_title(b.title)
    kind = _media_kind(b.media_type)
    title, season = _subscription_identity(keyword, kind, b.season)
    existing = next(
        (sub for sub in core.list_subscribe()
         if _matches_media(sub, kind, b.tmdb_id, title, b.year)
         and _subscription_identity(sub["keyword"], kind, sub.get("season"))[1] == season),
        None
    )
    if b.unsubscribe:
        if existing:
            core.delete_subscribe(existing["id"])
        return {"ok": True, "subscribed": False}

    if b.tmdb_id and kind == "tv":
        keyword = f"{title} 第{_CN_NUM.get(season, str(season))}季" if season else f"{title} 特别篇"
    mount = _validate_target_storage(b.storage_id if b.storage_id is not None else (existing.get("storage_id") if existing else None))
    explicit_dir = _require_subscription_dir(b.save_dir or "")
    fields = b.model_dump(exclude_none=True, include={"include_words", "exclude_words", "interval_min"})
    if mount is not None:
        fields["storage_id"] = mount["id"]
        fields["cloud_types"] = mount["driver"]
    if existing:
        sid = existing["id"]
        fields.update(enabled=1, auto_save=1, keyword=keyword, season=season)
        if b.tmdb_id and not existing["tmdb_id"]:
            fields.update(b.model_dump(include={"tmdb_id", "year", "poster", "backdrop", "vote", "overview"}))
        storage_changed = mount is not None and mount["id"] != (existing.get("storage_id") or "")
        if b.save_dir is not None or storage_changed:
            save_dir = explicit_dir or _subscription_dir(title, b.year or existing["year"], kind, season, mount)
            if save_dir != existing["save_dir"] or storage_changed:
                if not core.retarget_subscribe(sid, {**fields, "save_dir": save_dir}):
                    raise HTTPException(409, "订阅正在运行，请稍后修改转存目录")
            else:
                core.update_subscribe(sid, **fields)
        else:
            core.update_subscribe(sid, **fields)
    else:
        sid = core.add_subscribe(
            keyword,
            save_dir=explicit_dir or _subscription_dir(title, b.year, kind, season, mount),
            tmdb_id=b.tmdb_id,
            media_type=kind,
            season=season,
            year=b.year,
            poster=b.poster,
            backdrop=b.backdrop,
            vote=b.vote,
            overview=b.overview,
            **fields,
        )
    status = _queue_subscription(sid)
    return {
        "ok": True, "subscribed": True, "sub_id": sid,
        "storage_id": mount["id"] if mount else "",
        "storage_name": mount["name"] if mount else "",
        "queued": status == "queued", "transfer_status": status,
    }


@app.get("/api/v1/tmdb/genres")
async def genres(media: str = "movie", user: str = Depends(current_user)) -> dict[str, Any]:
    d = await TMDB.get(f"/genre/{media}/list")
    return {"items": d.get("genres") or []}


@app.exception_handler(HTTPException)
async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse({"success": False, "message": exc.detail, "data": None},
                        status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    if request.scope.get("endpoint") in (put_ai_settings, test_ai_settings, list_ai_models):
        return JSONResponse({"success": False, "message": "AI 配置格式无效", "data": None}, status_code=422)
    return await request_validation_exception_handler(request, exc)


DIST = Path(__file__).resolve().parent.parent / "web" / "dist"
if DIST.exists():
    DIST_ROOT = DIST.resolve()
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{full_path:path}")
    async def spa(full_path: str):
        if full_path:
            try:
                target = (DIST / full_path).resolve()
                if target.is_relative_to(DIST_ROOT) and target.is_file():
                    return FileResponse(target, headers={"Cache-Control": "no-cache, must-revalidate"})
            except (OSError, ValueError):
                pass
        # index.html 不缓存，避免升级后浏览器用旧 SPA 打新接口
        return FileResponse(DIST / "index.html",
                            headers={"Cache-Control": "no-cache, must-revalidate"})
