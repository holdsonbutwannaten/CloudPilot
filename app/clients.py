#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""三个外部适配器：OpenList（存储）、Quark（容量与转存）、PanSou（搜索）。"""
from __future__ import annotations

import asyncio
import json
import re
import time
import weakref
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException

from . import core

_ORIG_ASYNC_CLIENT = httpx.AsyncClient
_SHARE_CACHE_TTL = 180.0
_PANSOU_CACHE_TTL = 90.0
_TASK_POLL_DELAYS = (0.2, 0.3, 0.5, 0.8, 1.0)


class _LoopClientPool:
    def __init__(self, *, timeout: float, max_connections: int = 32, max_keepalive: int = 20) -> None:
        self._timeout = timeout
        self._limits = httpx.Limits(
            max_connections=max_connections,
            max_keepalive_connections=max_keepalive,
            keepalive_expiry=30.0,
        )
        self._clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = (
            weakref.WeakKeyDictionary()
        )

    def get(self) -> httpx.AsyncClient | None:
        if httpx.AsyncClient is not _ORIG_ASYNC_CLIENT:
            return None
        loop = asyncio.get_running_loop()
        client = self._clients.get(loop)
        if client is None or client.is_closed:
            client = _ORIG_ASYNC_CLIENT(timeout=self._timeout, limits=self._limits)
            self._clients[loop] = client
        return client

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/121.0 Safari/537.36")
QUARK_BASE = "https://drive-pc.quark.cn"
VIDEO_EXT = {".mkv", ".mp4", ".avi", ".mov", ".ts", ".m2ts", ".wmv", ".rmvb", ".rm", ".webm"}


# ---------------------------------------------------------------- OpenList

@dataclass(frozen=True)
class QuarkMount:
    server: str
    id: str
    path: PurePosixPath
    root_fid: str
    credential: str = field(repr=False)


def strip_openlist_mount(path: str) -> str:
    """去掉网盘挂载前缀（如 /夸克网盘、/QuarkTV 或历史 /Quake），得到网盘内相对路径。"""
    p = path or ""
    list_storages = getattr(core, "list_storages", None)
    if callable(list_storages):
        try:
            mounts = list_storages()
        except Exception:
            mounts = []
        for row in sorted(mounts, key=lambda r: len(str(r.get("mount_path") or "")), reverse=True):
            mp = str(row.get("mount_path") or "").rstrip("/")
            if mp and mp != "/":
                stripped = re.sub(rf"^{re.escape(mp)}(?=/|$)", "", p, flags=re.I)
                if stripped != p:
                    return stripped or "/"
    get_setting = getattr(core, "get_setting", None)
    lib_root = "/" + str(get_setting("library_root") if callable(get_setting) else "").strip("/")
    parts = [seg for seg in lib_root.split("/") if seg]
    prefixes = []
    if len(parts) >= 2:
        prefixes.append(parts[0])
    if "quake" not in {seg.lower() for seg in prefixes}:
        prefixes.append("Quake")
    for prefix in prefixes:
        stripped = re.sub(rf"^/{re.escape(prefix)}(?=/|$)", "", p, flags=re.I)
        if stripped != p:
            return stripped
    return p


