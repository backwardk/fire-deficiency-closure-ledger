from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import ssl
import time
from typing import Any
from urllib import error, request
from urllib.parse import urlparse


LOCAL_AI_ADAPTERS = {
    "openai_compatible": {"label": "OpenAI兼容HTTP", "available": True},
    "generic_json": {"label": "通用JSON HTTP", "available": True},
    "windows_pipe": {"label": "Windows命名管道（预留）", "available": False},
    "command_line": {"label": "本机命令行（预留）", "available": False},
}

DEFAULT_LOCAL_AI_CONFIG = {
    "enabled": False,
    "adapter": "openai_compatible",
    "endpoint": "",
    "model": "",
    "auth_type": "none",
    "token_env_var": "MISSING_SUMMARY_LOCAL_AI_TOKEN",
    "api_key_header": "X-API-Key",
    "timeout_seconds": 10,
    "verify_tls": True,
}


class LocalAIError(ValueError):
    pass


class _NoRedirect(request.HTTPRedirectHandler):
    """内网AI测试不跟随重定向，避免配置地址把请求转到公网或其他主机。"""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise error.HTTPError(req.full_url, code, "本地AI接口不允许重定向。", headers, fp)


def clean_local_ai_config(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise LocalAIError("本地AI配置无效。")
    clean = dict(DEFAULT_LOCAL_AI_CONFIG)
    clean["enabled"] = bool(value.get("enabled", False))
    clean["adapter"] = str(value.get("adapter") or clean["adapter"]).strip()
    clean["endpoint"] = str(value.get("endpoint") or "").strip()[:1000]
    clean["model"] = str(value.get("model") or "").strip()[:200]
    clean["auth_type"] = str(value.get("auth_type") or "none").strip()
    clean["token_env_var"] = str(value.get("token_env_var") or clean["token_env_var"]).strip()[:100]
    clean["api_key_header"] = str(value.get("api_key_header") or clean["api_key_header"]).strip()[:100]
    clean["verify_tls"] = bool(value.get("verify_tls", True))
    try:
        clean["timeout_seconds"] = max(1, min(30, int(value.get("timeout_seconds", 10))))
    except (TypeError, ValueError) as exc:
        raise LocalAIError("连接超时必须是1至30秒的整数。") from exc

    adapter = LOCAL_AI_ADAPTERS.get(clean["adapter"])
    if not adapter:
        raise LocalAIError("本地AI接入类型无效。")
    if clean["auth_type"] not in {"none", "bearer", "api_key"}:
        raise LocalAIError("本地AI认证方式无效。")
    if clean["auth_type"] != "none" and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,99}", clean["token_env_var"]):
        raise LocalAIError("令牌环境变量名称无效。")
    if clean["auth_type"] == "api_key" and not re.fullmatch(r"[A-Za-z0-9-]{1,100}", clean["api_key_header"]):
        raise LocalAIError("API Key请求头名称无效。")
    if clean["enabled"]:
        if not adapter["available"]:
            raise LocalAIError("该接入类型目前仅预留，不能启用。")
        _validate_endpoint_syntax(clean["endpoint"])
        if clean["adapter"] == "openai_compatible" and not clean["model"]:
            raise LocalAIError("OpenAI兼容接口必须填写模型名称。")
    elif clean["endpoint"]:
        _validate_endpoint_syntax(clean["endpoint"])
    return clean


