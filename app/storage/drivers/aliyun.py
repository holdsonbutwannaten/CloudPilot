"""Native Aliyundrive (阿里云盘) driver — OpenAPI & Web Refresh Token modes with file ops, capacity, and share transfer."""
from __future__ import annotations

import asyncio
import re
import time
from typing import Any

import httpx
from fastapi import HTTPException

from ..base import CapacityInfo, FileItem, IdBasedDriver, compute_capacity

_OPEN_BASE = "https://openapi.alipan.com"
_WEB_API_BASE = "https://api.alipan.com"
_WEB_AUTH_BASE = "https://auth.aliyundrive.com"


class AliyunOpenDriver(IdBasedDriver):
    driver_id = "aliyun"
    root_id_key = "root_folder_id"
    default_root_id = "root"

    def __init__(self, config: dict[str, Any], *, mount_id: str = "", cache_ttl: int = 30) -> None:
        super().__init__(config, mount_id=mount_id, cache_ttl=cache_ttl)
        self._access_token: str = str(self.cfg("access_token") or "")
        self._expires_at: float = 0.0
        self._drive_id: str = ""
        self._lock = asyncio.Lock()

    @property
    def _auth_mode(self) -> str:
        return str(self.cfg("auth_mode", "open_api") or "open_api")

    async def _ensure_token(self, force: bool = False) -> str:
        if not force and self._access_token and (self._expires_at == 0 or time.monotonic() < self._expires_at - 60):
            return self._access_token
        async with self._lock:
            if not force and self._access_token and (self._expires_at == 0 or time.monotonic() < self._expires_at - 60):
                return self._access_token
            refresh_token = str(self.cfg("refresh_token"))
            if not refresh_token:
                if self._access_token:
                    return self._access_token
                raise HTTPException(503, "尚未配置阿里云盘 Refresh Token 或 Access Token")

            if self._auth_mode == "web_token":
                token_url = f"{_WEB_AUTH_BASE}/v2/account/token"
                payload: dict[str, Any] = {"grant_type": "refresh_token", "refresh_token": refresh_token}
            else:
                token_url = str(self.cfg("oauth_token_url") or f"{_OPEN_BASE}/oauth/access_token")
                payload = {"grant_type": "refresh_token", "refresh_token": refresh_token}
                client_id = str(self.cfg("client_id"))
                client_secret = str(self.cfg("client_secret"))
                if client_id:
                    payload["client_id"] = client_id
                if client_secret:
                    payload["client_secret"] = client_secret

            try:
                async with httpx.AsyncClient(timeout=25) as c:
                    r = await c.post(token_url, json=payload)
            except httpx.HTTPError as e:
                raise HTTPException(502, f"阿里云盘刷新令牌失败：{e}")
            try:
                d = r.json()
            except Exception:
                raise HTTPException(502, f"阿里云盘令牌服务返回非 JSON（HTTP {r.status_code}）")
            tok = d.get("access_token")
            if not tok:
                raise HTTPException(502, f"阿里云盘刷新令牌失败：{d.get('message') or d.get('error_description') or r.status_code}")
            self._access_token = str(tok)
            if self._auth_mode == "web_token":
                drive_type = str(self.cfg("drive_type", "resource") or "resource")
                if drive_type == "backup":
                    self._drive_id = str(d.get("default_drive_id") or self._drive_id)
                else:
                    self._drive_id = str(d.get("resource_drive_id") or d.get("default_drive_id") or self._drive_id)
            expires_in = int(d.get("expires_in") or 7200)
            self._expires_at = time.monotonic() + expires_in
            return self._access_token

    async def _call(
        self,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        base: str | None = None,
        extra_headers: dict[str, str] | None = None,
        retry: bool = True,
    ) -> dict[str, Any]:
        tok = await self._ensure_token()
        api_base = base or (_WEB_API_BASE if self._auth_mode == "web_token" else _OPEN_BASE)
        headers = {
            "Authorization": f"Bearer {tok}",
            "Content-Type": "application/json",
            "Referer": "https://www.alipan.com/",
            "Origin": "https://www.alipan.com",
        }
        if extra_headers:
            headers.update(extra_headers)
        try:
            async with httpx.AsyncClient(timeout=35) as c:
                r = await c.post(f"{api_base}{path}", headers=headers, json=body or {})
        except httpx.HTTPError as e:
            raise HTTPException(502, f"阿里云盘请求失败：{e}")
        if r.status_code == 401 and retry and self.cfg("refresh_token"):
            await self._ensure_token(force=True)
            return await self._call(path, body, base=base, extra_headers=extra_headers, retry=False)
        if r.status_code == 204 or not r.content:
            return {}
        try:
            d = r.json()
        except Exception:
            raise HTTPException(502, f"阿里云盘返回非 JSON（HTTP {r.status_code}）")
        if r.status_code >= 400 or d.get("code"):
            raise HTTPException(502, f"阿里云盘接口错误：{d.get('message') or d.get('code') or r.status_code}")
        return d

    async def _ensure_drive_id(self) -> str:
        if self._drive_id:
            return self._drive_id
        drive_type = str(self.cfg("drive_type", "resource") or "resource")
        if self._auth_mode == "web_token":
            d = await self._call("/v2/user/get", {})
            if drive_type == "backup":
                self._drive_id = str(d.get("backup_drive_id") or d.get("default_drive_id") or "")
            else:
                self._drive_id = str(d.get("resource_drive_id") or d.get("default_drive_id") or "")
        else:
            d = await self._call("/adrive/v1.0/user/getDriveInfo")
            if drive_type == "backup":
                self._drive_id = str(d.get("backup_drive_id") or d.get("default_drive_id") or "")
            else:
                self._drive_id = str(d.get("resource_drive_id") or d.get("default_drive_id") or "")
        if not self._drive_id:
            raise HTTPException(502, "阿里云盘未返回有效的 drive_id")
        return self._drive_id

    async def list_by_id(self, folder_id: str) -> list[FileItem]:
        drive_id = await self._ensure_drive_id()
        out: list[FileItem] = []
        marker = ""
        endpoint = "/adrive/v3/file/list" if self._auth_mode == "web_token" else "/adrive/v1.0/openFile/list"
        while True:
            body: dict[str, Any] = {
                "drive_id": drive_id,
                "parent_file_id": folder_id or "root",
                "limit": 100,
            }
            if marker:
                body["marker"] = marker
            d = await self._call(endpoint, body)
            for row in d.get("items") or []:
                name = str(row.get("name") or "")
                fid = str(row.get("file_id") or "")
                if not name or not fid:
                    continue
                out.append(
                    FileItem(
                        name=name,
                        is_dir=row.get("type") == "folder",
                        size=int(row.get("size") or 0),
                        modified=row.get("updated_at") or row.get("created_at"),
                        file_id=fid,
                    )
                )
            marker = str(d.get("next_marker") or "")
            if not marker:
                break
        return out

    async def mkdir_by_id(self, parent_id: str, name: str) -> str:
        drive_id = await self._ensure_drive_id()
        endpoint = "/adrive/v2/file/createWithFolders" if self._auth_mode == "web_token" else "/adrive/v1.0/openFile/create"
        d = await self._call(
            endpoint,
            {
                "drive_id": drive_id,
                "parent_file_id": parent_id or "root",
                "name": name,
                "type": "folder",
                "check_name_mode": "refuse",
            },
        )
        return str(d.get("file_id") or "")

    async def rename_by_id(self, file_id: str, new_name: str, *, is_dir: bool = False) -> None:
        drive_id = await self._ensure_drive_id()
        endpoint = "/v3/file/update" if self._auth_mode == "web_token" else "/adrive/v1.0/openFile/update"
        await self._call(endpoint, {"drive_id": drive_id, "file_id": file_id, "name": new_name})

    async def move_by_id(self, file_ids: list[str], to_parent_id: str) -> list[str]:
        drive_id = await self._ensure_drive_id()
        endpoint = "/v2/file/move" if self._auth_mode == "web_token" else "/adrive/v1.0/openFile/move"
        for fid in file_ids:
            await self._call(
                endpoint,
                {
                    "drive_id": drive_id,
                    "file_id": fid,
                    "to_parent_file_id": to_parent_id or "root",
                    "check_name_mode": "auto_rename",
                },
            )
        return []

    async def copy(self, src_dir: str, dst_dir: str, names: list[str]) -> None:
        drive_id = await self._ensure_drive_id()
        src_id = await self.resolve_dir_id(src_dir, create=False)
        dst_id = await self.resolve_dir_id(dst_dir, create=True)
        items = {it.name: it for it in await self.list_by_id(src_id)}
        endpoint = "/v2/file/copy" if self._auth_mode == "web_token" else "/adrive/v1.0/openFile/copy"
        for name in names:
            it = items.get(name)
            if not it:
                raise HTTPException(404, f"文件不存在：{name}")
            await self._call(
                endpoint,
                {
                    "drive_id": drive_id,
                    "file_id": it.file_id,
                    "to_parent_file_id": dst_id,
                    "auto_rename": True,
                },
            )

    async def remove_by_id(self, file_ids: list[str]) -> None:
        drive_id = await self._ensure_drive_id()
        endpoint = "/v2/recyclebin/trash" if self._auth_mode == "web_token" else "/adrive/v1.0/openFile/trash"
        for fid in file_ids:
            await self._call(endpoint, {"drive_id": drive_id, "file_id": fid})

    async def capacity(self) -> CapacityInfo:
        try:
            if self._auth_mode == "web_token":
                d = await self._call("/v2/databox/get_personal_info", {})
            else:
                d = await self._call("/adrive/v1.0/user/getSpaceInfo")
            info = d.get("personal_space_info") or d
            return compute_capacity(info.get("total_size") or 0, info.get("used_size") or 0)
        except HTTPException as e:
            return CapacityInfo(available=False, error=str(e.detail))
        except Exception as e:
            return CapacityInfo(available=False, error=str(e))

    def parse_share(self, url: str) -> tuple[str, str]:
        raw = (url or "").strip()
        m = re.search(r"(?:aliyundrive\.com|alipan\.com)/s/([0-9a-zA-Z]+)", raw, re.I)
        if not m:
            raise HTTPException(400, "不是有效的阿里云盘分享链接")
        pwd = ""
        mm = re.search(r"[?&](?:pwd|password|share_pwd)=([0-9a-zA-Z]{4})", raw, re.I)
        if mm:
            pwd = mm.group(1)
        return m.group(1), pwd

    async def save_share(self, url: str, pwd: str, dst_dir: str) -> tuple[bool, str]:
        share_id, link_pwd = self.parse_share(url)
        share_pwd = (pwd or link_pwd or "").strip()
        pub_headers = {
            "Content-Type": "application/json",
            "Referer": "https://www.alipan.com/",
            "Origin": "https://www.alipan.com",
        }
        try:
            async with httpx.AsyncClient(timeout=30, headers=pub_headers) as c:
                tr = await c.post(
                    f"{_WEB_API_BASE}/v2/share_link/get_share_token",
                    json={"share_id": share_id, "share_pwd": share_pwd},
                )
                td = tr.json()
        except Exception as e:
            raise HTTPException(502, f"阿里云盘获取分享令牌失败：{e}")
        share_token = str(td.get("share_token") or "")
        if not share_token:
            raise HTTPException(400, f"阿里云盘分享链接无效或提取码错误：{td.get('message') or ''}".rstrip("："))

        try:
            async with httpx.AsyncClient(
                timeout=30,
                headers={**pub_headers, "x-share-token": share_token},
            ) as c:
                lr = await c.post(
                    f"{_WEB_API_BASE}/adrive/v2/file/list_by_share",
                    json={"share_id": share_id, "parent_file_id": "root", "limit": 100},
                )
                ld = lr.json()
        except Exception as e:
            raise HTTPException(502, f"阿里云盘读取分享目录失败：{e}")
        rows = ld.get("items") or []
        if not rows:
            raise HTTPException(400, "阿里云盘分享内容为空")

        drive_id = await self._ensure_drive_id()
        target_id = await self.resolve_dir_id(dst_dir, create=True)
        requests_payload = [
            {
                "id": str(idx),
                "method": "POST",
                "url": "/file/copy",
                "headers": {"Content-Type": "application/json", "x-share-token": share_token},
                "body": {
                    "file_id": str(row["file_id"]),
                    "share_id": share_id,
                    "to_drive_id": drive_id,
                    "to_parent_file_id": target_id,
                    "auto_rename": True,
                },
            }
            for idx, row in enumerate(rows)
            if row.get("file_id")
        ]
        if not requests_payload:
            raise HTTPException(400, "分享中无可转存文件")
        batch_res = await self._call(
            "/adrive/v2/batch",
            {"requests": requests_payload, "resource": "file"},
            base=_WEB_API_BASE,
            extra_headers={"x-share-token": share_token},
        )
        responses = batch_res.get("responses") or []
        failed = [resp for resp in responses if int(resp.get("status") or 0) >= 400]
        if failed and len(failed) == len(responses):
            err_body = failed[0].get("body") or {}
            raise HTTPException(
                502,
                f"阿里云盘转存失败：{err_body.get('message') or failed[0].get('status')}（如使用 OpenAPI 令牌，请切换「网页端 Refresh Token」模式以支持分享转存）",
            )
        return True, ""