class OpenList:
    """OpenList 统一文件管理接口。"""

    def __init__(self, base_url: str | None = None,
                 username: str | None = None,
                 password: str | None = None) -> None:
        self._base_url = base_url
        self._username = username
        self._password = password
        self._token: str | None = None
        self._lock = asyncio.Lock()

    def reset(self) -> None:
        self._token = None

    @property
    def base(self) -> str:
        raw = self._base_url if self._base_url is not None else core.get_setting("openlist_url")
        return str(raw or "").strip().rstrip("/")

    def _credentials(self) -> tuple[str, str]:
        user = self._username if self._username is not None else core.get_setting("openlist_user")
        pwd = self._password if self._password is not None else core.get_setting("openlist_pass")
        return str(user or "").strip(), str(pwd or "")

    async def _login(self) -> str:
        if not self.base:
            raise HTTPException(502, "尚未配置 OpenList 地址")
        username, password = self._credentials()
        try:
            async with httpx.AsyncClient(timeout=20) as c:
                r = await c.post(f"{self.base}/api/auth/login",
                                 json={"username": username, "password": password})
        except httpx.HTTPError as e:
            raise HTTPException(502, f"OpenList 连接失败：{e}")
        try:
            d = r.json()
        except Exception:
            raise HTTPException(502, f"OpenList 返回非 JSON（HTTP {r.status_code}）")
        if not isinstance(d, dict) or d.get("code") != 200:
            msg = d.get("message") if isinstance(d, dict) else None
            raise HTTPException(502, f"OpenList 登录失败：{msg or f'HTTP {r.status_code}'}")
        tok = (d.get("data") or {}).get("token") if isinstance(d.get("data"), dict) else None
        if not tok:
            raise HTTPException(502, "OpenList 登录失败：响应缺少 token")
        self._token = str(tok)
        return self._token

    async def token(self) -> str:
        if not self._token:
            async with self._lock:
                if not self._token:
                    await self._login()
        return self._token

    async def call(self, path: str, payload: dict[str, Any], retry: bool = True, *, method: str = "POST") -> Any:
        tok = await self.token()
        try:
            async with httpx.AsyncClient(timeout=120) as c:
                request_args = {"params": payload} if method == "GET" else {"json": payload}
                r = await c.request(method, f"{self.base}{path}", headers={"Authorization": tok}, **request_args)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"OpenList 请求失败：{e}")
        try:
            d = r.json()
        except Exception:
            raise HTTPException(502, f"OpenList 返回非 JSON（HTTP {r.status_code}）")
        if not isinstance(d, dict):
            raise HTTPException(502, f"OpenList 返回异常（HTTP {r.status_code}）")
        if d.get("code") == 401 and retry:
            self._token = None
            await self._login()
            return await self.call(path, payload, retry=False, method=method)
        if d.get("code") != 200:
            raise HTTPException(502, d.get("message") or "OpenList 调用失败")
        return d.get("data")

    def _norm(self, path: str) -> str:
        p = "/" + (path or "").strip("/")
        lib_root = "/" + str(core.get_setting("library_root") or "").strip("/")
        parts = [seg for seg in lib_root.split("/") if seg]
        if len(parts) >= 2:
            mount = "/" + parts[0]
            sub_root = "/" + "/".join(parts[1:])
            if p == sub_root or p.startswith(sub_root + "/"):
                return f"{mount}{p}"
        return p

    async def ls(self, path: str, *, per_page: int = 1000) -> list[dict[str, Any]]:
        d = await self.call("/api/fs/list",
                            {"path": self._norm(path), "page": 1, "per_page": per_page, "refresh": True})
        return (d or {}).get("content") or []

    async def quark_mount(self, scope: PurePosixPath) -> QuarkMount | None:
        data = await self.call("/api/admin/storage/list", {"page": 1, "per_page": 0}, method="GET")
        rows = (data or {}).get("content") or []
        if len(rows) < (data or {}).get("total", 0):
            return None
        mounts = {PurePosixPath(row["mount_path"]): row for row in rows
                  if not row.get("disabled") and row.get("mount_path")}
        path = next((ancestor for ancestor in (scope, *scope.parents) if ancestor in mounts), None)
        if path is None or any(other != scope and other.is_relative_to(scope) for other in mounts):
            return None
        row = mounts[path]
        if row.get("driver") != "Quark":
            return None
        config = json.loads(row.get("addition") or "{}")
        cookie = str(config.get("cookie") or "").strip()
        if not cookie:
            return None
        return QuarkMount(self.base, str(row["id"]), path, str(config.get("root_folder_id") or "0"), cookie)

    async def rename(self, path: str, name: str) -> None:
        await self.call("/api/fs/rename", {"path": self._norm(path), "name": name})

    async def mkdir(self, path: str) -> None:
        await self.call("/api/fs/mkdir", {"path": self._norm(path)})

    async def move(self, src_dir: str, dst_dir: str, names: list[str]) -> list[str]:
        data = await self.call("/api/fs/move",
                               {"src_dir": self._norm(src_dir), "dst_dir": self._norm(dst_dir), "names": names})
        tasks = data.get("tasks") if isinstance(data, dict) else None
        return [task["id"] for task in tasks or [] if isinstance(task, dict) and task.get("id")]

    async def move_task_finished(self, task_id: str) -> bool:
        query = urlencode({"tid": task_id})
        task = await self.call(f"/api/task/move/info?{query}", {})
        state = (task or {}).get("state")
        # OpenList versions expose either tache's numeric state or the readable state.
        return state in (2, 4, 7, "succeeded", "canceled", "failed")

    async def copy(self, src_dir: str, dst_dir: str, names: list[str]) -> None:
        await self.call("/api/fs/copy", {"src_dir": self._norm(src_dir), "dst_dir": self._norm(dst_dir), "names": names})

    async def remove(self, path: str, names: list[str]) -> None:
        await self.call("/api/fs/remove", {"dir": self._norm(path), "names": names})

    async def put(self, path: str, data: bytes) -> None:
        tok = await self.token()
        try:
            async with httpx.AsyncClient(timeout=300) as c:
                r = await c.put(f"{self.base}/api/fs/put", content=data,
                                headers={"Authorization": tok, "File-Path": self._norm(path),
                                         "Content-Type": "application/octet-stream"})
        except httpx.HTTPError as e:
            raise HTTPException(502, f"OpenList 上传失败：{e}")
        try:
            d = r.json()
        except Exception:
            raise HTTPException(502, f"OpenList 返回非 JSON（HTTP {r.status_code}）")
        if not isinstance(d, dict) or d.get("code") != 200:
            msg = d.get("message") if isinstance(d, dict) else None
            raise HTTPException(502, msg or "上传失败")

    async def scan(self, root: str, max_depth: int = 3) -> list[dict[str, Any]]:
        """广度扫描，用于媒体统计（默认 3 层：库/条目/Season/文件）。"""
        out: list[dict[str, Any]] = []
        queue: list[tuple[str, int]] = [(root, 0)]
        while queue:
            path, depth = queue.pop(0)
            try:
                items = await self.ls(path)
            except HTTPException:
                continue
            for it in items:
                p = f"{path.rstrip('/')}/{it['name']}"
                row = {"name": it["name"], "path": p, "is_dir": bool(it.get("is_dir")),
                       "size": it.get("size") or 0, "mtime": it.get("modified"), "depth": depth}
                out.append(row)
                if row["is_dir"] and depth + 1 < max_depth:
                    queue.append((p, depth + 1))
        return out


OL = OpenList()


# ---------------------------------------------------------------- Quark

