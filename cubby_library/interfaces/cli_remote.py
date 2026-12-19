"""CLI 远程子命令：MCP 客户端、cubby upload 与 cubby download（docs/04 §3）。"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cubby_library import __version__
from cubby_library.auth.tokens import TokenService
from cubby_library.config import load_config
from cubby_library.errors import CubbyError
from cubby_library.runtime import resolve_home
from cubby_library.storage.object_keys import mime_for_extension
from cubby_library.validation.common import field_error, raise_invalid

_SUFFIX_MIMES = {"jpeg": "image/jpeg", "jpg": "image/jpeg"}
_MEDIA_MIMES = {
    "image": "image/",
    "video": "video/",
    "audio": "audio/",
}


def _error_from_dict(data: dict[str, Any]) -> CubbyError:
    raw_error = data.get("error")
    error: dict[str, Any] = raw_error if isinstance(raw_error, dict) else data
    details = error.get("details")
    return CubbyError(
        str(error.get("code", "INTERNAL_ERROR")),
        str(error.get("message", "请求失败")),
        hint=str(error.get("hint", "")),
        details=details if isinstance(details, dict) else None,
    )


def _error_from_body(raw: bytes, status: int) -> CubbyError:
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        parsed = None
    if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
        return _error_from_dict(parsed)
    code = {401: "UNAUTHORIZED", 403: "FORBIDDEN", 404: "NOT_FOUND", 413: "PAYLOAD_TOO_LARGE"}.get(
        status, "INTERNAL_ERROR"
    )
    text = raw.decode("utf-8", errors="replace").strip()[:200]
    return CubbyError(code, f"请求失败（HTTP {status}）：{text or '无响应内容'}")


class McpClient:
    """最小 MCP streamable-http JSON-RPC 客户端（仅标准库）。"""

    def __init__(self, server: str, token: str | None = None, timeout: float = 120.0) -> None:
        self.server = _normalize_server_url(server).rstrip("/")
        self.url = self.server if self.server.endswith("/mcp") else f"{self.server}/mcp"
        self.token = token
        self.timeout = timeout
        self._next_id = 1
        self._initialized = False

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(self.url, data=data, headers=self._headers(), method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raise _error_from_body(exc.read(), exc.code) from exc
        except (urllib.error.URLError, OSError) as exc:
            raise CubbyError(
                "RUNTIME_UNAVAILABLE",
                "无法连接 Cubby 服务",
                hint=f"确认服务已启动且地址正确：{self.server}",
            ) from exc
        except http.client.HTTPException as exc:
            raise CubbyError(
                "RUNTIME_UNAVAILABLE",
                "服务端响应异常或连接中断",
                hint="检查服务状态与网络后重试",
            ) from exc
        if not raw.strip():
            return {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CubbyError("INTERNAL_ERROR", "服务端响应不是合法 JSON", hint="检查服务版本") from exc
        return parsed if isinstance(parsed, dict) else {}

    def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        message_id = self._next_id
        self._next_id += 1
        response = self._post({"jsonrpc": "2.0", "id": message_id, "method": method, "params": params})
        if isinstance(response.get("error"), dict):
            error = response["error"]
            raise CubbyError("INTERNAL_ERROR", str(error.get("message", "MCP 协议错误")))
        result = response.get("result")
        return result if isinstance(result, dict) else {}

    def initialize(self) -> None:
        if self._initialized:
            return
        self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "cubby-cli", "version": __version__},
            },
        )
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._initialized = True

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.initialize()
        result = self._rpc("tools/call", {"name": name, "arguments": arguments})
        is_error = bool(result.get("isError"))
        payload = result.get("structuredContent")
        if not isinstance(payload, dict):
            payload = _payload_from_content(result)
        if is_error:
            raise _error_from_dict(payload)
        return payload


def _payload_from_content(result: dict[str, Any]) -> dict[str, Any]:
    content = result.get("content")
    if isinstance(content, list) and content:
        first = content[0]
        if isinstance(first, dict) and isinstance(first.get("text"), str):
            try:
                parsed = json.loads(first["text"])
            except json.JSONDecodeError:
                return {"text": first["text"]}
            if isinstance(parsed, dict):
                return parsed
    return {}


def _local_host_token(home: Path) -> str | None:
    """本机调用默认复用内置「本机」主人令牌；数据库尚未初始化时返回 None。"""
    db_path = home / "data" / "library.db"
    if not db_path.is_file():
        return None
    try:
        record = TokenService(db_path).get_host_token()
    except CubbyError:
        return None
    return record.secret if record is not None else None


def _normalize_server_url(server: str) -> str:
    text = str(server).strip()
    if not text:
        raise CubbyError("INVALID_ARGUMENT", "服务地址不能为空", hint="形如 http://192.168.1.50:8765")
    if "://" not in text:
        text = f"http://{text}"
    try:
        parts = urlsplit(text)
        _ = parts.port
    except ValueError as exc:
        raise CubbyError("INVALID_ARGUMENT", "服务地址无效", hint="形如 http://192.168.1.50:8765") from exc
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise CubbyError("INVALID_ARGUMENT", "服务地址无效", hint="形如 http://192.168.1.50:8765")
    return text


def _local_server_url(host: str, port: int) -> str:
    """本机默认连接地址：通配监听回退 127.0.0.1，其余沿用配置监听地址，IPv6 加方括号。"""
    target = host.strip()
    if target in {"", "0.0.0.0", "::"}:
        target = "127.0.0.1"
    elif ":" in target and not target.startswith("["):
        target = f"[{target}]"
    return f"http://{target}:{port}"


def _resolve_server(args: Any) -> tuple[str, str | None]:
    explicit = getattr(args, "server", None)
    token = getattr(args, "token", None)
    if explicit:
        return _normalize_server_url(str(explicit)), token
    home = resolve_home(getattr(args, "home", None))
    try:
        config = load_config(home)
    except CubbyError:
        config = None
    host = config.server.host if config is not None else "127.0.0.1"
    port = config.server.port if config is not None else 8765
    if token is None:
        token = _local_host_token(home)
    return _local_server_url(host, port), token


def _mime_for_path(path: Path) -> str:
    suffix = path.suffix.lower().lstrip(".")
    if suffix in _SUFFIX_MIMES:
        return _SUFFIX_MIMES[suffix]
    return mime_for_extension(suffix)


def _media_type_of_mime(mime: str) -> str:
    if mime.startswith("image/"):
        return "image"
    if mime.startswith("video/"):
        return "video"
    return "audio"


def _sha256_of_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise CubbyError("INVALID_ARGUMENT", "无法读取输入文件", hint=f"检查文件路径：{path}") from exc
    return digest.hexdigest()


def _http_connection(url: str, timeout: float = 120.0) -> tuple[http.client.HTTPConnection, str]:
    parts = urlsplit(url)
    connection_type = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    connection = connection_type(parts.hostname or "127.0.0.1", parts.port, timeout=timeout)
    target = parts.path + (f"?{parts.query}" if parts.query else "")
    return connection, target


def _put_file(url: str, path: Path, mime: str) -> dict[str, Any]:
    connection, target = _http_connection(url)
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise CubbyError("INVALID_ARGUMENT", "无法读取输入文件", hint=f"检查文件路径：{path}") from exc
    headers = {"Content-Type": mime, "Content-Length": str(size), "Accept": "application/json"}
    try:
        with path.open("rb") as handle:
            connection.request("PUT", target, body=handle, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            status = response.status
    except OSError as exc:
        raise CubbyError("RUNTIME_UNAVAILABLE", "上传到文件通道失败", hint="确认文件通道端口可访问") from exc
    except http.client.HTTPException as exc:
        raise CubbyError("RUNTIME_UNAVAILABLE", "文件通道响应异常或连接中断", hint="检查网络后重试") from exc
    finally:
        connection.close()
    if status != 200:
        raise _error_from_body(raw, status)
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CubbyError("INTERNAL_ERROR", "文件通道响应无法解析") from exc
    return parsed if isinstance(parsed, dict) else {}


def _stream_body_to_part(response: http.client.HTTPResponse, part: Path) -> int:
    written = 0
    try:
        with part.open("wb") as handle:
            for chunk in iter(lambda: response.read(64 * 1024), b""):
                handle.write(chunk)
                written += len(chunk)
    except OSError as exc:
        _remove_quietly(part)
        raise CubbyError("STORAGE_ERROR", "写入下载文件失败", hint="检查目标路径与磁盘空间") from exc
    return written


def _check_download_size(response: http.client.HTTPResponse, written: int, expected_size: int | None) -> None:
    header = response.getheader("Content-Length")
    if header is not None:
        try:
            declared = int(header)
        except ValueError as exc:
            raise CubbyError("INTERNAL_ERROR", "下载响应长度非法", hint="检查文件通道服务版本") from exc
        if declared < 0 or written != declared:
            raise CubbyError("RUNTIME_UNAVAILABLE", "下载响应不完整", hint="检查网络后重试")
    if expected_size is not None and written != expected_size:
        raise CubbyError("INTERNAL_ERROR", "下载文件大小与记录不一致", hint="重试下载；仍失败请联系主机主人")


def _download_to(url: str, target: Path, force: bool, *, expected_size: int | None = None) -> int:
    if target.exists() and not force:
        raise CubbyError("CONFLICT", "目标文件已存在", hint="使用 --force 覆盖或指定 -o <文件>")
    connection, request_target = _http_connection(url)
    part = target.with_name(target.name + ".part")
    try:
        connection.request("GET", request_target, headers={"Accept": "application/octet-stream"})
        response = connection.getresponse()
        if response.status != 200:
            raise _error_from_body(response.read(), response.status)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise CubbyError("STORAGE_ERROR", "创建下载目录失败", hint="检查目标路径权限") from exc
        written = _stream_body_to_part(response, part)
        _check_download_size(response, written, expected_size)
    except CubbyError:
        _remove_quietly(part)
        raise
    except OSError as exc:
        _remove_quietly(part)
        raise CubbyError("RUNTIME_UNAVAILABLE", "从文件通道下载失败", hint="确认文件通道端口可访问") from exc
    except http.client.HTTPException as exc:
        _remove_quietly(part)
        raise CubbyError("RUNTIME_UNAVAILABLE", "文件通道响应异常或连接中断", hint="检查网络后重试") from exc
    finally:
        connection.close()
    try:
        os.replace(part, target)
    except OSError as exc:
        _remove_quietly(part)
        raise CubbyError("STORAGE_ERROR", "保存下载文件失败", hint="检查目标路径权限") from exc
    return written


def _remove_quietly(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink()


def _split_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def _parse_attributes(items: list[str] | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in items or []:
        key, sep, value = item.partition("=")
        if not sep or not key.strip():
            raise_invalid(
                [field_error("attributes", "invalid", "--attributes 需要 k=v 格式", "例：--attributes 品牌=某品牌")],
                guide="ingest",
            )
        result[key.strip()] = value.strip()
    return result


def _read_transcript(path_text: str | None) -> str:
    if not path_text:
        return ""
    path = Path(path_text)
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CubbyError("INVALID_ARGUMENT", "无法读取逐字稿文件", hint=f"检查文件：{path}") from exc


def _technical_for(args: Any, media_type: str) -> dict[str, Any] | None:
    if media_type == "image":
        if args.duration is not None or args.width is not None or args.height is not None:
            raise_invalid(
                [field_error("technical", "invalid", "图片不接受 --duration/--width/--height", "移除这些参数")],
                guide="ingest",
            )
        return None
    if media_type == "video":
        missing = [
            name
            for name, value in (("duration", args.duration), ("width", args.width), ("height", args.height))
            if value is None
        ]
        if missing:
            raise_invalid(
                [
                    field_error(
                        "technical", "required", f"视频缺少 --{missing[0]}", "视频必传 --duration/--width/--height"
                    )
                ],
                guide="ingest",
            )
        return {"duration": args.duration, "width": args.width, "height": args.height}
    if args.duration is None:
        raise_invalid(
            [field_error("technical", "required", "音频缺少 --duration", "音频必传 --duration")], guide="ingest"
        )
    if args.width is not None or args.height is not None:
        raise_invalid(
            [field_error("technical", "invalid", "音频不接受 --width/--height", "移除 --width/--height")],
            guide="ingest",
        )
    return {"duration": args.duration}


def _upload_variant(client: McpClient, purpose: str, path: Path, mime: str) -> str:
    size = path.stat().st_size
    issued = client.call_tool(
        "get_upload_url",
        {"purpose": purpose, "mime": mime, "size_bytes": size},
    )
    _put_file(str(issued["upload_url"]), path, mime)
    return str(issued["object_key"])


def _prepare_upload_payload(args: Any, source: Path) -> tuple[dict[str, Any], str, str, dict[str, Any] | None]:
    mime = _mime_for_path(source)
    derived = _media_type_of_mime(mime)
    media_type = args.media_type or derived
    if media_type != derived:
        raise_invalid(
            [field_error("media_type", "invalid", "文件扩展名与 --media-type 不一致", "检查输入文件或 --media-type")],
            guide="ingest",
        )
    technical = _technical_for(args, media_type)
    payload: dict[str, Any] = {
        "media_type": media_type,
        "caption": args.caption,
        "description": args.description,
        "tags": _split_csv(args.tags),
        "extra_keywords": _split_csv(args.extra_keywords),
        "attributes": _parse_attributes(args.attributes),
        "transcript": _read_transcript(args.transcript_file),
        "batch_id": args.batch_id or "",
        "source_filename": source.name,
    }
    if args.category is not None:
        payload["category"] = args.category
    if technical is not None:
        payload["technical"] = technical
    return payload, media_type, mime, technical


def _upload_preview_and_proxy(client: McpClient, args: Any, media_type: str) -> tuple[str | None, str | None]:
    preview_key: str | None = None
    proxy_key: str | None = None
    if args.preview:
        prep = Path(args.preview)
        if media_type == "image":
            raise_invalid([field_error("preview", "invalid", "图片不需要 --preview", "移除 --preview")], guide="ingest")
        if not prep.is_file():
            raise CubbyError("INVALID_ARGUMENT", "封面文件不存在", hint=f"检查 --preview 路径：{prep}")
        preview_mime = _mime_for_path(prep)
        if not preview_mime.startswith("image/"):
            raise_invalid(
                [field_error("preview", "invalid", "--preview 必须是图片", "使用 jpg/png/webp")], guide="ingest"
            )
        preview_key = _upload_variant(client, "preview", prep, preview_mime)
    if media_type == "video" and not preview_key:
        raise_invalid(
            [field_error("preview_key", "required", "视频必须提供 --preview 封面", "传入 --preview <图片>")],
            guide="ingest",
        )
    if args.proxy:
        proxy_path = Path(args.proxy)
        if media_type == "image":
            raise_invalid([field_error("proxy", "invalid", "图片不支持 --proxy", "移除 --proxy")], guide="ingest")
        if not proxy_path.is_file():
            raise CubbyError("INVALID_ARGUMENT", "代理文件不存在", hint=f"检查 --proxy 路径：{proxy_path}")
        proxy_mime = _mime_for_path(proxy_path)
        if not proxy_mime.startswith(_MEDIA_MIMES[media_type]):
            raise_invalid(
                [field_error("proxy", "invalid", "--proxy 类型与媒体类型不一致", "检查代理文件格式")], guide="ingest"
            )
        proxy_key = _upload_variant(client, "proxy", proxy_path, proxy_mime)
    return preview_key, proxy_key


def _print_result(payload: dict[str, Any], as_json: bool, summary: str) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    else:
        print(summary, flush=True)


def run_upload(args: Any) -> int:
    source = Path(args.file)
    if not source.is_file():
        raise CubbyError("INVALID_ARGUMENT", "输入文件不存在", hint=f"检查路径：{source}")
    server, token = _resolve_server(args)
    client = McpClient(server, token)
    payload, media_type, mime, _ = _prepare_upload_payload(args, source)
    file_hash = _sha256_of_file(source)
    duplicate = client.call_tool("find_duplicate", {"file_hash": file_hash})
    if duplicate.get("duplicate"):
        asset = duplicate.get("asset") or {}
        notes = duplicate.get("notes") or []
        summary = f"已存在相同内容：asset_id={asset.get('asset_id')} status={asset.get('status')} notes={notes}"
        _print_result(duplicate, bool(args.json), summary)
        return 0
    size = source.stat().st_size
    issued = client.call_tool(
        "get_upload_url",
        {"purpose": "asset", "mime": mime, "size_bytes": size},
    )
    _put_file(str(issued["upload_url"]), source, mime)
    preview_key, proxy_key = _upload_preview_and_proxy(client, args, media_type)
    payload["asset_key"] = str(issued["object_key"])
    payload["file_hash"] = file_hash
    if preview_key:
        payload["preview_key"] = preview_key
    if proxy_key:
        payload["proxy_key"] = proxy_key
    result = client.call_tool("create_asset", payload)
    asset = result.get("asset") or {}
    if result.get("duplicate"):
        summary = f"重复入库：已返回既有 asset_id={asset.get('asset_id')} status={asset.get('status')}"
    else:
        summary = (
            f"入库成功：asset_id={asset.get('asset_id')} media_type={asset.get('media_type')} "
            f"revision={asset.get('revision')}"
        )
    _print_result(result, bool(args.json), summary)
    return 0


def run_download(args: Any) -> int:
    server, token = _resolve_server(args)
    client = McpClient(server, token)
    issued = client.call_tool("get_download_url", {"asset_id": args.asset_id, "variant": args.variant})
    target = Path(args.output) if args.output else Path(str(issued.get("suggested_filename") or args.asset_id))
    raw_size = issued.get("size_bytes")
    expected_size = raw_size if isinstance(raw_size, int) and not isinstance(raw_size, bool) else None
    written = _download_to(str(issued["download_url"]), target, bool(args.force), expected_size=expected_size)
    result = dict(issued)
    result["saved_to"] = str(target)
    result["written_bytes"] = written
    _print_result(result, bool(args.json), f"已下载：{target}（{written} 字节）")
    return 0
