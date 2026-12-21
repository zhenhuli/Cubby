"""运行模式（本机 / 局域网）状态、持久化与在线切换（docs/04 §3、docs/03 §6.1）。"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import socket
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from starlette.applications import Starlette

from cubby_library.config import config_path
from cubby_library.errors import CubbyError

MODE_LOCAL = "local"
MODE_LAN = "lan"
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_SWITCH_DELAY_SECONDS = 0.35


class ServerHandleLike:
    """服务器句柄协议：只需支持优雅停止。"""

    def stop(self) -> None:
        """停止服务并等待后台线程退出。"""
        raise NotImplementedError


def mode_for_host(host: str) -> str:
    """按监听地址判断运行模式：回环地址为本机模式，其余视为局域网模式。"""
    return MODE_LOCAL if host.strip().lower() in _LOCAL_HOSTS else MODE_LAN


def host_for_mode(mode: str) -> str:
    """把运行模式映射为监听地址。"""
    if mode == MODE_LOCAL:
        return "127.0.0.1"
    if mode == MODE_LAN:
        return "0.0.0.0"
    raise CubbyError("INVALID_ARGUMENT", "运行模式无效", hint="mode 只能是 local 或 lan")


_LAN_NETWORKS = (
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
)


def _lan_rank(ip: str) -> int | None:
    """只接受常见私网 IPv4，并按 192.168 / 10 / 172.16 顺序优先选择真实局域网地址。"""
    try:
        address = ipaddress.IPv4Address(ip)
    except ValueError:
        return None
    for rank, network in enumerate(_LAN_NETWORKS):
        if address in network:
            return rank
    return None


def lan_addresses() -> list[str]:
    """列出最可能用于局域网访问的单个 IPv4 地址（失败时返回空列表）。"""
    try:
        _hostname, _aliases, ips = socket.gethostbyname_ex(socket.gethostname())
    except OSError:
        return []
    candidates: list[tuple[int, str]] = []
    seen: set[str] = set()
    for ip in ips:
        if ip in seen:
            continue
        seen.add(ip)
        rank = _lan_rank(ip)
        if rank is not None:
            candidates.append((rank, ip))
    if not candidates:
        return []
    candidates.sort(key=lambda item: item[0])
    return [candidates[0][1]]


def public_url(public_host: str | None) -> str | None:
    """规范化可选的公开访问地址；未配置时返回 None。"""
    if not public_host or not public_host.strip():
        return None
    text = public_host.strip().rstrip("/")
    return f"{text}/" if "://" in text else f"http://{text}/"


def persist_server_host(home: Path, host: str) -> None:
    """把监听地址合并写入 config/cubby.json（保留其他配置项，原子替换）。"""
    path = config_path(home)
    data: dict[str, Any] = {}
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CubbyError("CONFIG_ERROR", "配置文件无法解析，未切换运行模式", hint="检查 config/cubby.json") from exc
        if not isinstance(raw, dict):
            raise CubbyError("CONFIG_ERROR", "配置文件顶层必须是对象", hint="检查 config/cubby.json")
        data = raw
    server = data.get("server")
    if server is None:
        server = {}
    if not isinstance(server, dict):
        raise CubbyError("CONFIG_ERROR", "配置项 server 必须是对象", hint="检查 config/cubby.json")
    server["host"] = host
    data["server"] = server
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temp, path)
    except OSError as exc:
        with contextlib.suppress(OSError):
            temp.unlink(missing_ok=True)
        raise CubbyError("CONFIG_ERROR", "保存运行模式失败", hint="检查数据目录写入权限") from exc


class ServerRuntime:
    """持有主服务与文件通道句柄；切换运行模式时停掉旧监听并按新地址重建。"""

    def __init__(
        self,
        *,
        main_app: Starlette,
        file_app: Starlette,
        host: str,
        port: int,
        file_port: int,
        start_main: Callable[[Starlette, str, int], Any],
        start_file: Callable[[Starlette, str, int], Any],
    ) -> None:
        self.main_app = main_app
        self.file_app = file_app
        self.current_host = host
        self.port = port
        self.file_port = file_port
        self._start_main = start_main
        self._start_file = start_file
        self._main: Any = None
        self._file: Any = None
        self._lock = threading.RLock()

    def start(self) -> None:
        """启动文件通道与主服务；任一步失败都会清理已启动的句柄。"""
        with self._lock:
            self._start_on(self.current_host)

    def _start_on(self, host: str) -> None:
        file_handle: Any = None
        main_handle: Any = None
        try:
            file_handle = self._start_file(self.file_app, host, self.file_port)
            main_handle = self._start_main(self.main_app, host, self.port)
        except BaseException:
            if main_handle is not None:
                main_handle.stop()
            if file_handle is not None:
                file_handle.stop()
            raise
        self._file = file_handle
        self._main = main_handle

    def _stop_current(self) -> None:
        if self._main is not None:
            self._main.stop()
            self._main = None
        if self._file is not None:
            self._file.stop()
            self._file = None

    def rebind(self, new_host: str) -> None:
        """停止旧监听并在新地址上重启；失败时回滚到原地址后再抛出错误。"""
        with self._lock:
            old_host = self.current_host
            if new_host == old_host:
                return
            self._stop_current()
            try:
                self._start_on(new_host)
            except BaseException as exc:
                self._stop_current()
                try:
                    self._start_on(old_host)
                except BaseException as rollback_exc:
                    raise CubbyError(
                        "RUNTIME_UNAVAILABLE",
                        "切换运行模式失败，原模式也未能恢复；请重启 Cubby",
                    ) from rollback_exc
                raise exc
            self.current_host = new_host

    def stop(self) -> None:
        """停止主服务与文件通道（先主后文件）。"""
        with self._lock:
            self._stop_current()


class ServerModeController:
    """记录当前运行模式，处理切换请求并在后台重启监听地址。"""

    def __init__(
        self,
        *,
        home: Path,
        host: str,
        port: int,
        file_port: int,
        public_host: str | None = None,
        lan_addresses_provider: Callable[[], list[str]] = lan_addresses,
        switch_delay: float = _SWITCH_DELAY_SECONDS,
    ) -> None:
        self.home = home
        self.port = port
        self.file_port = file_port
        self.public_host = public_host
        self._lan_addresses = lan_addresses_provider
        self._switch_delay = switch_delay
        self._host = host
        self._mode = mode_for_host(host)
        self._apply_host: Callable[[str], None] | None = None
        self._pending_mode: str | None = None
        self._last_error: str | None = None
        self._lock = threading.RLock()

    def attach(self, apply_host: Callable[[str], None]) -> None:
        """绑定真正执行监听地址重建的回调（由服务运行时提供）。"""
        with self._lock:
            self._apply_host = apply_host

    def current_mode(self) -> str:
        with self._lock:
            return self._mode

    def snapshot(self) -> dict[str, Any]:
        """返回给管理界面的运行模式详情（不含任何凭证）。"""
        with self._lock:
            mode = self._mode
            host = self._host
            urls = [f"http://{ip}:{self.port}/" for ip in self._lan_addresses()]
            pub = public_url(self.public_host)
            return {
                "mode": mode,
                "host": host,
                "port": self.port,
                "file_port": self.file_port,
                "local_url": f"http://127.0.0.1:{self.port}/",
                "lan_urls": urls,
                "public_url": pub,
                "switchable": self._apply_host is not None,
                "pending_mode": self._pending_mode,
                "last_error": self._last_error,
            }

    def request_switch(self, mode: str) -> dict[str, Any]:
        """持久化目标模式并异步重启服务；立即返回，供前端轮询切换结果。"""
        target_host = host_for_mode(mode)
        with self._lock:
            if self._pending_mode is not None:
                raise CubbyError("CONFLICT", "正在切换运行模式，请稍候再试")
            if self._apply_host is None:
                raise CubbyError("RUNTIME_UNAVAILABLE", "当前运行方式不支持在界面中切换", hint="请重启 Cubby")
            if self._mode == mode:
                persist_server_host(self.home, target_host)
                return {"ok": True, "changed": False, **self.snapshot()}
            old_host = self._host
            persist_server_host(self.home, target_host)
            self._pending_mode = mode
            self._last_error = None
            timer = threading.Timer(
                self._switch_delay,
                self._perform_switch,
                args=(mode, target_host, old_host),
            )
            timer.daemon = True
            timer.start()
            return {"ok": True, "changed": True, **self.snapshot()}

    def _perform_switch(self, mode: str, target_host: str, old_host: str) -> None:
        apply_host = self._apply_host
        if apply_host is None:
            with self._lock:
                self._pending_mode = None
                self._last_error = "当前运行方式不支持在界面中切换"
            return
        try:
            apply_host(target_host)
        except Exception as exc:  # 切换失败需回滚配置并反馈给前端
            with contextlib.suppress(CubbyError):
                persist_server_host(self.home, old_host)
            message = self._switch_error_text(exc, mode)
            with self._lock:
                self._pending_mode = None
                self._last_error = message
            return
        with self._lock:
            self._host = target_host
            self._mode = mode
            self._pending_mode = None
            self._last_error = None

    def _switch_error_text(self, exc: Exception, mode: str) -> str:
        label = "局域网模式" if mode == MODE_LAN else "本机模式"
        if isinstance(exc, CubbyError):
            detail = exc.message
            if "未能恢复" in detail:
                return f"切换到{label}失败：{detail}"
            suffix = f"（{exc.hint}）" if exc.hint else ""
            return f"切换到{label}失败：{detail}{suffix}，已恢复原模式"
        return f"切换到{label}失败，已恢复原模式；请稍后重试"