class Quark:
    """夸克网页接口，支持账号目录和分享转存。"""

    def __init__(self, credential: str | None = None) -> None:
        self._credential = credential
        self._pool = _LoopClientPool(timeout=40, max_connections=32, max_keepalive=20)
        self._share_token_cache: OrderedDict[tuple[str, str], tuple[float, str]] = OrderedDict()
        self._share_detail_cache: OrderedDict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = OrderedDict()

    def cookie(self) -> str:
        c = self._credential if self._credential is not None else core.quark_cookie()
        if not c:
            raise HTTPException(503, "尚未配置夸克 Cookie")
        return c

    async def _req(self, method: str, path: str, **kw: Any) -> dict[str, Any]:
        headers = {"User-Agent": UA, "Cookie": self.cookie(),
                   "Referer": "https://pan.quark.cn/", "Origin": "https://pan.quark.cn"}
        client = self._pool.get()
        if client is not None:
            r = await client.request(method, f"{QUARK_BASE}{path}", headers=headers, **kw)
        else:
            async with httpx.AsyncClient(timeout=40, headers=headers) as c:
                r = await c.request(method, f"{QUARK_BASE}{path}", **kw)
        try:
            d = r.json()
        except Exception:
            raise HTTPException(502, f"夸克返回非 JSON（HTTP {r.status_code}）")
        if d.get("status") and d.get("status") != 200:
            raise HTTPException(502, f"夸克接口错误：{d.get('message') or d.get('error')}")
        if d.get("code") not in (0, None):
            raise HTTPException(502, f"夸克接口错误：{d.get('message')}")
        return d

    async def capacity(self) -> dict[str, Any]:
        d = await self._req("GET", "/1/clouddrive/member?pr=ucpro&fr=pc&uc_param_str=")
        data = d.get("data") or {}
        total, used = data.get("total_capacity") or 0, data.get("use_capacity") or 0
        return {"member_type": data.get("member_type"), "total": total, "used": used,
                "free": max(total - used, 0),
                "percent": round(used / total * 100, 1) if total else 0}

    @staticmethod
    def _pagination_int(value: Any) -> int:
        try:
            return max(0, int(value))
        except (TypeError, ValueError, OverflowError):
            return 0

    async def _list_pages(self, path: str, *, page_size: int, **query: str) -> list[dict[str, Any]]:
        params = {"pr": "ucpro", "fr": "pc", "uc_param_str": "",
                  "_size": str(page_size), "_fetch_total": "1", **query}
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        page = 1
        total = 0
        while True:
            response = await self._req("GET", path, params={**params, "_page": str(page)})
            batch = (response.get("data") or {}).get("list")
            if not isinstance(batch, list) or any(not isinstance(item, dict) for item in batch):
                raise HTTPException(502, "夸克未返回有效的目录列表")
            if not batch:
                reported = self._pagination_int((response.get("metadata") or {}).get("_total"))
                if not items and reported:
                    raise HTTPException(502, "夸克目录列表不完整")
                break
            previous_count = len(items)
            for item in batch:
                key = str(item.get("fid") or item)
                if key not in seen:
                    seen.add(key)
                    items.append(item)
            if len(items) == previous_count:
                break

            metadata = response.get("metadata") or {}
            total = self._pagination_int(metadata.get("_total")) or total
            reported_size = self._pagination_int(metadata.get("_size"))
            page_size = min(page_size, reported_size or page_size)
            # Apply the first page's cap to the request size before calculating later offsets.
            if page == 1:
                params["_size"] = str(page_size)

            if total:
                if len(items) >= total:
                    break
            elif len(batch) < page_size:
                break
            page += 1
        return items

    async def ls(self, pdir_fid: str = "0") -> list[dict[str, Any]]:
        return await self._list_pages("/1/clouddrive/file/sort", page_size=500, pdir_fid=pdir_fid)

    async def resolve_fid(self, path: str, create: bool = False) -> str:
        async def directory(parent: str, name: str) -> str | None:
            return next((str(item["fid"]) for item in await self.ls(parent)
                         if item.get("file_name") == name and item.get("fid")
                         and (item.get("dir") or item.get("file_type") in (0, "0"))), None)

        clean_path = strip_openlist_mount(path or "")
        fid = "0"
        for part in [p for p in clean_path.strip("/").split("/") if p]:
            found = await directory(fid, part)
            if not found:
                if not create:
                    raise HTTPException(404, f"夸克目录不存在：{part}")
                try:
                    found = await self.mkdir(fid, part)
                except HTTPException:
                    found = await directory(fid, part)
                    if not found:
                        raise
                if not found:
                    raise HTTPException(502, f"夸克未确认创建目录：{part}")
            fid = found
        return fid

    async def mkdir(self, pdir_fid: str, name: str) -> str:
        d = await self._req("POST", "/1/clouddrive/file?pr=ucpro&fr=pc&uc_param_str=",
                            json={"pdir_fid": pdir_fid, "file_name": name, "dir_path": "",
                                  "dir_init_lock": False})
        return (d.get("data") or {}).get("fid")

    async def rename(self, fid: str, name: str) -> None:
        await self._req("POST", "/1/clouddrive/file/rename?pr=ucpro&fr=pc&uc_param_str=",
                        json={"fid": fid, "file_name": name})

    # ---- 转存四步

    async def share_token(self, pwd_id: str, passcode: str = "") -> str:
        use_cache = httpx.AsyncClient is _ORIG_ASYNC_CLIENT
        key = (pwd_id, passcode)
        if use_cache:
            cached = self._share_token_cache.get(key)
            if cached is not None:
                if time.monotonic() < cached[0]:
                    self._share_token_cache.move_to_end(key)
                    return cached[1]
                self._share_token_cache.pop(key, None)
        d = await self._req("POST", "/1/clouddrive/share/sharepage/token?pr=ucpro&fr=pc",
                            json={"pwd_id": pwd_id, "passcode": passcode})
        stoken = (d.get("data") or {}).get("stoken")
        if not stoken:
            raise HTTPException(400, "分享链接无效或提取码错误")
        token_str = str(stoken)
        if use_cache:
            self._share_token_cache[key] = (time.monotonic() + _SHARE_CACHE_TTL, token_str)
            self._share_token_cache.move_to_end(key)
            while len(self._share_token_cache) > 512:
                self._share_token_cache.popitem(last=False)
        return token_str

    async def share_detail(self, pwd_id: str, stoken: str, pdir_fid: str = "0") -> list[dict[str, Any]]:
        use_cache = httpx.AsyncClient is _ORIG_ASYNC_CLIENT
        key = (pwd_id, pdir_fid)
        if use_cache:
            cached = self._share_detail_cache.get(key)
            if cached is not None:
                if time.monotonic() < cached[0]:
                    self._share_detail_cache.move_to_end(key)
                    return [dict(item) for item in cached[1]]
                self._share_detail_cache.pop(key, None)
        # 注意：stoken 含 +/= 等字符，必须交给 httpx 编码，手工拼串会被服务端判「非法token」
        try:
            items = await self._list_pages(
                "/1/clouddrive/share/sharepage/detail", page_size=200,
                pwd_id=pwd_id, stoken=stoken, pdir_fid=pdir_fid,
                _fetch_banner="0", _fetch_share="0", _sort="file_type:asc,file_name:asc",
            )
        except HTTPException:
            if use_cache:
                for tok_key in [k for k in self._share_token_cache if k[0] == pwd_id]:
                    self._share_token_cache.pop(tok_key, None)
            raise
        if use_cache:
            self._share_detail_cache[key] = (
                time.monotonic() + _SHARE_CACHE_TTL,
                [dict(item) for item in items],
            )
            self._share_detail_cache.move_to_end(key)
            while len(self._share_detail_cache) > 1024:
                self._share_detail_cache.popitem(last=False)
        return items

    async def share_save(self, pwd_id: str, stoken: str, fid_list: list[str],
                         fid_token_list: list[str], to_pdir_fid: str,
                         pdir_fid: str = "0") -> str:
        d = await self._req("POST", "/1/clouddrive/share/sharepage/save?pr=ucpro&fr=pc&uc_param_str=",
                            json={"fid_list": fid_list, "fid_token_list": fid_token_list,
                                  "to_pdir_fid": to_pdir_fid, "pwd_id": pwd_id,
                                  "stoken": stoken, "pdir_fid": pdir_fid, "scene": "link",
                                  "create_album": False})
        task_id = (d.get("data") or {}).get("task_id")
        if not task_id:
            raise HTTPException(502, "转存任务创建失败")
        return task_id

    async def start_move(self, fids: list[str], to_pdir_fid: str) -> str | None:
        if not fids:
            return None
        d = await self._req(
            "POST",
            "/1/clouddrive/file/move?pr=ucpro&fr=pc&uc_param_str=",
            json={
                "action_type": 1,
                "to_pdir_fid": to_pdir_fid,
                "filelist": fids,
                "exclude_fids": [],
            },
        )
        return (d.get("data") or {}).get("task_id")

    async def move(self, fids: list[str], to_pdir_fid: str) -> bool:
        task_id = await self.start_move(fids, to_pdir_fid)
        return await self.wait_task(task_id, timeout=25, adaptive=True) if task_id else True

    async def delete(self, fids: list[str]) -> bool:
        if not fids:
            return True
        d = await self._req("POST", "/1/clouddrive/file/delete?pr=ucpro&fr=pc&uc_param_str=",
                            json={"action_type": 2, "filelist": fids, "exclude_fids": []})
        task_id = (d.get("data") or {}).get("task_id")
        if task_id:
            return await self.wait_task(task_id, timeout=25, adaptive=True)
        return True

    async def task_info(self, task_id: str) -> dict[str, Any]:
        d = await self._req(
            "GET", "/1/clouddrive/task",
            params={"pr": "ucpro", "fr": "pc", "uc_param_str": "",
                    "task_id": task_id, "retry_index": "0"},
        )
        return d.get("data") or {}

    async def wait_task(self, task_id: str, timeout: float = 60, *, adaptive: bool = False) -> bool:
        waited = 0.0
        attempt = 0
        while waited < timeout:
            step = _TASK_POLL_DELAYS[min(attempt, len(_TASK_POLL_DELAYS) - 1)] if adaptive else 1.0
            step = min(step, max(0.0, timeout - waited)) if adaptive else 1.0
            await asyncio.sleep(step)
            waited += step
            attempt += 1
            data = await self.task_info(task_id)
            status = data.get("status")
            if status == 2:
                return True
            if status == 3:
                raise HTTPException(502, f"转存失败：{data.get('message') or '任务返回失败'}")
        return False


