"""服务控制面：REST 处理器与运行主循环之间的线程安全命令队列、状态载荷与局域网地址。"""

from __future__ import annotations

import queue
import socket
from dataclasses import dataclass
from typing import Literal

from cubby_library.config import Config, mode_for_host

ControlKind = Literal["stop", "restart"]


@dataclass(frozen=True)
class ControlCommand:
    """运行主循环接收到的控制命令：停止服务，或按新模式原地重启。"""

    kind: ControlKind
    mode: str | None = None


class ServerControl:
    """REST 请求线程与运行主循环之间的命令通道（线程安全）。"""

    def __init__(self) -> None:
        self._queue: queue.Queue[ControlCommand] = queue.Queue()

    def request_stop(self) -> None:
        self._queue.put(ControlCommand(kind="stop"))

    def request_mode(self, mode: str) -> None:
        self._queue.put(ControlCommand(kind="restart", mode=mode))

    def wait(self, timeout: float | None = None) -> ControlCommand | None:
        """等待下一条命令；超时返回 None。"""
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None


def lan_ipv4_addresses() -> list[str]:
    """列出本机可用于局域网访问的 IPv4 地址（失败或没有时返回空列表）。"""
    addresses: list[str] = []
    try:
        _hostname, _aliases, ips = socket.gethostbyname_ex(socket.gethostname())
    except OSError:
        return addresses
    for ip in ips:
        if ip.startswith("127.") or ip.startswith("169.254.") or ip in addresses:
            continue
        addresses.append(ip)
    return addresses


def server_status_payload(config: Config) -> dict[str, object]:
    """按配置生成服务状态（供 /api/server/status 与 CLI 共用；不含真实路径与密钥）。"""
    server = config.server
    mode = mode_for_host(server.host)
    lan_urls = [f"http://{ip}:{server.port}/" for ip in lan_ipv4_addresses()] if mode == "lan" else []
    return {
        "mode": mode,
        "host": server.host,
        "port": server.port,
        "file_port": server.file_port,
        "local_url": f"http://127.0.0.1:{server.port}/",
        "lan_urls": lan_urls,
        "mcp_local_url": f"http://127.0.0.1:{server.port}/mcp",
    }
