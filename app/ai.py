"""Configuration and model requests for CloudPilot AI subscriptions."""

import asyncio
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from time import perf_counter
from typing import Any, Literal, NoReturn, TypeVar
from urllib.parse import urlsplit
from uuid import uuid4
import weakref

import httpx
from pydantic import BaseModel, ConfigDict, Field, PydanticUserError, SecretStr, StrictBool


_LOG = logging.getLogger(__name__)
CONFIG_KEY = "ai_subscription_config"
Protocol = Literal["openai_chat", "openai_responses", "anthropic", "gemini"]

_PROVIDERS = (
    ("openai", "OpenAI", "openai_chat", "https://api.openai.com/v1"),
    ("openai_responses", "OpenAI (Responses)", "openai_responses", "https://api.openai.com/v1"),
    ("claude", "Claude", "anthropic", "https://api.anthropic.com/v1"),
    ("gemini", "Gemini", "gemini", "https://generativelanguage.googleapis.com/v1beta"),
    ("grok", "Grok", "openai_responses", "https://api.x.ai/v1"),
    ("mistral", "Mistral", "openai_chat", "https://api.mistral.ai/v1"),
    ("deepseek", "DeepSeek", "openai_chat", "https://api.deepseek.com/chat/completions"),
    ("qwen", "千问", "openai_chat", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
    ("doubao", "豆包", "openai_chat", "https://ark.cn-beijing.volces.com/api/v3"),
    ("kimi", "Kimi", "openai_chat", "https://api.moonshot.cn/v1"),
    ("glm", "智谱 GLM", "openai_chat", "https://open.bigmodel.cn/api/paas/v4"),
    ("minimax", "MiniMax", "openai_chat", "https://api.minimax.cn/v1"),
    ("hunyuan", "腾讯混元", "openai_chat", "https://tokenhub.tencentmaas.com/v1"),
    ("qianfan", "百度千帆", "openai_chat", "https://qianfan.baidubce.com/v2"),
    ("stepfun", "阶跃星辰", "openai_chat", "https://api.stepfun.com/v1"),
    ("mimo", "小米 MiMo", "openai_chat", "https://api.xiaomimimo.com/v1"),
    ("openrouter", "OpenRouter", "openai_chat", "https://openrouter.ai/api/v1"),
    ("siliconflow", "硅基流动", "openai_chat", "https://api.siliconflow.cn/v1"),
    ("ollama", "Ollama", "openai_chat", "http://127.0.0.1:11434/v1"),
    ("lmstudio", "LM Studio", "openai_chat", "http://127.0.0.1:1234/v1"),
)
_PATH_SUFFIXES = {
    "openai_chat": b"/chat/completions",
    "openai_responses": b"/responses",
    "anthropic": b"/messages",
}
_ENDPOINT_SUFFIXES = (*_PATH_SUFFIXES.values(), b":generateContent")
_GEMINI_MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]*")
_VERSION_SUFFIX = re.compile(rb"/v[0-9]+(?:[a-z]+[0-9]*)?$")
_JSON_FENCE = re.compile(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n```", re.IGNORECASE | re.DOTALL)
_DASHSCOPE_HOSTS = frozenset({
    "dashscope.aliyuncs.com",
    "dashscope-intl.aliyuncs.com",
    "dashscope-us.aliyuncs.com",
    "cn-hongkong.dashscope.aliyuncs.com",
})
_DASHSCOPE_WORKSPACE_HOST = re.compile(
    r"llm-[a-z0-9]+\."
    r"(?:cn-beijing|cn-hongkong|ap-southeast-1|ap-northeast-1|eu-central-1|us-east-1)"
    r"\.maas\.aliyuncs\.com"
)
# These hybrid models support disabling thinking for non-streaming Chat Completions.
_DASHSCOPE_HYBRID_MODELS = frozenset({
    "qwen-plus",
    "qwen-plus-latest",
    "qwen-flash",
    "qwen3-8b",
    "qwen3-14b",
    "qwen3-32b",
    "qwen3-30b-a3b",
    "qwen3-235b-a22b",
    "qwen3.5-27b",
    "qwen3.5-35b-a3b",
    "qwen3.5-122b-a10b",
    "qwen3.5-397b-a17b",
    "qwen3.5-flash",
    "qwen3.5-flash-2026-02-23",
    "qwen3.5-plus",
    "qwen3.5-plus-2026-02-15",
    "qwen3.5-plus-2026-04-20",
    "qwen3.6-35b-a3b",
    "qwen3.6-flash",
    "qwen3.6-flash-2026-04-16",
    "qwen3.6-plus",
    "qwen3.6-plus-2026-04-02",
    "qwen3.8-27b",
})
_ORIG_ASYNC_CLIENT = httpx.AsyncClient
_REQUEST_TIMEOUT = 60.0
_GLOBAL_CONCURRENCY = 6
_LOOP_LIMITS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = weakref.WeakKeyDictionary()
_HTTP_POOLS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = weakref.WeakKeyDictionary()
_MODEL_LIST_TIMEOUT = 15.0
_MAX_MODEL_LIST_BYTES = 4 * 1024 * 1024
_MAX_MODEL_LIST_PAGES = 20
_MAX_RESPONSE_BYTES = 1024 * 1024
_MAX_ERROR_SNIPPET_BYTES = 2048
_UNAVAILABLE = "AI 服务暂不可用"
_INVALID_REPLY = "AI 服务返回无效结果"
_Result = TypeVar("_Result", bound=BaseModel)


class ModelConnectionInput(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    id: str | None = None
    protocol: Protocol
    base_url: str
    api_key: SecretStr | None = None


class ProfileInput(ModelConnectionInput):
    name: str
    provider: str
    model: str


class ConfigInput(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    profiles: list[ProfileInput]
    primary_id: str | None = None
    fallback_ids: list[str] = Field(default_factory=list)


class AIUnavailable(Exception):
    """A provider failure with a message safe to display to the user."""


class AITimeout(AIUnavailable):
    """The provider did not finish within the request budget."""


class AIResponseError(AIUnavailable):
    """The provider replied, but the result could not be used."""


class AINonRetryableError(AIUnavailable):
    """A non-transient client/auth/billing error that retrying will not fix."""


@dataclass(frozen=True)
class _Profile:
    id: str
    name: str
    provider: str
    protocol: Protocol
    base_url: httpx.URL
    model: str
    endpoint: httpx.URL
    api_key: SecretStr


def _required(value: str, label: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError(f"{label}不能为空")
    return value


def _base_url(value: str) -> httpx.URL:
    value = value.strip()
    if not any(c.isspace() or ord(c) < 32 or ord(c) == 127 or c in "\\?#" for c in value):
        try:
            parts = urlsplit(value)
            if (
                parts.scheme in ("http", "https")
                and parts.hostname
                and "@" not in parts.netloc
                and parts.port != 0
            ):
                url = httpx.URL(value)
                if url.is_absolute_url:
                    return url
        except (ValueError, httpx.InvalidURL):
            pass
    raise ValueError("Base URL 必须是无凭据、查询参数或片段的 HTTP(S) 地址")


def _endpoint(base_url: httpx.URL, protocol: Protocol, model: str) -> httpx.URL:
    path = base_url.raw_path.rstrip(b"/")
    if protocol == "gemini":
        model_name = model.removeprefix("models/")
        if not _GEMINI_MODEL.fullmatch(model_name):
            raise ValueError("Gemini 模型 ID 无效")
        suffix = f"/models/{model_name}:generateContent".encode("ascii")
        version_path = b"/v1beta"
    else:
        suffix = _PATH_SUFFIXES[protocol]
        version_path = b"/v1"

    if path.endswith(suffix):
        return base_url
    if path.endswith(_ENDPOINT_SUFFIXES):
        raise ValueError("Base URL 中的完整端点与协议或模型不匹配")
    if protocol == "gemini" and path.endswith(b"/models"):
        suffix = suffix.removeprefix(b"/models")
    if protocol == "anthropic" and not _VERSION_SUFFIX.search(path):
        path += version_path
    return base_url.copy_with(raw_path=(path or version_path) + suffix)


def _origin(url: httpx.URL) -> tuple[str, bytes, int | None]:
    return url.scheme, url.raw_host, url.port


def _connection_key(
    connection: ModelConnectionInput, base_url: httpx.URL, saved: _Profile | None
) -> SecretStr:
    key = "" if connection.api_key is None else connection.api_key.get_secret_value().strip()
    if saved is not None and "api_key" not in connection.model_fields_set:
        key = saved.api_key.get_secret_value()
        if key and (
            saved.protocol != connection.protocol or _origin(saved.base_url) != _origin(base_url)
        ):
            raise ValueError("更改服务地址或协议时，请重新输入或清空 API Key")
    if any(not "!" <= char <= "~" for char in key):
        raise ValueError("API Key 包含无效字符")
    return SecretStr(key)


def _prepare_profile(
    profile: ProfileInput, previous: dict[str, _Profile] | None = None
) -> _Profile:
    profile_id = uuid4().hex if profile.id is None else _required(profile.id, "模型配置 ID")
    name = _required(profile.name, "配置名称")
    provider = _required(profile.provider, "服务商")
    model = _required(profile.model, "模型 ID")
    base_url = _base_url(profile.base_url)
    endpoint = _endpoint(base_url, profile.protocol, model)
    saved = previous.get(profile_id) if previous and profile.id is not None else None
    key = _connection_key(profile, base_url, saved)
    return _Profile(profile_id, name, provider, profile.protocol, base_url, model, endpoint, key)


def _stored_profiles(raw: dict | None) -> dict[str, _Profile]:
    items = (raw or {}).get("profiles")
    profiles: dict[str, _Profile] = {}
    if isinstance(items, list):
        for item in items:
            try:
                profile = ProfileInput.model_validate(item)
                if profile.id is not None:
                    stored = _prepare_profile(profile)
                    profiles.setdefault(stored.id, stored)
            except ValueError:
                continue
    return profiles


def _stored_route(
    raw: dict | None, profiles: dict[str, _Profile]
) -> tuple[str | None, list[str]]:
    raw = raw or {}
    primary = raw.get("primary_id")
    if not isinstance(primary, str) or primary not in profiles:
        primary = None
    fallbacks = []
    seen = {primary}
    items = raw.get("fallback_ids")
    if isinstance(items, list):
        for item in items:
            if isinstance(item, str) and item in profiles and item not in seen:
                fallbacks.append(item)
                seen.add(item)
    return primary, fallbacks


def _profile_fields(profile: _Profile) -> dict[str, str]:
    return {
        "id": profile.id,
        "name": profile.name,
        "provider": profile.provider,
        "protocol": profile.protocol,
        "base_url": str(profile.base_url),
        "model": profile.model,
    }


def public_config(raw: dict | None) -> dict:
    """Return provider presets and the settings fields safe for the client."""
    profiles = _stored_profiles(raw)
    primary, fallbacks = _stored_route(raw, profiles)
    return {
        "providers": [
            {"id": provider_id, "label": label, "protocol": protocol, "base_url": base_url}
            for provider_id, label, protocol, base_url in _PROVIDERS
        ],
        "profiles": [
            _profile_fields(profile) | {"api_key_set": bool(profile.api_key.get_secret_value())}
            for profile in profiles.values()
        ],
        "primary_id": primary,
        "fallback_ids": fallbacks,
    }


def merge_config(body: ConfigInput, previous: dict | None) -> dict:
    """Build the replacement settings value for the caller to persist."""
    saved = _stored_profiles(previous)
    profiles: dict[str, _Profile] = {}
    for item in body.profiles:
        profile = _prepare_profile(item, saved)
        if profile.id in profiles:
            raise ValueError("模型配置 ID 重复")
        profiles[profile.id] = profile

    primary = body.primary_id.strip() if body.primary_id is not None else None
    fallbacks = [item.strip() for item in body.fallback_ids]
    ordered_ids = fallbacks if primary is None else [primary, *fallbacks]
    if any(item not in profiles for item in ordered_ids):
        raise ValueError("主模型或备用模型不存在")
    if len(set(ordered_ids)) != len(ordered_ids):
        raise ValueError("主模型和备用模型不能重复")

    return {
        "profiles": [
            _profile_fields(profile) | {"api_key": profile.api_key.get_secret_value()}
            for profile in profiles.values()
        ],
        "primary_id": primary,
        "fallback_ids": fallbacks,
    }


def _is_dashscope_chat(url: httpx.URL) -> bool:
    return (
        url.scheme == "https"
        and url.port in (None, 443)
        and url.raw_path.rstrip(b"/") == b"/compatible-mode/v1/chat/completions"
        and (
            url.host in _DASHSCOPE_HOSTS
            or _DASHSCOPE_WORKSPACE_HOST.fullmatch(url.host) is not None
        )
    )


def _provider_headers(protocol: Protocol, key: SecretStr) -> dict[str, str]:
    headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
    value = key.get_secret_value()
    if protocol == "gemini":
        if value:
            headers["x-goog-api-key"] = value
    elif protocol == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
        if value:
            headers["x-api-key"] = value
    elif value:
        headers["Authorization"] = f"Bearer {value}"
    return headers


async def _read_provider_json(response: httpx.Response, max_bytes: int) -> dict:
    if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
        raise ValueError
    content = bytearray()
    async for chunk in response.aiter_bytes():
        if len(content) + len(chunk) > max_bytes:
            raise ValueError
        content.extend(chunk)
    data = json.loads(content)
    if not isinstance(data, dict):
        raise ValueError
    return data


def _model_list_endpoint(base_url: httpx.URL, protocol: Protocol) -> httpx.URL:
    path = base_url.raw_path.rstrip(b"/")
    if path.endswith(_ENDPOINT_SUFFIXES):
        if protocol == "gemini":
            parent, separator, model = path.rpartition(b"/models/")
            if separator and model.endswith(b":generateContent"):
                return base_url.copy_with(raw_path=parent + b"/models")
        else:
            suffix = _PATH_SUFFIXES[protocol]
            if path.endswith(suffix):
                return base_url.copy_with(raw_path=path.removesuffix(suffix) + b"/models")
        raise ValueError("Base URL 中的完整端点与协议不匹配")
    if path.endswith(b"/models"):
        return base_url.copy_with(raw_path=path)
    if protocol == "anthropic" and not _VERSION_SUFFIX.search(path):
        path += b"/v1"
    path = path or (b"/v1beta" if protocol == "gemini" else b"/v1")
    return base_url.copy_with(raw_path=path + b"/models")


def _model_list_page(protocol: Protocol, data: dict) -> tuple[set[str], dict[str, str]]:
    if data.get("error") is not None:
        raise ValueError
    gemini = protocol == "gemini"
    rows = data.get("models", []) if gemini else data.get("data")
    if not isinstance(rows, list):
        raise ValueError

    models = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        model = row.get("name" if gemini else "id")
        if not isinstance(model, str) or not model.strip():
            continue
        model = model.strip()
        if gemini:
            methods = row.get("supportedGenerationMethods")
            model = model.removeprefix("models/")
            if not _GEMINI_MODEL.fullmatch(model) or (
                isinstance(methods, list) and "generateContent" not in methods
            ):
                continue
        models.add(model)

    params = {}
    if gemini and data.get("nextPageToken"):
        params["pageToken"] = _required(data["nextPageToken"], "pageToken")
    elif protocol == "anthropic" and data.get("has_more") is True:
        params["after_id"] = _required(data["last_id"], "after_id")
    return models, params


async def list_models(connection: ModelConnectionInput, previous: dict | None) -> list[str]:
    """Read available model IDs without creating or updating a profile."""
    base_url = _base_url(connection.base_url)
    endpoint = _model_list_endpoint(base_url, connection.protocol)
    saved = _stored_profiles(previous).get(connection.id.strip()) if connection.id else None
    key = _connection_key(connection, base_url, saved)
    headers = _provider_headers(connection.protocol, key)
    models: set[str] = set()
    cursor: dict[str, str] = {}
    seen_cursors: set[str] = set()
    try:
        async with (
            asyncio.timeout(_MODEL_LIST_TIMEOUT),
            httpx.AsyncClient(
                follow_redirects=False,
                trust_env=False,
                timeout=httpx.Timeout(_MODEL_LIST_TIMEOUT, connect=5.0),
            ) as client,
        ):
            for _ in range(_MAX_MODEL_LIST_PAGES):
                async with client.stream("GET", endpoint, headers=headers, params=cursor) as response:
                    if response.status_code in (401, 403):
                        raise AIUnavailable("API Key 无效或无权读取模型列表")
                    if response.status_code in (404, 405, 501):
                        raise AIUnavailable("此服务未提供模型列表")
                    if response.status_code == 429:
                        raise AIUnavailable("AI 服务请求频率受限")
                    if not response.is_success:
                        raise AIUnavailable("获取模型列表失败")
                    page = await _read_provider_json(response, _MAX_MODEL_LIST_BYTES)
                ids, cursor = _model_list_page(connection.protocol, page)
                models.update(ids)
                if not cursor:
                    models.discard(key.get_secret_value())
                    return sorted(models)
                token = next(iter(cursor.values()))
                if token in seen_cursors:
                    raise ValueError
                seen_cursors.add(token)
            raise ValueError
    except (TimeoutError, httpx.TimeoutException):
        message = "获取模型列表超时"
    except (httpx.RequestError, httpx.InvalidURL):
        message = "无法连接模型列表接口"
    except (AttributeError, KeyError, RecursionError, TypeError, ValueError):
        message = "服务返回的模型列表无效"
    raise AIUnavailable(message)


def _request_data(
    profile: _Profile, instructions: str, user_text: str
) -> tuple[dict[str, str], dict[str, Any]]:
    headers = _provider_headers(profile.protocol, profile.api_key)
    user = {"role": "user", "content": user_text}

    if profile.protocol == "gemini":
        return headers, {
            "systemInstruction": {"parts": [{"text": instructions}]},
            "contents": [{"role": "user", "parts": [{"text": user_text}]}],
        }

    if profile.protocol == "anthropic":
        return headers, {
            "model": profile.model,
            "max_tokens": 4096,
            "system": instructions,
            "messages": [user],
        }

    messages = [{"role": "system", "content": instructions}, user]
    if profile.protocol == "openai_responses":
        return headers, {"model": profile.model, "input": messages, "store": False}
    body = {"model": profile.model, "messages": messages}
    if profile.model in _DASHSCOPE_HYBRID_MODELS and _is_dashscope_chat(profile.endpoint):
        body["enable_thinking"] = False
    return headers, body


def _text_blocks(blocks: list[dict], kind: str | None = None) -> str:
    if not isinstance(blocks, list):
        raise ValueError
    return "".join(
        block["text"]
        for block in blocks
        if block.get("type") == kind
        and not block.get("thought")
        and isinstance(block.get("text"), str)
    )


def _response_text(protocol: Protocol, data: dict) -> str:
    if data.get("error") is not None:
        raise ValueError

    if protocol == "openai_chat":
        choice = data["choices"][0]
        message = choice["message"]
        if choice.get("finish_reason") not in (None, "stop") or message.get("refusal"):
            raise ValueError
        content = message.get("content")
        if content is None:
            return ""
        text = content if isinstance(content, str) else _text_blocks(content, "text")
    elif protocol == "openai_responses":
        if data.get("status") not in (None, "completed"):
            raise ValueError
        text = "".join(
            _text_blocks(item["content"], "output_text")
            for item in data["output"]
            if item.get("type") == "message" and item.get("phase") != "commentary"
        )
    elif protocol == "anthropic":
        if data.get("stop_reason") not in (None, "end_turn", "stop_sequence"):
            raise ValueError
        text = _text_blocks(data["content"], "text")
    else:
        candidate = data["candidates"][0]
        if candidate.get("finishReason") not in (None, "STOP"):
            raise ValueError
        text = _text_blocks(candidate["content"]["parts"])

    return text


def _sanitize_snippet(raw: bytes, secret: str) -> str:
    text = raw.decode("utf-8", errors="replace")
    if secret:
        text = text.replace(secret, "[REDACTED]")
    try:
        parsed = json.loads(text)
    except Exception:
        parsed = None
    if isinstance(parsed, dict):
        err = parsed.get("error")
        if isinstance(err, dict):
            parts = [str(err.get(k)) for k in ("type", "code", "message") if err.get(k)]
            if parts:
                text = " | ".join(parts)
        elif isinstance(err, str) and err:
            text = err
        elif isinstance(parsed.get("message"), str) and parsed["message"]:
            text = parsed["message"]
    if secret:
        text = text.replace(secret, "[REDACTED]")
    return " ".join(text.split())[:180]


async def _read_error_snippet(response: httpx.Response, secret: str) -> str:
    buf = bytearray()
    try:
        async for chunk in response.aiter_bytes():
            buf.extend(chunk[: _MAX_ERROR_SNIPPET_BYTES - len(buf)])
            if len(buf) >= _MAX_ERROR_SNIPPET_BYTES:
                break
    except Exception:
        return ""
    return _sanitize_snippet(bytes(buf), secret)


def _pooled_http_client() -> httpx.AsyncClient | None:
    if httpx.AsyncClient is not _ORIG_ASYNC_CLIENT:
        return None
    loop = asyncio.get_running_loop()
    client = _HTTP_POOLS.get(loop)
    if client is None or client.is_closed:
        client = _ORIG_ASYNC_CLIENT(
            follow_redirects=False,
            trust_env=False,
            limits=httpx.Limits(max_connections=24, max_keepalive_connections=16, keepalive_expiry=30.0),
        )
        _HTTP_POOLS[loop] = client
    return client


async def _request_text(profile: _Profile, instructions: str, user_text: str, timeout: float = _REQUEST_TIMEOUT) -> str:
    headers, body = _request_data(profile, instructions, user_text)
    start = perf_counter()
    secret = profile.api_key.get_secret_value()
    host = profile.endpoint.host
    req_timeout = httpx.Timeout(timeout, connect=10.0)
    pooled = _pooled_http_client()
    try:
        async with asyncio.timeout(timeout):
            if pooled is not None:
                async with pooled.stream(
                    "POST", profile.endpoint, headers=headers, json=body, timeout=req_timeout,
                ) as response:
                    data = await _handle_provider_response(response, profile, host, start, secret)
            else:
                async with (
                    httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=req_timeout) as client,
                    client.stream("POST", profile.endpoint, headers=headers, json=body) as response,
                ):
                    data = await _handle_provider_response(response, profile, host, start, secret)
        return _response_text(profile.protocol, data)
    except (TimeoutError, httpx.TimeoutException) as exc:
        _LOG.warning(
            "AI timeout: profile=%s model=%s host=%s timeout=%.1fs elapsed=%.2fs exc=%s",
            profile.name, profile.model, host, timeout, perf_counter() - start, type(exc).__name__,
        )
        raise AITimeout("AI 服务请求超时") from None
    except (httpx.RequestError, httpx.InvalidURL) as exc:
        _LOG.warning(
            "AI transport error: profile=%s model=%s host=%s elapsed=%.2fs exc=%s",
            profile.name, profile.model, host, perf_counter() - start, type(exc).__name__,
        )
        message = "AI 服务请求失败"
    except (AttributeError, IndexError, KeyError, RecursionError, TypeError, ValueError) as exc:
        _LOG.warning(
            "AI envelope invalid: profile=%s model=%s host=%s elapsed=%.2fs exc=%s",
            profile.name, profile.model, host, perf_counter() - start, type(exc).__name__,
        )
        raise AIResponseError(_INVALID_REPLY) from None
    # Upstream exceptions can contain response text, headers, or the request URL.
    raise AIUnavailable(message) from None


async def _handle_provider_response(
    response: httpx.Response, profile: _Profile, host: str, start: float, secret: str,
) -> dict:
    if response.status_code == 429:
        snippet = await _read_error_snippet(response, secret)
        _LOG.warning(
            "AI rate limited: profile=%s model=%s host=%s status=429 elapsed=%.2fs detail=%s",
            profile.name, profile.model, host, perf_counter() - start, snippet or "-",
        )
        raise AIUnavailable("AI 服务请求频率受限")
    if not response.is_success:
        snippet = await _read_error_snippet(response, secret)
        _LOG.warning(
            "AI HTTP error: profile=%s model=%s host=%s status=%d elapsed=%.2fs detail=%s",
            profile.name, profile.model, host, response.status_code, perf_counter() - start, snippet or "-",
        )
        if response.status_code in (400, 401, 402, 403, 404):
            raise AINonRetryableError("AI 服务请求失败")
        raise AIUnavailable("AI 服务请求失败")
    return await _read_provider_json(response, _MAX_RESPONSE_BYTES)


def _reject_non_json_number(_: str) -> NoReturn:
    raise ValueError


async def _request_json(
    profile: _Profile, instructions: str, user_text: str, schema: type[_Result], timeout: float = _REQUEST_TIMEOUT
) -> _Result:
    text = (await _request_text(profile, instructions, user_text, timeout)).strip()
    if not text:
        # Some gateways occasionally return a successful completion with no answer.
        _LOG.warning("AI returned empty content, retrying once: profile=%s model=%s", profile.name, profile.model)
        text = (await _request_text(profile, instructions, user_text, timeout)).strip()
        if not text:
            _LOG.warning("AI returned empty content after retry: profile=%s model=%s", profile.name, profile.model)
            raise AIResponseError("AI 模型重试后仍未返回内容")
    # Some Chat Completions models prefix the answer with a separate reasoning block.
    if text.startswith("<think>"):
        reasoning, closing_tag, answer = text.removeprefix("<think>").partition("</think>")
        if closing_tag and "<think>" not in reasoning:
            text = answer.lstrip()
    fenced = _JSON_FENCE.fullmatch(text)
    if fenced:
        text = fenced[1]
    try:
        # Check JSON syntax before using Pydantic's JSON-mode validation.
        json.loads(text, parse_constant=_reject_non_json_number)
        return schema.model_validate_json(text)
    except (RecursionError, TypeError, ValueError) as exc:
        _LOG.warning(
            "AI JSON/schema invalid: profile=%s model=%s schema=%s chars=%d exc=%s",
            profile.name, profile.model, schema.__name__, len(text), type(exc).__name__,
        )
    raise AIResponseError(_INVALID_REPLY)


class _ProbeResponse(BaseModel):
    ok: StrictBool


async def test_profile(profile: ProfileInput, previous: dict | None) -> dict:
    """Probe JSON generation on the selected profile."""
    target = _prepare_profile(profile, _stored_profiles(previous))
    start = perf_counter()
    result = await _request_json(
        target,
        'Reply with only the JSON object {"ok":true}.',
        "CloudPilot connection test.",
        _ProbeResponse,
    )
    if not result.ok:
        raise AIUnavailable(_INVALID_REPLY)
    return {"ok": True, "latency_ms": round((perf_counter() - start) * 1000, 1)}


def _ai_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _LOOP_LIMITS.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(_GLOBAL_CONCURRENCY)
        _LOOP_LIMITS[loop] = sem
    return sem


class AIClient:
    """Use a snapshot of the configured primary and fallback models."""

    def __init__(self, raw: dict | None):
        profiles = _stored_profiles(raw)
        primary, fallbacks = _stored_route(raw, profiles)
        route = fallbacks if primary is None else [primary, *fallbacks]
        self._route = tuple(profiles[item] for item in route)

    @property
    def configured(self) -> bool:
        return bool(self._route)

    async def generate(
        self,
        prompt: str,
        payload: dict,
        schema: type[_Result],
        *,
        validate: Callable[[_Result], None] | None = None,
        deadline: float | None = None,
        request_timeout: float = _REQUEST_TIMEOUT,
        include_schema: bool = True,
        retries: int = 0,
    ) -> _Result:
        """Return the first reply that passes schema and optional semantic validation."""
        if not self._route:
            raise AIUnavailable(_UNAVAILABLE)

        try:
            schema_text = json.dumps(schema.model_json_schema(), ensure_ascii=False)
            user_text = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        except (PydanticUserError, RecursionError, TypeError, ValueError):
            user_text = None
        if user_text is None:
            raise AIUnavailable(_UNAVAILABLE)
        instructions = f"{prompt}\n\nReturn only JSON matching this JSON Schema:\n{schema_text}" if include_schema else prompt

        failure: AIUnavailable | None = None
        loop = asyncio.get_running_loop()
        sem = _ai_semaphore()
        for attempt in range(max(0, retries) + 1):
            transient = False
            for index, profile in enumerate(self._route):
                attempt_deadline = deadline
                if deadline is not None:
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        break
                    backups = len(self._route) - index - 1
                    attempt_deadline -= min(remaining / 2, backups * 2.5)
                try:
                    async with asyncio.timeout_at(attempt_deadline):
                        async with sem:
                            effective_timeout = request_timeout
                            if attempt_deadline is not None:
                                slot_remaining = attempt_deadline - loop.time()
                                if slot_remaining <= 0:
                                    raise TimeoutError
                                effective_timeout = min(request_timeout, max(0.05, slot_remaining))
                            result = await _request_json(profile, instructions, user_text, schema, effective_timeout)
                    if validate is not None:
                        validate(result)
                    return result
                except TimeoutError:
                    transient = True
                    if failure is None:
                        failure = AITimeout("AI 服务请求超时")
                except AIResponseError as exc:
                    if failure is None:
                        failure = AIResponseError(str(exc))
                except AINonRetryableError as exc:
                    if failure is None:
                        failure = AIUnavailable(str(exc))
                except AIUnavailable as exc:
                    transient = True
                    if failure is None:
                        failure = type(exc)(str(exc))
                except ValueError:
                    _LOG.warning(
                        "AI semantic validation failed: profile=%s model=%s schema=%s",
                        profile.name, profile.model, schema.__name__,
                    )
                    if failure is None:
                        failure = AIResponseError(_INVALID_REPLY)
            if attempt >= retries or not transient:
                break
            if deadline is not None:
                remaining = deadline - loop.time()
                if remaining <= 1.5:
                    break
                delay = min(1.5 * (2 ** attempt), remaining / 3)
            else:
                delay = min(1.5 * (2 ** attempt), 4.0)
            _LOG.info(
                "AI transient failure (%s), retrying attempt %d/%d in %.1fs",
                failure, attempt + 2, retries + 1, delay,
            )
            await asyncio.sleep(delay)
        raise (failure or AIUnavailable(_UNAVAILABLE)) from None
