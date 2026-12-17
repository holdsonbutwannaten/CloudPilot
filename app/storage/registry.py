"""Driver catalog, schema definitions, secret masking, and factory for CloudPilot native storages."""
from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from fastapi import HTTPException

from .base import BaseDriver, DriverSpec, FieldOption, FieldSpec
from .drivers.aliyun import AliyunOpenDriver
from .drivers.baidu import BaiduNetdiskDriver
from .drivers.quark import QuarkDriver

DRIVER_SPECS: tuple[DriverSpec, ...] = (
    DriverSpec(
        id="quark",
        label="夸克网盘",
        category="china",
        category_label="网盘驱动",
        description="原生直连夸克接口，支持容量统计、文件管理、AI 整理及分集优选自动转存",
        default_mount="/夸克网盘",
        tone="violet",
        icon_text="夸",
        pansou_type="quark",
        supports_capacity=True,
        supports_share_transfer=True,
        supports_ai_episode_transfer=True,
        fields=(
            FieldSpec(
                name="cookie",
                label="Cookie",
                type="text",
                required=True,
                secret=True,
                placeholder="粘贴浏览器 pan.quark.cn 的完整 Cookie（含 __pus / __puus）",
                help="登录 pan.quark.cn 后在开发者工具 Network 面板复制任意请求的 Cookie 请求头。",
            ),
            FieldSpec(
                name="root_folder_id",
                label="根文件夹 ID",
                type="string",
                default="0",
                placeholder="0",
                help="默认为 0（网盘根目录），也可填子目录 fid 仅挂载该目录。",
            ),
        ),
    ),
    DriverSpec(
        id="baidu",
        label="百度网盘",
        category="china",
        category_label="网盘驱动",
        description="支持网页 Cookie 与开放平台令牌，支持容量统计、文件管理、AI 整理及分享转存",
        default_mount="/百度网盘",
        tone="sky",
        icon_text="百",
        pansou_type="baidu",
        supports_capacity=True,
        supports_share_transfer=True,
        fields=(
            FieldSpec(
                name="auth_mode",
                label="认证方式",
                type="select",
                default="cookie",
                options=(
                    FieldOption("网页 Cookie（推荐，支持分享转存与文件管理）", "cookie"),
                    FieldOption("开放平台令牌（OpenAPI）", "open_token"),
                ),
            ),
            FieldSpec(
                name="cookie",
                label="Cookie",
                type="text",
                required=True,
                secret=True,
                placeholder="粘贴 pan.baidu.com 完整 Cookie（需含 BDUSS 与 STOKEN）",
                help="登录 pan.baidu.com 后在开发者工具 Network 面板复制 Cookie（确保包含 BDUSS 和 STOKEN）。",
                show_when={"auth_mode": "cookie"},
            ),
            FieldSpec(
                name="access_token",
                label="Access Token",
                type="password",
                secret=True,
                placeholder="开放平台 access_token（可留空由 Refresh Token 自动续期）",
                show_when={"auth_mode": "open_token"},
            ),
            FieldSpec(
                name="refresh_token",
                label="Refresh Token",
                type="text",
                secret=True,
                placeholder="用于自动刷新 access_token",
                show_when={"auth_mode": "open_token"},
            ),
            FieldSpec(
                name="client_id",
                label="AppKey / Client ID",
                type="string",
                default="",
                show_when={"auth_mode": "open_token"},
            ),
            FieldSpec(
                name="client_secret",
                label="SecretKey / Client Secret",
                type="password",
                secret=True,
                default="",
                show_when={"auth_mode": "open_token"},
            ),
            FieldSpec(
                name="root_folder_path",
                label="根文件夹路径",
                type="string",
                default="/",
                placeholder="/",
                help="默认为 /（网盘根目录）。",
            ),
        ),
    ),
    DriverSpec(
        id="aliyun",
        label="阿里云盘",
        category="china",
        category_label="网盘驱动",
        description="支持网页端 Refresh Token 与 OpenAPI，支持资源库/备份盘、容量统计、文件管理及分享转存",
        default_mount="/阿里云盘",
        tone="indigo",
        icon_text="阿",
        pansou_type="aliyun",
        supports_capacity=True,
        supports_share_transfer=True,
        origin_fields=("oauth_token_url",),
        fields=(
            FieldSpec(
                name="auth_mode",
                label="认证方式",
                type="select",
                default="web_token",
                options=(
                    FieldOption("网页端 Refresh Token（推荐，支持分享转存）", "web_token"),
                    FieldOption("开放平台 OpenAPI", "open_api"),
                ),
            ),
            FieldSpec(
                name="refresh_token",
                label="Refresh Token",
                type="text",
                secret=True,
                placeholder="粘贴阿里云盘 refresh_token",
                help="网页端模式可在 alipan.com 控制台 Application → Local Storage → token 中找到 refresh_token。",
            ),
            FieldSpec(
                name="access_token",
                label="Access Token（可选）",
                type="password",
                secret=True,
                placeholder="已有短期 access_token 可直接填写",
            ),
            FieldSpec(
                name="drive_type",
                label="云盘空间",
                type="select",
                default="resource",
                options=(
                    FieldOption("资源库（推荐影视存储）", "resource"),
                    FieldOption("备份盘", "backup"),
                ),
            ),
            FieldSpec(
                name="root_folder_id",
                label="根文件夹 ID",
                type="string",
                default="root",
                placeholder="root",
                help="默认为 root（根目录），也可填子目录的 file_id。",
            ),
            FieldSpec(
                name="oauth_token_url",
                label="OAuth 令牌链接（可选）",
                type="string",
                default="",
                placeholder="留空走官方接口，或填自建令牌刷新服务 URL",
                show_when={"auth_mode": "open_api"},
            ),
            FieldSpec(
                name="client_id",
                label="Client ID（自建应用可选）",
                type="string",
                default="",
                show_when={"auth_mode": "open_api"},
            ),
            FieldSpec(
                name="client_secret",
                label="Client Secret（自建应用可选）",
                type="password",
                secret=True,
                default="",
                show_when={"auth_mode": "open_api"},
            ),
        ),
    ),
)

