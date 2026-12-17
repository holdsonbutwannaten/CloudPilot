"""Native Baidu Netdisk (百度网盘) driver — Cookie & OpenAPI modes with file ops, capacity, and share transfer."""
from __future__ import annotations

import asyncio
import datetime
import json
import re
import time
from typing import Any

import httpx
from fastapi import HTTPException

from ..base import (
    BaseDriver,
    CapacityInfo,
    FileItem,
    compute_capacity,
    join_rel,
    normalize_rel_path,
)

_PAN_BASE = "https://pan.baidu.com"
_OAUTH_TOKEN_URL = "https://openapi.baidu.com/oauth/2.0/token"
_WEB_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/121.0 Safari/537.36"
)


def _ts_to_iso(val: Any) -> str | None:
    try:
        n = int(val)
        return datetime.datetime.fromtimestamp(n, tz=datetime.timezone.utc).isoformat() if n > 0 else None
    except (TypeError, ValueError, OSError):
        return None


class BaiduNetdiskDriver(BaseDriver):
    driver_id = "baidu"

    def __init__(self, config: dict[str, Any], *, mount_id: str = "", cache_ttl: int = 30) -> None:
        super().__init__(config, mount_id=mount_id, cache_ttl=cache_ttl)
        self._access_token = str(self.cfg("access_token") or "")
        self._expires_at = 0.0
        self._bdstoken = ""
        self._lock = asyncio.Lock()

    @property
    def _auth_mode(self) -> str:
        return str(self.cfg("auth_mode", "cookie") or "cookie")

    @property
    def _root_path(self) -> str:
        return normalize_rel_path(str(self.cfg("root_folder_path", "/") or "/"))

    def _remote_path(self, rel_path: str) -> str:
        rel = normalize_rel_path(rel_path)
        if self._root_path == "/":
            return rel
        return self._root_path if rel == "/" else f"{self._root_path.rstrip('/')}{rel}"

    def _cookie_string(self) -> str:
        cookie = str(self.cfg("cookie") or "")
        if not cookie:
            raise HTTPException(503, "尚未配置百度网盘 Cookie（需包含 BDUSS 和 STOKEN）")
        return cookie

    async def _ensure_token(self, force: bool = False) -> str:
        if not force and self._access_token and (self._expires_at == 0 or time.monotonic() < self._expires_at - 60):
            return self._access_token
        async with self._lock:
            if not force and self._access_token and (self._expires_at == 0 or time.monotonic() < self._expires_at - 60):
                return self._access_token
            refresh_token = str(self.cfg("refresh_token"))
            client_id = str(self.cfg("client_id"))
            client_secret = str(self.cfg("client_secret"))
            if not (refresh_token and client_id and client_secret):
                if self._access_token:
                    return self._access_token
                raise HTTPException(503, "请配置百度网盘 Access Token，或填写 Refresh Token + AppKey + SecretKey")
            try:
                async with httpx.AsyncClient(timeout=25) as c:
                    r = await c.get(
                        _OAUTH_TOKEN_URL,
                        params={
                            "grant_type": "refresh_token",
                            "refresh_token": refresh_token,
                            "client_id": client_id,
                            "client_secret": client_secret,
                        },
                    )
                d = r.json()
            except Exception as e:
                raise HTTPException(502, f"百度网盘刷新令牌失败：{e}")
            tok = d.get("access_token")
            if not tok:
                raise HTTPException(502, f"百度网盘刷新令牌失败：{d.get('error_description') or d.get('error') or '未知错误'}")
            self._access_token = str(tok)
            self._expires_at = time.monotonic() + int(d.get("expires_in") or 2592000)
            return self._access_token

    async def _call(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        req_params = dict(params or {})
        headers = {"User-Agent": _WEB_UA if self._auth_mode == "cookie" else "pan.baidu.com"}
        if self._auth_mode == "cookie":
            headers["Cookie"] = self._cookie_string()
            headers["Referer"] = "https://pan.baidu.com/disk/main"
        else:
            req_params["access_token"] = await self._ensure_token()
        if extra_headers:
            headers.update(extra_headers)
        try:
            async with httpx.AsyncClient(timeout=35, headers=headers) as c:
                r = await c.request(method, f"{_PAN_BASE}{path}", params=req_params, data=data)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"百度网盘请求失败：{e}")
        try:
            d = r.json()
        except Exception:
            raise HTTPException(502, f"百度网盘返回非 JSON（HTTP {r.status_code}）")
        errno = d.get("errno", 0)
        if errno not in (0, None):
            msg = d.get("errmsg") or d.get("show_msg") or ("认证失效，请更新 Cookie 或令牌" if errno == -6 else "请求失败")
            raise HTTPException(502, f"百度网盘接口错误 (errno={errno})：{msg}")
        return d

    async def _ensure_bdstoken(self) -> str:
        if self._bdstoken:
            return self._bdstoken
        d = await self._call(
            "GET",
            "/api/gettemplatevariable",
            params={"fields": '["bdstoken"]', "web": "1", "clienttype": "0"},
        )
        tok = str((d.get("result") or {}).get("bdstoken") or "")
        if not tok:
            raise HTTPException(502, "百度网盘未返回 bdstoken，请确认 Cookie 有效且包含 BDUSS 与 STOKEN")
        self._bdstoken = tok
        return tok

    async def ls(self, rel_path: str = "/", *, per_page: int = 1000) -> list[FileItem]:
        remote = self._remote_path(rel_path)
        items: list[FileItem] = []
        start = 0
        limit = 500
        while True:
            if self._auth_mode == "cookie":
                d = await self._call(
                    "GET",
                    "/api/list",
                    params={
                        "dir": remote,
                        "num": str(limit),
                        "page": str(start // limit + 1),
                        "order": "name",
                        "desc": "0",
                        "web": "1",
                    },
                )
            else:
                d = await self._call(
                    "GET",
                    "/rest/2.0/xpan/file",
                    params={"method": "list", "dir": remote, "start": str(start), "limit": str(limit), "web": "web"},
                )
            batch = d.get("list") or []
            if not batch:
                break
            for row in batch:
                name = str(row.get("server_filename") or "")
                if not name:
                    continue
                items.append(
                    FileItem(
                        name=name,
                        is_dir=bool(row.get("isdir")),
                        size=int(row.get("size") or 0),
                        modified=_ts_to_iso(row.get("server_mtime") or row.get("local_mtime")),
                        file_id=str(row.get("fs_id") or ""),
                    )
                )
            start += len(batch)
            if len(batch) < limit or (per_page > 0 and len(items) >= per_page):
                break
        return items[:per_page] if per_page > 0 else items

    async def mkdir(self, rel_path: str) -> None:
        norm = normalize_rel_path(rel_path)
        if norm == "/":
            return
        cur = ""
        for seg in norm.strip("/").split("/"):
            cur = f"{cur}/{seg}"
            remote = self._remote_path(cur)
            try:
                if self._auth_mode == "cookie":
                    bdstoken = await self._ensure_bdstoken()
                    await self._call(
                        "POST",
                        "/api/create",
                        params={"a": "commit", "bdstoken": bdstoken, "web": "1"},
                        data={"path": remote, "isdir": "1", "block_list": "[]", "rtype": "0"},
                    )
                else:
                    await self._call(
                        "POST",
                        "/rest/2.0/xpan/file",
                        params={"method": "create"},
                        data={"path": remote, "size": "0", "isdir": "1", "rtype": "0"},
                    )
            except HTTPException as exc:
                if "errno=-8" not in str(exc.detail):
                    raise

    async def _filemanager(self, opera: str, filelist: list[Any]) -> None:
        encoded = json.dumps(filelist, ensure_ascii=False)
        if self._auth_mode == "cookie":
            bdstoken = await self._ensure_bdstoken()
            await self._call(
                "POST",
                "/api/filemanager",
                params={"opera": opera, "async": "0", "onnest": "fail", "bdstoken": bdstoken, "web": "1"},
                data={"filelist": encoded},
            )
            return
        await self._call(
            "POST",
            "/rest/2.0/xpan/file",
            params={"method": "filemanager", "opera": opera},
            data={"async": "0", "filelist": encoded, "ondup": "newcopy"},
        )

    async def rename(self, rel_path: str, new_name: str) -> None:
        remote = self._remote_path(rel_path)
        await self._filemanager("rename", [{"path": remote, "newname": new_name}])

    async def move(self, src_dir: str, dst_dir: str, names: list[str]) -> list[str]:
        if not names:
            return []
        dest_remote = self._remote_path(dst_dir)
        filelist = [
            {"path": self._remote_path(join_rel(src_dir, n)), "dest": dest_remote, "newname": n}
            for n in names
        ]
        await self._filemanager("move", filelist)
        return []

    async def copy(self, src_dir: str, dst_dir: str, names: list[str]) -> None:
        if not names:
            return
        dest_remote = self._remote_path(dst_dir)
        filelist = [
            {"path": self._remote_path(join_rel(src_dir, n)), "dest": dest_remote, "newname": n}
            for n in names
        ]
        await self._filemanager("copy", filelist)

    async def remove(self, parent_dir: str, names: list[str]) -> None:
        if not names:
            return
        paths = [self._remote_path(join_rel(parent_dir, n)) for n in names]
        await self._filemanager("delete", paths)

    async def capacity(self) -> CapacityInfo:
        try:
            d = await self._call("GET", "/api/quota", params={"checkfree": "1", "checkexpire": "1"})
            return compute_capacity(d.get("total") or 0, d.get("used") or 0)
        except HTTPException as e:
            return CapacityInfo(available=False, error=str(e.detail))
        except Exception as e:
            return CapacityInfo(available=False, error=str(e))

    def parse_share(self, url: str) -> tuple[str, str]:
        raw = (url or "").strip()
        m = re.search(r"pan\.baidu\.com/s/1([0-9a-zA-Z_-]+)", raw, re.I)
        if not m:
            m = re.search(r"pan\.baidu\.com/share/init\?[^\s]*surl=([0-9a-zA-Z_-]+)", raw, re.I)
        if not m:
            m = re.search(r"pan\.baidu\.com/s/([0-9a-zA-Z_-]+)", raw, re.I)
        if not m:
            raise HTTPException(400, "不是有效的百度网盘分享链接")
        surl = m.group(1)
        pwd = ""
        mm = re.search(r"[?&]pwd=([0-9a-zA-Z]{4})", raw, re.I)
        if mm:
            pwd = mm.group(1)
        return surl, pwd

    async def save_share(self, url: str, pwd: str, dst_dir: str) -> tuple[bool, str]:
        if self._auth_mode != "cookie":
            raise HTTPException(501, "百度网盘分享转存请使用「网页 Cookie」认证模式（含 BDUSS 与 STOKEN）")
        surl, link_pwd = self.parse_share(url)
        passcode = (pwd or link_pwd or "").strip()
        cookie_str = self._cookie_string()
        extra_cookie = ""

        # Step 1: Verify passcode if provided
        if passcode:
            v = await self._call(
                "POST",
                "/share/verify",
                params={"surl": surl, "web": "1", "clienttype": "0"},
                data={"pwd": passcode, "vcode": "", "vcode_str": ""},
                extra_headers={"Referer": f"https://pan.baidu.com/share/init?surl={surl}"},
            )
            randsk = str(v.get("randsk") or "")
            if randsk:
                extra_cookie = f"; BDCLND={randsk}"

        share_headers = {
            "Cookie": f"{cookie_str}{extra_cookie}",
            "Referer": f"https://pan.baidu.com/s/1{surl}",
        }

        # Step 2: List root items in the share to obtain shareid, uk, and fs_id list
        listing = await self._call(
            "GET",
            "/share/list",
            params={"web": "1", "shorturl": surl, "root": "1", "page": "1", "num": "200"},
            extra_headers=share_headers,
        )
        rows = listing.get("list") or []
        shareid = str(listing.get("share_id") or listing.get("shareid") or "")
        uk = str(listing.get("uk") or "")
        if not rows or not shareid or not uk:
            raise HTTPException(400, "百度网盘分享链接已失效、内容为空或提取码错误")

        fsids = [int(row["fs_id"]) for row in rows if row.get("fs_id") is not None]
        if not fsids:
            raise HTTPException(400, "百度网盘分享中未解析到可转存文件")

        # Step 3: Ensure target directory exists and execute transfer
        await self.mkdir(dst_dir)
        bdstoken = await self._ensure_bdstoken()
        remote_dst = self._remote_path(dst_dir)
        await self._call(
            "POST",
            "/share/transfer",
            params={
                "shareid": shareid,
                "from": uk,
                "ondup": "newcopy",
                "async": "1",
                "bdstoken": bdstoken,
                "web": "1",
            },
            data={"fsidlist": json.dumps(fsids), "path": remote_dst},
            extra_headers=share_headers,
        )
        return True, ""
