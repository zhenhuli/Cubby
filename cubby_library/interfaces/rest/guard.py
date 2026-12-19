"""请求来源防护中间件：Host 白名单（防 DNS rebinding）与跨站写请求校验（docs/03 §6.1）。"""

from __future__ import annotations

import ipaddress
from typing import Any
from urllib.parse import urlsplit

from starlette.responses import JSONResponse

from cubby_library.errors import CubbyError

_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_SAFE_FETCH_SITES = frozenset({"same-origin", "none"})


def _parse_host_header(value: str) -> tuple[str, int | None] | None:
    """解析 Host 头为 (hostname, port)；格式非法返回 None。"""
    text = value.strip().lower()
    if not text or any(char in text for char in " /\\@?#"):
        return None
    if text.startswith("["):
        end = text.find("]")
        if end <= 1:
            return None
        hostname = text[1:end]
        rest = text[end + 1 :]
        if rest and not rest.startswith(":"):
            return None
        port_text = rest[1:] if rest else ""
    else:
        if text.count(":") > 1:
            return None
        hostname, _sep, port_text = text.partition(":")
    hostname = hostname.rstrip(".")
    if not hostname:
        return None
    if not port_text:
        return hostname, None
    if not port_text.isdigit():
        return None
    port = int(port_text)
    if not 1 <= port <= 65535:
        return None
    return hostname, port


def _is_ip_literal(hostname: str) -> bool:
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        return False
    return True


def host_allowed(host_header: str, allowed_hostnames: frozenset[str]) -> bool:
    """Host 必须是 IP 字面量（含回环与局域网 IP）、localhost 或配置的 public_host。"""
    parsed = _parse_host_header(host_header)
    if parsed is None:
        return False
    hostname = parsed[0]
    return hostname == "localhost" or _is_ip_literal(hostname) or hostname in allowed_hostnames


def allowed_hostnames_for(public_host: str | None) -> frozenset[str]:
    """从 server.public_host 提取允许的域名（支持裸域名、host:port 与带协议 URL）。"""
    if public_host is None:
        return frozenset()
    text = public_host.strip()
    if not text:
        return frozenset()
    candidate = text if "://" in text else f"//{text}"
    try:
        hostname = urlsplit(candidate).hostname
    except ValueError:
        return frozenset()
    if not hostname:
        return frozenset()
    return frozenset({hostname.lower().rstrip(".")})


def _origin_matches_host(origin: str, host_header: str) -> bool:
    """Origin（scheme://host[:port]）与请求 Host 是否为同源。"""
    text = origin.strip().lower()
    if not text or text == "null":
        return False
    try:
        parts = urlsplit(text)
        origin_port = parts.port
    except ValueError:
        return False
    parsed_host = _parse_host_header(host_header)
    if parts.scheme not in {"http", "https"} or parts.hostname is None or parsed_host is None:
        return False
    if parts.hostname.rstrip(".") != parsed_host[0]:
        return False
    host_port = parsed_host[1]
    if origin_port is not None and host_port is not None:
        return origin_port == host_port
    if origin_port is not None:
        return origin_port in (80, 443)
    if host_port is not None:
        return host_port in (80, 443)
    return True


def _header_map(scope: dict[str, Any]) -> dict[str, str]:
    headers: dict[str, str] = {}
    for raw_key, raw_value in scope.get("headers", []):
        key = bytes(raw_key).decode("latin1").lower()
        if key not in headers:
            headers[key] = bytes(raw_value).decode("latin1")
    return headers


async def _reject(scope: dict[str, Any], receive: Any, send: Any, error: CubbyError) -> None:
    response = JSONResponse(error.to_dict(), status_code=error.status)
    await response(scope, receive, send)


def _host_error() -> CubbyError:
    return CubbyError(
        "FORBIDDEN",
        "请求的 Host 不被允许",
        hint="使用本机回环地址、局域网 IP 或已配置的 public_host 访问",
        details={"reason": "host_not_allowed"},
    )


def _cross_site_error() -> CubbyError:
    return CubbyError("FORBIDDEN", "跨站写请求被拒绝", hint="从 Cubby 页面内发起操作", details={"reason": "cross_site"})


class RequestGuardMiddleware:
    """纯 ASGI 中间件：先校验 Host 白名单，再校验写请求是否跨站。"""

    def __init__(self, app: Any, *, allowed_hostnames: frozenset[str] = frozenset()) -> None:
        self.app = app
        self.allowed_hostnames = allowed_hostnames

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = _header_map(scope)
        host = headers.get("host", "")
        if not host_allowed(host, self.allowed_hostnames):
            await _reject(scope, receive, send, _host_error())
            return
        method = str(scope.get("method", "GET")).upper()
        if method in _UNSAFE_METHODS:
            origin = headers.get("origin")
            if origin is not None:
                if not _origin_matches_host(origin, host):
                    await _reject(scope, receive, send, _cross_site_error())
                    return
            else:
                site = headers.get("sec-fetch-site", "").strip().lower()
                if site and site not in _SAFE_FETCH_SITES:
                    await _reject(scope, receive, send, _cross_site_error())
                    return
        await self.app(scope, receive, send)