QUARK = Quark()


# ---------------------------------------------------------------- PanSou

SHARE_RE = re.compile(r"https?://(pan\.quark\.cn|pan\.baidu\.com|www\.aliyundrive\.com|"
                      r"alipan\.com|115\.com|115cdn\.com|cloud\.189\.cn|caiyun\.139\.com|"
                      r"pan\.xunlei\.com|www\.123pan\.com|mypikpak\.com)/s?/?[\w\-]+", re.I)


def parse_share(url: str) -> tuple[str, str]:
    """从夸克分享链接里抽出 (pwd_id, 提取码)。"""
    m = re.search(r"pan\.quark\.cn/s/([0-9a-zA-Z]+)", url or "")
    if not m:
        raise HTTPException(400, "不是夸克分享链接")
    pwd = ""
    mm = re.search(r"[?&](?:pwd|passcode)=([0-9a-zA-Z]{4})", url or "")
    if mm:
        pwd = mm.group(1)
    return m.group(1), pwd


class PanSou:
    def __init__(self, base_url: str | None = None) -> None:
        self._base_url = base_url
        self._pool = _LoopClientPool(timeout=90, max_connections=24, max_keepalive=16)
        self._cache: OrderedDict[tuple[Any, ...], tuple[float, dict[str, Any]]] = OrderedDict()

    @property
    def base(self) -> str:
        raw = self._base_url if self._base_url is not None else core.get_setting("pansou_url")
        return str(raw or "").strip().rstrip("/")

    async def search(self, kw: str, cloud_types: list[str] | None = None,
                     include: list[str] | None = None,
                     exclude: list[str] | None = None) -> dict[str, Any]:
        if not self.base:
            raise HTTPException(502, "尚未配置 pansou 地址")
        use_cache = httpx.AsyncClient is _ORIG_ASYNC_CLIENT
        cache_key = (
            self.base, kw,
            tuple(cloud_types or ()),
            tuple(include or ()),
            tuple(exclude or ()),
        )
        if use_cache:
            cached = self._cache.get(cache_key)
            if cached is not None:
                if time.monotonic() < cached[0]:
                    self._cache.move_to_end(cache_key)
                    return dict(cached[1])
                self._cache.pop(cache_key, None)
        payload: dict[str, Any] = {"kw": kw, "res": "merge", "src": "all"}
        if cloud_types:
            payload["cloud_types"] = cloud_types
        if include or exclude:
            payload["filter"] = {"include": include or [], "exclude": exclude or []}
        try:
            client = self._pool.get()
            if client is not None:
                r = await client.post(f"{self.base}/api/search", json=payload)
            else:
                async with httpx.AsyncClient(timeout=90) as c:
                    r = await c.post(f"{self.base}/api/search", json=payload)
            d = r.json()
            # pansou 返回 {code,message,data:{total,merged_by_type}}，统一剥一层
            if isinstance(d.get("data"), dict) and "merged_by_type" in d["data"]:
                d = d["data"]
            if use_cache and isinstance(d, dict):
                self._cache[cache_key] = (time.monotonic() + _PANSOU_CACHE_TTL, dict(d))
                self._cache.move_to_end(cache_key)
                while len(self._cache) > 256:
                    self._cache.popitem(last=False)
            return d
        except Exception as e:
            raise HTTPException(502, f"pansou 搜索失败：{e}")


