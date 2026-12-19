"""应用上下文：运行根初始化、数据库迁移、会话密钥与令牌服务的统一装配。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from cubby_library.auth.keys import load_or_create_secret
from cubby_library.auth.tokens import TokenService
from cubby_library.config import Config, load_config
from cubby_library.embedding.provider import EncoderSet
from cubby_library.maintenance import MaintenanceWorker
from cubby_library.runtime import ensure_home
from cubby_library.services import LibraryServices, build_services
from cubby_library.storage.db import migrate


@dataclass(frozen=True)
class AppContext:
    """主服务与文件通道共享的装配结果（端口不同但同一运行根与密钥）。"""

    home: Path
    config: Config
    db_path: Path
    objects_root: Path
    session_key: bytes
    token_service: TokenService
    services: LibraryServices
    maintenance: MaintenanceWorker | None = None

    def close(self) -> None:
        """停止每日维护线程与后台向量 worker；可重复调用。"""
        if self.maintenance is not None:
            self.maintenance.stop()
        self.services.close()


def build_context(
    home: Path,
    config: Config | None = None,
    *,
    encoders: EncoderSet | None = None,
    start_worker: bool = True,
    start_maintenance: bool = True,
) -> AppContext:
    """确保运行根目录、数据库与密钥就绪，供应用工厂复用；默认启动后台 worker 与每日维护。"""
    ensure_home(home)
    effective = config if config is not None else load_config(home)
    db_path = home / "data" / "library.db"
    migrate(db_path)
    session_key = load_or_create_secret(home)
    objects_root = home / "data" / "objects"
    token_service = TokenService(db_path)
    token_service.ensure_host_token()
    maintenance = MaintenanceWorker(db_path=db_path, objects_root=objects_root, retention=effective.retention)
    context = AppContext(
        home=home,
        config=effective,
        db_path=db_path,
        objects_root=objects_root,
        session_key=session_key,
        token_service=token_service,
        services=build_services(
            home=home,
            config=effective,
            db_path=db_path,
            objects_root=objects_root,
            session_key=session_key,
            encoders=encoders,
            start_worker=start_worker,
        ),
        maintenance=maintenance,
    )
    if start_maintenance:
        maintenance.start()
    return context
