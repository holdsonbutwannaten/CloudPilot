"""Native Quark (夸克网盘) driver — full file ops, capacity, share transfer, and AI episode pipeline."""
from __future__ import annotations

import asyncio
import datetime
import re
import time
import weakref
from collections import OrderedDict
from typing import Any

import httpx
from fastapi import HTTPException

from ..base import CapacityInfo, FileItem, IdBasedDriver, compute_capacity

_ORIG_ASYNC_CLIENT = httpx.AsyncClient
_SHARE_CACHE_TTL = 180.0
_SHARE_TOKEN_CACHE_MAX = 512
_SHARE_DETAIL_CACHE_MAX = 1024
_TASK_POLL_DELAYS = (0.2, 0.3, 0.5, 0.8, 1.0)

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/121.0 Safari/537.36"
)
_QUARK_BASE = "https://drive-pc.quark.cn"


def _ms_to_iso(val: Any) -> str | None:
    try:
        n = int(val)
        if n <= 0:
            return None
        if n > 10_000_000_000:
            n = n / 1000.0
        return datetime.datetime.fromtimestamp(n, tz=datetime.timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return None


class QuarkClient:
    """Async client for Quark Cloud Drive web API bound to a specific mount's Cookie."""

    def __init__(self, cookie: str, *, root_fid: str = "0") -> None:
        self._cookie = (cookie or "").strip()
        self.root_fid = (root_fid or "0").strip() or "0"
        self._http_clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = (
            weakref.WeakKeyDictionary()
        )
        self._share_token_cache: OrderedDict[tuple[str, str], tuple[float, str]] = OrderedDict()
        self._share_detail_cache: OrderedDict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = OrderedDict()

    def clear_share_cache(self) -> None:
        self._share_token_cache.clear()
        self._share_detail_cache.clear()

    def _pooled_client(self) -> httpx.AsyncClient | None:
        if httpx.AsyncClient is not _ORIG_ASYNC_CLIENT:
            return None
        loop = asyncio.get_running_loop()
        client = self._http_clients.get(loop)
        if client is None or client.is_closed:
            client = _ORIG_ASYNC_CLIENT(
                timeout=40,
                limits=httpx.Limits(max_connections=32, max_keepalive_connections=20, keepalive_expiry=30.0),
            )
            self._http_clients[loop] = client
        return client

    def cookie(self) -> str:
        if not self._cookie:
            raise HTTPException(503, "尚未配置夸克网盘 Cookie")
        return self._cookie

    async def _req(self, method: str, path: str, **kw: Any) -> dict[str, Any]:
        headers = {
            "User-Agent": _UA,
            "Cookie": self.cookie(),
            "Referer": "https://pan.quark.cn/",
            "Origin": "https://pan.quark.cn",
        }
        client = self._pooled_client()
        try:
            if client is not None:
                r = await client.request(method, f"{_QUARK_BASE}{path}", headers=headers, **kw)
            else:
                async with httpx.AsyncClient(timeout=40, headers=headers) as c:
                    r = await c.request(method, f"{_QUARK_BASE}{path}", **kw)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"夸克网盘请求失败：{e}")
        try:
            d = r.json()
        except Exception:
            raise HTTPException(502, f"夸克网盘返回非 JSON（HTTP {r.status_code}）")
        if d.get("status") and d.get("status") != 200:
            raise HTTPException(502, f"夸克接口错误：{d.get('message') or d.get('error')}")
        if d.get("code") not in (0, None):
            raise HTTPException(502, f"夸克接口错误：{d.get('message')}")
        return d

    async def capacity(self) -> dict[str, Any]:
        d = await self._req("GET", "/1/clouddrive/member?pr=ucpro&fr=pc&uc_param_str=")
        data = d.get("data") or {}
        total, used = data.get("total_capacity") or 0, data.get("use_capacity") or 0
        return {
            "member_type": data.get("member_type") or "",
            "total": total,
            "used": used,
            "free": max(total - used, 0),
            "percent": round(used / total * 100, 1) if total else 0.0,
        }

    @staticmethod
    def _pagination_int(value: Any) -> int:
        try:
            return max(0, int(value))
        except (TypeError, ValueError, OverflowError):
            return 0

    async def _list_pages(self, path: str, *, page_size: int, **query: str) -> list[dict[str, Any]]:
        params = {
            "pr": "ucpro",
            "fr": "pc",
            "uc_param_str": "",
            "_size": str(page_size),
            "_fetch_total": "1",
            **query,
        }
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
            return next(
                (
                    str(item["fid"])
                    for item in await self.ls(parent)
                    if item.get("file_name") == name
                    and item.get("fid")
                    and (item.get("dir") or item.get("file_type") in (0, "0"))
                ),
                None,
            )

        fid = self.root_fid
        for part in [p for p in (path or "").strip("/").split("/") if p]:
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
        d = await self._req(
            "POST",
            "/1/clouddrive/file?pr=ucpro&fr=pc&uc_param_str=",
            json={"pdir_fid": pdir_fid, "file_name": name, "dir_path": "", "dir_init_lock": False},
        )
        return str((d.get("data") or {}).get("fid") or "")

    async def rename(self, fid: str, name: str) -> None:
        await self._req(
            "POST",
            "/1/clouddrive/file/rename?pr=ucpro&fr=pc&uc_param_str=",
            json={"fid": fid, "file_name": name},
        )

    async def start_move(self, fids: list[str], to_pdir_fid: str) -> str | None:
        if not fids:
            return None
        d = await self._req(
            "POST",
            "/1/clouddrive/file/move?pr=ucpro&fr=pc&uc_param_str=",
            json={"action_type": 1, "to_pdir_fid": to_pdir_fid, "filelist": fids, "exclude_fids": []},
        )
        return (d.get("data") or {}).get("task_id")

    async def move(self, fids: list[str], to_pdir_fid: str) -> bool:
        task_id = await self.start_move(fids, to_pdir_fid)
        return await self.wait_task(task_id, timeout=25) if task_id else True

    async def delete(self, fids: list[str]) -> bool:
        if not fids:
            return True
        d = await self._req(
            "POST",
            "/1/clouddrive/file/delete?pr=ucpro&fr=pc&uc_param_str=",
            json={"action_type": 2, "filelist": fids, "exclude_fids": []},
        )
        task_id = (d.get("data") or {}).get("task_id")
        if task_id:
            return await self.wait_task(task_id, timeout=25)
        return True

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
        d = await self._req(
            "POST",
            "/1/clouddrive/share/sharepage/token?pr=ucpro&fr=pc",
            json={"pwd_id": pwd_id, "passcode": passcode},
        )
        stoken = (d.get("data") or {}).get("stoken")
        if not stoken:
            raise HTTPException(400, "分享链接无效或提取码错误")
        token_str = str(stoken)
        if use_cache:
            self._share_token_cache[key] = (time.monotonic() + _SHARE_CACHE_TTL, token_str)
            self._share_token_cache.move_to_end(key)
            while len(self._share_token_cache) > _SHARE_TOKEN_CACHE_MAX:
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
        try:
            items = await self._list_pages(
                "/1/clouddrive/share/sharepage/detail",
                page_size=200,
                pwd_id=pwd_id,
                stoken=stoken,
                pdir_fid=pdir_fid,
                _fetch_banner="0",
                _fetch_share="0",
                _sort="file_type:asc,file_name:asc",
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
            while len(self._share_detail_cache) > _SHARE_DETAIL_CACHE_MAX:
                self._share_detail_cache.popitem(last=False)
        return items

    async def share_save(
        self,
        pwd_id: str,
        stoken: str,
        fid_list: list[str],
        fid_token_list: list[str],
        to_pdir_fid: str,
        pdir_fid: str = "0",
    ) -> str:
        d = await self._req(
            "POST",
            "/1/clouddrive/share/sharepage/save?pr=ucpro&fr=pc&uc_param_str=",
            json={
                "fid_list": fid_list,
                "fid_token_list": fid_token_list,
                "to_pdir_fid": to_pdir_fid,
                "pwd_id": pwd_id,
                "stoken": stoken,
                "pdir_fid": pdir_fid,
                "scene": "link",
                "create_album": False,
            },
        )
        task_id = (d.get("data") or {}).get("task_id")
        if not task_id:
            raise HTTPException(502, "转存任务创建失败")
        return str(task_id)

    async def task_info(self, task_id: str) -> dict[str, Any]:
        d = await self._req(
            "GET",
            "/1/clouddrive/task",
            params={"pr": "ucpro", "fr": "pc", "uc_param_str": "", "task_id": task_id, "retry_index": "0"},
        )
        return d.get("data") or {}

    async def wait_task(self, task_id: str, timeout: float = 60) -> bool:
        waited = 0.0
        attempt = 0
        while waited < timeout:
            step = _TASK_POLL_DELAYS[min(attempt, len(_TASK_POLL_DELAYS) - 1)]
            step = min(step, max(0.0, timeout - waited))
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


class QuarkDriver(IdBasedDriver):
    driver_id = "quark"
    root_id_key = "root_folder_id"
    default_root_id = "0"

    def __init__(self, config: dict[str, Any], *, mount_id: str = "", cache_ttl: int = 30) -> None:
        super().__init__(config, mount_id=mount_id, cache_ttl=cache_ttl)
        self.client = QuarkClient(str(self.cfg("cookie")), root_fid=self.root_id)

    def get_quark_like_client(self) -> QuarkClient:
        return self.client

    async def list_by_id(self, folder_id: str) -> list[FileItem]:
        rows = await self.client.ls(folder_id)
        out: list[FileItem] = []
        for it in rows:
            name = str(it.get("file_name") or "")
            fid = str(it.get("fid") or "")
            if not name or not fid:
                continue
            is_dir = bool(it.get("dir") or it.get("file_type") in (0, "0"))
            out.append(
                FileItem(
                    name=name,
                    is_dir=is_dir,
                    size=int(it.get("size") or 0),
                    modified=_ms_to_iso(it.get("updated_at") or it.get("l_updated_at")),
                    file_id=fid,
                )
            )
        return out

    async def mkdir_by_id(self, parent_id: str, name: str) -> str:
        return await self.client.mkdir(parent_id, name)

    async def rename_by_id(self, file_id: str, new_name: str, *, is_dir: bool = False) -> None:
        await self.client.rename(file_id, new_name)

    async def move_by_id(self, file_ids: list[str], to_parent_id: str) -> list[str]:
        task_id = await self.client.start_move(file_ids, to_parent_id)
        return [task_id] if task_id else []

    async def move_task_finished(self, task_id: str) -> bool:
        data = await self.client.task_info(task_id)
        return data.get("status") in (2, 3)

    async def remove_by_id(self, file_ids: list[str]) -> None:
        await self.client.delete(file_ids)

    async def capacity(self) -> CapacityInfo:
        try:
            cap = await self.client.capacity()
            return compute_capacity(cap["total"], cap["used"], member_type=cap.get("member_type") or "")
        except HTTPException as e:
            return CapacityInfo(available=False, error=str(e.detail))
        except Exception as e:
            return CapacityInfo(available=False, error=str(e))

    def parse_share(self, url: str) -> tuple[str, str]:
        m = re.search(r"pan\.quark\.cn/s/([0-9a-zA-Z]+)", url or "", re.I)
        if not m:
            raise HTTPException(400, "不是有效的夸克分享链接")
        pwd = ""
        mm = re.search(r"[?&](?:pwd|passcode)=([0-9a-zA-Z]{4})", url or "")
        if mm:
            pwd = mm.group(1)
        return m.group(1), pwd

    async def save_share(self, url: str, pwd: str, dst_dir: str) -> tuple[bool, str]:
        pwd_id, link_pwd = self.parse_share(url)
        stoken = await self.client.share_token(pwd_id, pwd or link_pwd)
        detail = await self.client.share_detail(pwd_id, stoken)
        if not detail:
            raise HTTPException(400, "分享内容为空")
        fids = [d["fid"] for d in detail if d.get("fid")]
        tokens = [d.get("share_fid_token") or d.get("fid_token") or "" for d in detail if d.get("fid")]
        target = await self.resolve_dir_id(dst_dir, create=True)
        task_id = await self.client.share_save(pwd_id, stoken, fids, tokens, target)
        ok = await self.client.wait_task(task_id)
        return ok, "" if ok else "任务超时，稍后自动完成"