PANSOU = PanSou()


# ---------------------------------------------------------------- TMDB（推荐 / 探索）

_GENERIC_EP_NAME_RE = re.compile(r"^(?:第\s*\d+\s*[集期话]|Episode\s*\d+|EP\.?\s*\d+)$", re.I)
_TMDB_NOTICE_EP_RE = re.compile(r"请(?:不要|勿)添加|禁止添加|请看讨论区")


def _is_blank_tmdb_stub(ep: dict[str, Any]) -> bool:
    name = str(ep.get("name") or "").strip()
    air_date = str(ep.get("air_date") or "").strip()
    overview = str(ep.get("overview") or "").strip()
    try:
        runtime = int(ep.get("runtime") or 0)
    except (TypeError, ValueError):
        runtime = 0
    return (
        not air_date
        and (not name or bool(_GENERIC_EP_NAME_RE.match(name)))
        and not overview
        and runtime <= 0
    )


def clean_tmdb_episodes(
    raw_episodes: list[dict[str, Any]],
    *,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """过滤 TMDB 公告占坑集与已清空的空白废稿占位集，并按集号升序排列（幂等）。"""
    if not raw_episodes:
        return []
    ref_today = today or datetime.now().date()

    filtered = [
        ep for ep in raw_episodes
        if not _TMDB_NOTICE_EP_RE.search(str(ep.get("name") or "").strip())
    ]
    if not filtered:
        return []

    if not any(not _is_blank_tmdb_stub(ep) for ep in filtered):
        return sorted(filtered, key=lambda e: int(e.get("episode_number") or 0))

    min_real_after: list[int | None] = [None] * len(filtered)
    running_min: int | None = None
    for idx in range(len(filtered) - 1, -1, -1):
        min_real_after[idx] = running_min
        if not _is_blank_tmdb_stub(filtered[idx]):
            ep_no = int(filtered[idx].get("episode_number") or 0)
            if ep_no > 0:
                running_min = ep_no if running_min is None else min(running_min, ep_no)

    finale_nums = [
        int(ep.get("episode_number") or 0)
        for ep in filtered
        if not _is_blank_tmdb_stub(ep) and str(ep.get("episode_type") or "").lower() == "finale"
    ]
    finale_num = max(finale_nums) if finale_nums else None

    has_custom_titles = any(
        (name := str(ep.get("name") or "").strip()) and not _GENERIC_EP_NAME_RE.match(name)
        for ep in filtered
    )
    dated_dates: list[date] = []
    for ep in filtered:
        ad = str(ep.get("air_date") or "").strip()
        if ad:
            try:
                dated_dates.append(date.fromisoformat(ad))
            except ValueError:
                pass
    season_finished_stale = bool(
        has_custom_titles and len(dated_dates) >= 2 and (ref_today - max(dated_dates)).days > 45
    )

    stage1: list[dict[str, Any]] = []
    for idx, ep in enumerate(filtered):
        if _is_blank_tmdb_stub(ep):
            ep_no = int(ep.get("episode_number") or 0)
            later_min = min_real_after[idx]
            if later_min is not None and ep_no > later_min:
                continue
            if finale_num is not None and ep_no > finale_num:
                continue
            if season_finished_stale:
                continue
        stage1.append(ep)

    stage1.sort(key=lambda e: int(e.get("episode_number") or 0))

    cleaned: list[dict[str, Any]] = []
    prev_num = 0
    for ep in stage1:
        ep_no = int(ep.get("episode_number") or 0)
        if _is_blank_tmdb_stub(ep) and prev_num > 0 and ep_no > prev_num + 1:
            continue
        cleaned.append(ep)
        if ep_no > 0:
            prev_num = ep_no
    return cleaned


class TMDB:
    BASE = "https://api.themoviedb.org/3"
    IMG = "https://image.tmdb.org/t/p/w342"

    def __init__(self) -> None:
        self._pool = _LoopClientPool(timeout=25, max_connections=16, max_keepalive=10)

    @property
    def key(self) -> str:
        return str(core.get_setting("tmdb_api_key") or "")

    async def get(self, path: str, **params: Any) -> dict[str, Any]:
        if not self.key:
            raise HTTPException(503, "未配置 TMDB API Key（系统设置 → 连接）")
        params.setdefault("language", "zh-CN")
        params["api_key"] = self.key
        client = self._pool.get()
        if client is not None:
            r = await client.get(f"{self.BASE}{path}", params=params)
        else:
            async with httpx.AsyncClient(timeout=25) as c:
                r = await c.get(f"{self.BASE}{path}", params=params)
        if r.status_code != 200:
            raise HTTPException(502, f"TMDB 请求失败（HTTP {r.status_code}）")
        return r.json()

    def shape(self, it: dict[str, Any], media: str, source: str = "tmdb") -> dict[str, Any]:
        return {
            "id": it.get("id"),
            "media": media,
            "source": source,
            "title": it.get("title") or it.get("name") or "",
            "original_title": it.get("original_title") or it.get("original_name") or "",
            "year": (it.get("release_date") or it.get("first_air_date") or "")[:4],
            "vote": round(it.get("vote_average") or 0, 1),
            "vote_count": int(it.get("vote_count") or 0),
            "popularity": float(it.get("popularity") or 0.0),
            "overview": (it.get("overview") or "")[:200],
            "poster": f"{self.IMG}{it['poster_path']}" if it.get("poster_path") else "",
            "backdrop": f"https://image.tmdb.org/t/p/w780{it['backdrop_path']}"
                        if it.get("backdrop_path") else "",
        }

    async def trending(self, media: str = "all", window: str = "week") -> list[dict[str, Any]]:
        if media == "movie":
            d = await self.get(
                "/discover/movie",
                with_origin_country="CN|HK|TW",
                sort_by="popularity.desc",
                **{"primary_release_date.gte": "2024-01-01", "primary_release_date.lte": "2026-12-31"},
            )
            return [
                self.shape(it, "movie", "tmdb")
                for it in (d.get("results") or [])
                if re.search(r"[\u4e00-\u9fff]", it.get("title") or "")
            ]
        if media == "tv":
            d = await self.get(
                "/discover/tv",
                with_origin_country="CN",
                without_genres="16",
                sort_by="popularity.desc",
                **{"first_air_date.gte": "2024-06-01", "first_air_date.lte": "2026-12-31"},
            )
            return [
                self.shape(it, "tv", "tmdb")
                for it in (d.get("results") or [])
                if re.search(r"[\u4e00-\u9fff]", it.get("name") or "")
            ]
        secs = await self.recommend_sections()
        return secs[0]["items"] if secs else []

    async def recommend_sections(self) -> list[dict[str, Any]]:
        tasks = [
            # 0: 中国院线近期热映电影 (按人气)
            self.get(
                "/discover/movie",
                with_origin_country="CN|HK|TW",
                sort_by="popularity.desc",
                **{"primary_release_date.gte": "2024-06-01", "primary_release_date.lte": "2026-12-31"},
            ),
            # 1: 中国院线最新上映电影 (按上映时间)
            self.get(
                "/discover/movie",
                region="CN",
                with_original_language="zh",
                sort_by="primary_release_date.desc",
                **{"vote_count.gte": 2, "primary_release_date.lte": "2026-11-30"},
            ),
            # 2: 近期热播国产剧集
            self.get(
                "/discover/tv",
                with_origin_country="CN",
                without_genres="16",
                sort_by="popularity.desc",
                **{"first_air_date.gte": "2025-01-01", "first_air_date.lte": "2026-12-31"},
            ),
            # 3: 热门大陆综艺
            self.get(
                "/discover/tv",
                with_origin_country="CN",
                with_genres="10764",
                sort_by="popularity.desc",
                page=1,
            ),
            # 4: 国漫热播 (Bangumi 每日放送风格)
            self.get(
                "/discover/tv",
                with_origin_country="CN",
                with_genres="16",
                sort_by="popularity.desc",
                **{"air_date.gte": "2024-01-01"},
            ),
            # 5: 热门番剧趋势 (AniList / 亚洲番剧中文译名)
            self.get(
                "/discover/tv",
                with_origin_country="CN|JP",
                with_genres="16",
                sort_by="vote_count.desc",
                page=1,
            ),
            # 6: 华语高分电影榜
            self.get(
                "/discover/movie",
                with_origin_country="CN|HK|TW",
                sort_by="vote_average.desc",
                **{"vote_count.gte": 120},
            ),
            # 7: 华语高分剧集榜
            self.get(
                "/discover/tv",
                with_origin_country="CN",
                without_genres="16",
                sort_by="vote_average.desc",
                **{"vote_count.gte": 40},
            ),
        ]
        res = await asyncio.gather(*tasks, return_exceptions=True)

        def _list(idx: int, default_media: str, source: str = "tmdb") -> list[dict[str, Any]]:
            r = res[idx] if idx < len(res) else None
            if not isinstance(r, dict):
                return []
            out = []
            for it in r.get("results") or []:
                m = it.get("media_type") or default_media
                if m not in ("movie", "tv"):
                    continue
                shaped = self.shape(it, m, source)
                if not re.search(r"[\u4e00-\u9fff]", shaped.get("title") or ""):
                    continue
                out.append(shaped)
            return out

        hot_movies = _list(0, "movie", "tmdb")
        now_movies = _list(1, "movie", "tmdb")
        hot_tv = _list(2, "tv", "tmdb")
        variety_tv = _list(3, "tv", "tmdb")
        cn_anime = _list(4, "tv", "bangumi")
        trend_anime = _list(5, "tv", "anilist")
        top_movies = _list(6, "movie", "tmdb")
        top_tv = _list(7, "tv", "tmdb")

        # 流行趋势：交错融合院线热门华语电影与热播国产剧集/综艺
        trending_mix: list[dict[str, Any]] = []
        seen_mix: set[str] = set()
        max_len = max(len(hot_movies), len(hot_tv), len(variety_tv))
        for i in range(max_len):
            for pool in (hot_movies, hot_tv, variety_tv):
                if i < len(pool):
                    it = pool[i]
                    k = f"{it['media']}-{it['id']}"
                    if k not in seen_mix:
                        seen_mix.add(k)
                        trending_mix.append(it)

        # 正在热映：最新上映院线华语片 + 近期高人气院线片去重合并
        now_playing_merged: list[dict[str, Any]] = []
        seen_now: set[int] = set()
        for it in now_movies + hot_movies:
            mid = int(it.get("id") or 0)
            if mid and mid not in seen_now:
                seen_now.add(mid)
                now_playing_merged.append(it)

        # 热播剧集：融合新开播热剧与热播综艺
        tv_merged: list[dict[str, Any]] = []
        seen_tv: set[int] = set()
        for it in hot_tv + variety_tv:
            tid = int(it.get("id") or 0)
            if tid and tid not in seen_tv:
                seen_tv.add(tid)
                tv_merged.append(it)

        return [
            {"key": "trending", "title": "流行趋势", "cat": "all", "items": trending_mix[:20]},
            {"key": "now_playing", "title": "正在热映", "cat": "movie", "items": now_playing_merged[:20]},
            {"key": "popular_tv", "title": "热播剧集", "cat": "tv", "items": tv_merged[:20]},
            {"key": "bangumi", "title": "Bangumi每日放送", "cat": "anime", "items": cn_anime[:20]},
            {"key": "anilist", "title": "AniList 当前趋势", "cat": "anime", "items": trend_anime[:20]},
            {"key": "popular_movie", "title": "院线热门电影", "cat": "movie", "items": hot_movies[:20]},
            {"key": "top_movie", "title": "华语高分电影", "cat": "rank", "items": top_movies[:20]},
            {"key": "top_tv", "title": "华语高分剧集", "cat": "rank", "items": top_tv[:20]},
        ]

    async def recommend_section_page(self, key: str, page: int = 1) -> list[dict[str, Any]]:
        def _shape_cn(raw: dict[str, Any], media: str, source: str = "tmdb") -> list[dict[str, Any]]:
            out = []
            for it in (raw or {}).get("results") or []:
                m = it.get("media_type") or media
                if m not in ("movie", "tv"):
                    continue
                shaped = self.shape(it, m, source)
                if re.search(r"[\u4e00-\u9fff]", shaped.get("title") or ""):
                    out.append(shaped)
            return out

        if key == "trending":
            m_res, t_res = await asyncio.gather(
                self.get(
                    "/discover/movie",
                    with_origin_country="CN|HK|TW",
                    sort_by="popularity.desc",
                    page=page,
                    **{"primary_release_date.gte": "2023-01-01", "primary_release_date.lte": "2026-12-31"},
                ),
                self.get(
                    "/discover/tv",
                    with_origin_country="CN",
                    without_genres="16",
                    sort_by="popularity.desc",
                    page=page,
                    **{"first_air_date.gte": "2023-01-01", "first_air_date.lte": "2026-12-31"},
                ),
                return_exceptions=True,
            )
            movies = _shape_cn(m_res if isinstance(m_res, dict) else {}, "movie", "tmdb")
            tvs = _shape_cn(t_res if isinstance(t_res, dict) else {}, "tv", "tmdb")
            mixed: list[dict[str, Any]] = []
            for i in range(max(len(movies), len(tvs))):
                if i < len(movies):
                    mixed.append(movies[i])
                if i < len(tvs):
                    mixed.append(tvs[i])
            return mixed

        if key == "now_playing":
            d = await self.get(
                "/discover/movie",
                region="CN",
                with_original_language="zh",
                sort_by="primary_release_date.desc",
                page=page,
                **{"vote_count.gte": 1, "primary_release_date.lte": "2026-11-30"},
            )
            return _shape_cn(d, "movie", "tmdb")

        if key == "popular_tv":
            d = await self.get(
                "/discover/tv",
                with_origin_country="CN",
                without_genres="16",
                sort_by="popularity.desc",
                page=page,
                **{"first_air_date.gte": "2023-01-01", "first_air_date.lte": "2026-12-31"},
            )
            return _shape_cn(d, "tv", "tmdb")

        if key == "bangumi":
            d = await self.get(
                "/discover/tv",
                with_origin_country="CN",
                with_genres="16",
                sort_by="popularity.desc",
                page=page,
            )
            return _shape_cn(d, "tv", "bangumi")

        if key == "anilist":
            d = await self.get(
                "/discover/tv",
                with_origin_country="CN|JP",
                with_genres="16",
                sort_by="vote_count.desc",
                page=page,
            )
            return _shape_cn(d, "tv", "anilist")

        if key == "popular_movie":
            d = await self.get(
                "/discover/movie",
                with_origin_country="CN|HK|TW",
                sort_by="popularity.desc",
                page=page,
            )
            return _shape_cn(d, "movie", "tmdb")

        if key == "top_movie":
            d = await self.get(
                "/discover/movie",
                with_origin_country="CN|HK|TW",
                sort_by="vote_average.desc",
                page=page,
                **{"vote_count.gte": 80},
            )
            return _shape_cn(d, "movie", "tmdb")

        if key == "top_tv":
            d = await self.get(
                "/discover/tv",
                with_origin_country="CN",
                without_genres="16",
                sort_by="vote_average.desc",
                page=page,
                **{"vote_count.gte": 30},
            )
            return _shape_cn(d, "tv", "tmdb")

        return []

    async def discover(self, media: str = "movie", genre: str = "", year: str = "",
                       sort: str = "popularity.desc", page: int = 1) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "sort_by": sort,
            "page": page,
            "with_origin_country": "CN|HK|TW" if media == "movie" else "CN",
            "vote_count.gte": 5 if sort == "popularity.desc" else 30,
        }
        if genre:
            params["with_genres"] = genre
        if year:
            params["primary_release_year" if media == "movie" else "first_air_date_year"] = year
        d = await self.get(f"/discover/{media}", **params)
        return [
            self.shape(it, media)
            for it in (d.get("results") or [])
            if re.search(r"[\u4e00-\u9fff]", (it.get("title") or it.get("name") or ""))
        ]

    async def search_multi(self, query: str, page: int = 1, language: str = "zh-CN") -> list[dict[str, Any]]:
        d = await self.get("/search/multi", query=query, page=page, include_adult="false", language=language)
        out = []
        for it in d.get("results") or []:
            m = it.get("media_type")
            if m not in ("movie", "tv"):
                continue
            out.append(self.shape(it, m))
        return out

    async def alternative_titles(self, media: str, tmdb_id: int) -> list[str]:
        m = "tv" if media in ("tv", "电视剧") else "movie"
        d = await self.get(f"/{m}/{tmdb_id}/alternative_titles")
        rows = d.get("results") or d.get("titles") or []
        return [str(r["title"]).strip() for r in rows if isinstance(r, dict) and r.get("title")]

    async def detail(self, media: str, tmdb_id: int) -> dict[str, Any]:
        m = "tv" if media in ("tv", "电视剧") else "movie"
        d = await self.get(f"/{m}/{tmdb_id}", append_to_response="credits,external_ids")
        credits = d.get("credits") or {}
        ext = d.get("external_ids") or {}

        directors: list[dict[str, str]] = []
        seen_dir: set[str] = set()
        for c in d.get("created_by") or []:
            nm = c.get("name")
            if nm and nm not in seen_dir:
                seen_dir.add(nm)
                directors.append({"job": "Director", "name": nm})
        for c in credits.get("crew") or []:
            nm = c.get("name")
            job = c.get("job") or ""
            dept = c.get("department") or ""
            if nm and nm not in seen_dir and (job in ("Director", "Series Director", "Executive Producer") or dept == "Directing"):
                seen_dir.add(nm)
                directors.append({"job": "Director", "name": nm})
            if len(directors) >= 4:
                break

        cast = []
        for c in (credits.get("cast") or [])[:16]:
            cast.append({
                "id": c.get("id"),
                "name": c.get("name") or "",
                "character": c.get("character") or "",
                "profile": f"https://image.tmdb.org/t/p/w185{c['profile_path']}" if c.get("profile_path") else "",
            })

        seasons = []
        if m == "tv":
            raw_seasons = d.get("seasons") or []
            # Sort 1..N first, then 0 (特别篇) at the end
            raw_seasons_sorted = sorted(
                raw_seasons,
                key=lambda s: (0 if (s.get("season_number") or 0) > 0 else 1, s.get("season_number") or 0)
            )
            for s in raw_seasons_sorted:
                snum = int(s.get("season_number") or 0)
                seasons.append({
                    "season_number": snum,
                    "name": "特别篇" if snum == 0 else f"第 {snum} 季",
                    "episode_count": s.get("episode_count") or 0,
                    "air_date": s.get("air_date") or "",
                    "overview": s.get("overview") or "",
                    "poster": f"{self.IMG}{s['poster_path']}" if s.get("poster_path") else "",
                })

        runtime = d.get("runtime")
        if not runtime and d.get("episode_run_time"):
            runtime = d["episode_run_time"][0]

        countries = d.get("origin_country") or [
            c.get("name") for c in (d.get("production_countries") or []) if c.get("name")
        ]
        country_map = {"CN": "China", "US": "United States", "JP": "Japan", "KR": "South Korea", "GB": "United Kingdom", "HK": "Hong Kong", "TW": "Taiwan"}
        country_str = ", ".join(country_map.get(c, c) for c in countries) if countries else "—"

        companies = [c.get("name") for c in (d.get("production_companies") or []) if c.get("name")][:3]

        return {
            "id": d.get("id") or tmdb_id,
            "media": m,
            "title": d.get("title") or d.get("name") or "",
            "original_title": d.get("original_title") or d.get("original_name") or "",
            "year": (d.get("release_date") or d.get("first_air_date") or "")[:4],
            "release_date": d.get("release_date") or d.get("first_air_date") or "—",
            "status": d.get("status") or "—",
            "original_language": d.get("original_language") or "—",
            "origin_country": country_str,
            "production_companies": companies,
            "runtime": runtime or 0,
            "genres": [g.get("name") for g in (d.get("genres") or []) if g.get("name")],
            "vote": round(d.get("vote_average") or 0, 1),
            "overview": d.get("overview") or "暂无简介",
            "poster": f"https://image.tmdb.org/t/p/w500{d['poster_path']}" if d.get("poster_path") else "",
            "backdrop": f"https://image.tmdb.org/t/p/w1280{d['backdrop_path']}" if d.get("backdrop_path") else "",
            "directors": directors,
            "cast": cast,
            "seasons": seasons,
            "external_ids": {
                "tmdb": d.get("id") or tmdb_id,
                "imdb": ext.get("imdb_id") or d.get("imdb_id") or "",
                "tvdb": ext.get("tvdb_id") or "",
            },
        }

    async def season_detail(self, tmdb_id: int, season_number: int) -> dict[str, Any]:
        d = await self.get(f"/tv/{tmdb_id}/season/{season_number}")
        eps = []
        for ep in clean_tmdb_episodes(d.get("episodes") or []):
            eps.append({
                "episode_number": ep.get("episode_number"),
                "name": ep.get("name") or f"第 {ep.get('episode_number')} 集",
                "overview": ep.get("overview") or "",
                "air_date": ep.get("air_date") or "",
                "runtime": ep.get("runtime") or 0,
                "episode_type": ep.get("episode_type") or "",
                "still": f"https://image.tmdb.org/t/p/w300{ep['still_path']}" if ep.get("still_path") else "",
            })
        return {"season_number": season_number, "episodes": eps}


TMDB = TMDB()
