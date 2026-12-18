"""服务运行时：uvicorn 启动句柄、ServiceSession 与前台运行循环（desktop / serve 共用）。"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import uvicorn
from starlette.applications import Starlette

from cubby_library.config import Config, config_with_mode, mode_for_host
from cubby_library.errors import CubbyError
from cubby_library.interfaces.context import AppContext, build_context
from cubby_library.interfaces.file_channel import create_file_app
from cubby_library.interfaces.instance import InstanceRecord, clear_instance, write_instance
from cubby_library.interfaces.rest.app import create_app
from cubby_library.interfaces.server_control import ServerControl


class UvicornHandle:
    """后台线程运行的 uvicorn 服务器句柄，支持优雅停止。"""

    def __init__(self, server: uvicorn.Server, thread: threading.Thread) -> None:
        self._server = server
        self._thread = thread

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5)


def start_uvicorn(
    app: Starlette,
    host: str,
    port: int,
    *,
    thread_name: str,
    label: str,
    hint: str,
) -> UvicornHandle:
    """在后台线程启动 uvicorn 并等待就绪；失败时清理线程并抛 RUNTIME_UNAVAILABLE。"""
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, access_log=False))
    thread = threading.Thread(target=server.run, name=thread_name, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not server.started and thread.is_alive():
        time.sleep(0.02)
    if not server.started:
        server.should_exit = True
        thread.join(timeout=1)
        raise CubbyError("RUNTIME_UNAVAILABLE", f"{label}启动失败", hint=hint)
    return UvicornHandle(server, thread)


class ServiceSession:
    """一次服务运行代：同一运行根下启动主服务与文件通道，并把实例写入 data/instance.json。"""

    def __init__(self, home: Path, config: Config, control: ServerControl) -> None:
        self._home = home
        self._config = config
        self._control = control
        self._context: AppContext | None = None
        self._main: UvicornHandle | None = None
        self._file: UvicornHandle | None = None

    @property
    def home(self) -> Path:
        return self._home

    @property
    def config(self) -> Config:
        return self._config

    def start(self) -> None:
        server = self._config.server
        context = build_context(self._home, self._config)
        main_app = create_app(context=context, control=self._control)
        file_app = create_file_app(context=context)
        file_handle: UvicornHandle | None = None
        try:
            file_handle = start_uvicorn(
                file_app,
                server.host,
                server.file_port,
                thread_name="cubby-file-channel",
                label="文件通道",
                hint="检查文件端口是否被占用",
            )
            main_handle = start_uvicorn(
                main_app,
                server.host,
                server.port,
                thread_name="cubby-main-server",
                label="主服务",
                hint="检查主服务端口是否被占用",
            )
        except BaseException:
            if file_handle is not None:
                file_handle.stop()
            context.close()
            raise
        self._context = context
        self._file = file_handle
        self._main = main_handle
        write_instance(
            self._home,
            InstanceRecord(
                pid=os.getpid(),
                host=server.host,
                port=server.port,
                file_port=server.file_port,
                mode=mode_for_host(server.host),
                started_at=datetime.now(UTC).isoformat(),
            ),
        )

    def stop(self) -> None:
        """停止两个服务端口、清理实例记录并关闭上下文；可重复调用。"""
        clear_instance(self._home, pid=os.getpid())
        if self._main is not None:
            self._main.stop()
        if self._file is not None:
            self._file.stop()
        if self._context is not None:
            self._context.close()
        self._main = None
        self._file = None
        self._context = None


def _next_session(
    home: Path, session: ServiceSession, control: ServerControl, mode: str | None
) -> tuple[ServiceSession, bool]:
    """按模式命令准备新运行代（先停旧会话）；模式未变化或未指定时保持原会话。"""
    if mode is None:
        return session, False
    next_config = config_with_mode(session.config, mode)
    if next_config.server.host == session.config.server.host:
        return session, False
    session.stop()
    return ServiceSession(home, next_config, control), True


def run_foreground(home: Path, config: Config, *, on_ready: Callable[[Config], None] | None = None) -> int:
    """前台服务循环：启动服务并等待停止/模式切换命令；Ctrl+C 优雅退出。"""
    control = ServerControl()
    session = ServiceSession(home, config, control)
    try:
        session.start()
        if on_ready is not None:
            on_ready(session.config)
        while True:
            try:
                command = control.wait(timeout=0.5)
            except KeyboardInterrupt:
                return 0
            if command is None:
                continue
            if command.kind == "stop":
                return 0
            next_session, changed = _next_session(home, session, control, command.mode)
            if not changed:
                continue
            session = next_session
            session.start()
            if on_ready is not None:
                on_ready(session.config)
    finally:
        session.stop()