def _validate_endpoint_syntax(endpoint: str) -> None:
    parsed = urlparse(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise LocalAIError("接口地址必须是完整的HTTP或HTTPS地址。")
    if parsed.username or parsed.password or parsed.fragment:
        raise LocalAIError("接口地址不能包含账号、密码或片段。")
    try:
        port = parsed.port
    except ValueError as exc:
        raise LocalAIError("接口端口无效。") from exc
    if port is not None and not 1 <= port <= 65535:
        raise LocalAIError("接口端口无效。")


def validate_private_ai_target(endpoint: str) -> None:
    """连接前解析目标，限制为回环或私有网段，防止误接公网AI。"""
    _validate_endpoint_syntax(endpoint)
    parsed = urlparse(endpoint)
    try:
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError as exc:
        raise LocalAIError(f"无法解析本地AI地址：{exc}") from exc
    checked: set[str] = set()
    for info in addresses:
        raw = str(info[4][0]).split("%", 1)[0]
        if raw in checked:
            continue
        checked.add(raw)
        try:
            address = ipaddress.ip_address(raw)
        except ValueError as exc:
            raise LocalAIError("本地AI地址解析结果无效。") from exc
        if address.is_link_local or address.is_multicast or address.is_unspecified or address.is_reserved:
            raise LocalAIError("本地AI地址不能使用链路本地、多播、未指定或保留地址。")
        if not (address.is_loopback or address.is_private):
            raise LocalAIError("本地AI接口只允许连接127.0.0.1或公司私有网段。")
    if not checked:
        raise LocalAIError("本地AI地址没有可用的解析结果。")


def local_ai_public_config(config: dict[str, Any]) -> dict[str, Any]:
    clean = clean_local_ai_config(config)
    token_name = clean["token_env_var"] if clean["auth_type"] != "none" else ""
    return {
        **clean,
        "token_available": bool(token_name and os.environ.get(token_name)),
        "adapters": [{"value": key, **item} for key, item in LOCAL_AI_ADAPTERS.items()],
    }


def _response_text(payload: Any) -> str:
    if isinstance(payload, dict):
        choices = payload.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            message = choices[0].get("message")
            if isinstance(message, dict) and message.get("content") is not None:
                return str(message["content"])
            if choices[0].get("text") is not None:
                return str(choices[0]["text"])
        for key in ("text", "content", "result", "output", "message"):
            value = payload.get(key)
            if isinstance(value, str):
                return value
    if isinstance(payload, str):
        return payload
    return json.dumps(payload, ensure_ascii=False)


def test_local_ai_connection(config: dict[str, Any], *, app_version: str) -> dict[str, Any]:
    clean = clean_local_ai_config(config)
    if not clean["enabled"]:
        raise LocalAIError("请先启用并保存本地AI接口。")
    validate_private_ai_target(clean["endpoint"])

    if clean["adapter"] == "openai_compatible":
        payload = {
            "model": clean["model"],
            "messages": [
                {"role": "system", "content": "这是消防缺失台账的连接测试。不得读取、保存或推测任何业务数据。"},
                {"role": "user", "content": "仅回复 OK"},
            ],
            "temperature": 0,
        }
    else:
        payload = {
            "task": "connection_test",
            "input": "仅回复 OK",
            "response_format": "text",
            "client": "消防缺失闭环台账",
            "client_version": app_version,
        }

    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "User-Agent": f"MissingSummary/{app_version}",
    }
    if clean["auth_type"] != "none":
        token = os.environ.get(clean["token_env_var"], "")
        if not token:
            raise LocalAIError(f"环境变量 {clean['token_env_var']} 未设置，无法测试认证。")
        if clean["auth_type"] == "bearer":
            headers["Authorization"] = f"Bearer {token}"
        else:
            headers[clean["api_key_header"]] = token

    context = None if clean["verify_tls"] else ssl._create_unverified_context()
    opener = request.build_opener(_NoRedirect(), request.HTTPSHandler(context=context))
    req = request.Request(clean["endpoint"], data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers=headers, method="POST")
    started = time.perf_counter()
    try:
        with opener.open(req, timeout=clean["timeout_seconds"]) as response:
            body = response.read(1024 * 1024 + 1)
            status = int(response.status)
    except error.HTTPError as exc:
        raise LocalAIError(f"本地AI接口返回HTTP {exc.code}。") from exc
    except (error.URLError, TimeoutError, OSError) as exc:
        raise LocalAIError(f"本地AI接口连接失败：{exc}") from exc
    if len(body) > 1024 * 1024:
        raise LocalAIError("本地AI接口响应超过1 MB限制。")
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LocalAIError("本地AI接口未返回UTF-8 JSON。") from exc
    text = _response_text(parsed).strip()
    return {
        "ok": True,
        "adapter": clean["adapter"],
        "status": status,
        "latency_ms": round((time.perf_counter() - started) * 1000),
        "response_preview": text[:300] or "（响应中没有可显示文本）",
        "business_data_sent": False,
    }