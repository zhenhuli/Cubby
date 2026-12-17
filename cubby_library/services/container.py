"""服务层装配：由运行根与配置构建全部应用服务（接口层唯一依赖入口）。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from cubby_library.config import Config
from cubby_library.services.assets import AssetService
from cubby_library.services.contracts import ContractProvider
from cubby_library.services.governance import GovernanceService
from cubby_library.services.search import SearchService
from cubby_library.services.transfers import TransferService


@dataclass(frozen=True)
class LibraryServices:
    """一组共享同一运行根的应用服务。"""

    assets: AssetService
    search: SearchService
    governance: GovernanceService
    transfers: TransferService
    contracts: ContractProvider


def build_services(
    *,
    home: Path,
    config: Config,
    db_path: Path,
    objects_root: Path,
    session_key: bytes,
) -> LibraryServices:
    return LibraryServices(
        assets=AssetService(home=home, config=config, db_path=db_path, objects_root=objects_root),
        search=SearchService(home=home, config=config, db_path=db_path),
        governance=GovernanceService(home=home, config=config, db_path=db_path, objects_root=objects_root),
        transfers=TransferService(config=config, db_path=db_path, objects_root=objects_root, session_key=session_key),
        contracts=ContractProvider(home=home),
    )