DRIVER_SPEC_MAP: dict[str, DriverSpec] = {spec.id: spec for spec in DRIVER_SPECS}

DRIVER_CLASSES: dict[str, type[BaseDriver]] = {
    "quark": QuarkDriver,
    "baidu": BaiduNetdiskDriver,
    "aliyun": AliyunOpenDriver,
}


def get_driver_spec(driver_id: str) -> DriverSpec:
    spec = DRIVER_SPEC_MAP.get(driver_id)
    if spec is None:
        raise HTTPException(422, f"不支持的网盘驱动：{driver_id}")
    return spec


def _origin_signature(spec: DriverSpec, addition: dict[str, Any]) -> tuple[str, ...]:
    sig: list[str] = []
    for key in spec.origin_fields:
        raw = str(addition.get(key) or "").strip()
        if key in ("url", "endpoint", "oauth_token_url") and raw:
            parts = urlsplit(raw)
            sig.append(f"{parts.scheme.lower()}://{parts.netloc.lower()}")
        else:
            sig.append(raw.lower())
    return tuple(sig)


def merge_addition(
    driver_id: str,
    incoming: dict[str, Any] | None,
    saved_addition: dict[str, Any] | None = None,
    *,
    saved_driver: str | None = None,
    require_fields: bool = True,
) -> dict[str, Any]:
    """Validate and merge driver-specific `addition`, preserving omitted secrets safely."""
    spec = get_driver_spec(driver_id)
    raw = dict(incoming or {})
    prev = dict(saved_addition or {}) if saved_driver == driver_id else {}
    same_origin = bool(prev) and (
        not spec.origin_fields or _origin_signature(spec, {**prev, **raw}) == _origin_signature(spec, prev)
    )

    merged: dict[str, Any] = {}
    for field in spec.fields:
        if field.secret:
            if field.name not in raw or raw[field.name] is None:
                if same_origin and field.name in prev:
                    merged[field.name] = prev[field.name]
                else:
                    merged[field.name] = field.default
            else:
                val = raw[field.name]
                merged[field.name] = val.strip() if isinstance(val, str) else val
        else:
            val = raw.get(field.name, prev.get(field.name, field.default))
            if val is None:
                val = field.default
            if field.type == "bool":
                merged[field.name] = bool(val)
            elif field.type == "number":
                try:
                    merged[field.name] = int(val)
                except (TypeError, ValueError):
                    merged[field.name] = int(field.default or 0)
            elif isinstance(val, str):
                merged[field.name] = val.strip()
            else:
                merged[field.name] = val

    if require_fields:
        for field in spec.fields:
            if not field.required:
                continue
            if field.show_when:
                if not all(merged.get(k) == v for k, v in field.show_when.items()):
                    continue
            val = merged.get(field.name)
            if val is None or (isinstance(val, str) and not val.strip()):
                raise HTTPException(422, f"{spec.label} 缺少必填项：{field.label}")
        # Additional auth check for drivers where either refresh_token or access_token is required
        if driver_id == "aliyun" and not (merged.get("refresh_token") or merged.get("access_token")):
            raise HTTPException(422, "阿里云盘需要填写 Refresh Token 或 Access Token")
        if driver_id == "baidu" and merged.get("auth_mode") == "open_token":
            if not merged.get("access_token") and not (
                merged.get("refresh_token") and merged.get("client_id") and merged.get("client_secret")
            ):
                raise HTTPException(422, "百度网盘开放平台模式需填写 Access Token，或填写 Refresh Token + AppKey + SecretKey")
    return merged


def mask_addition(driver_id: str, addition: dict[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
    """Return sanitized addition (secret values omitted) plus list of secret field names that are currently set."""
    spec = DRIVER_SPEC_MAP.get(driver_id)
    raw = dict(addition or {})
    if spec is None:
        return {}, []
    public: dict[str, Any] = {}
    secrets_set: list[str] = []
    for field in spec.fields:
        val = raw.get(field.name, field.default)
        if field.secret:
            if isinstance(val, str) and val.strip():
                secrets_set.append(field.name)
        else:
            public[field.name] = val
    return public, secrets_set


def instantiate_driver(
    driver_id: str,
    addition: dict[str, Any],
    *,
    mount_id: str = "",
    cache_ttl: int = 30,
) -> BaseDriver:
    cls = DRIVER_CLASSES.get(driver_id)
    if cls is None:
        raise HTTPException(422, f"不支持的网盘驱动：{driver_id}")
    return cls(addition, mount_id=mount_id, cache_ttl=cache_ttl)
