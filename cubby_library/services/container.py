"""服务层装配：由运行根与配置构建全部应用服务（接口层唯一依赖入口）。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from cubby_library.config import Config
from cubby_library.embedding.cache import VectorCache
from cubby_library.embedding.provider import EncoderProvider, EncoderSet
from cubby_library.embedding.worker import VectorRuntime, VectorWorker
from cubby_library.services.assets import AssetService
from cubby_library.services.contracts import ContractProvider
from cubby_library.services.governance import GovernanceService
from cubby_library.services.image_search import ImageSearchService
from cubby_library.services.search import SearchService
from cubby_library.services.transfers import TransferService


@dataclass(frozen=True)
class LibraryServices:
    """一组共享同一运行根的应用服务。"""

    assets: AssetService
    search: SearchService
    image_search: ImageSearchService
    governance: GovernanceService
    transfers: TransferService
    contracts: ContractProvider
    vectors: VectorRuntime

    def close(self) -> None:
        self.vectors.close()


def build_services(
    *,
    home: Path,
    config: Config,
    db_path: Path,
    objects_root: Path,
    session_key: bytes,
    encoders: EncoderSet | None = None,
    start_worker: bool = True,
) -> LibraryServices:
    provider = EncoderProvider(home, config, encoders=encoders)
    cache = VectorCache()
    worker = VectorWorker(
        home=home,
        config=config,
        db_path=db_path,
        objects_root=objects_root,
        provider=provider,
        cache=cache,
    )
    runtime = VectorRuntime(
        home=home,
        config=config,
        db_path=db_path,
        objects_root=objects_root,
        provider=provider,
        cache=cache,
        worker=worker,
    )
    if start_worker:
        worker.start()
    return LibraryServices(
        assets=AssetService(home=home, config=config, db_path=db_path, objects_root=objects_root, runtime=runtime),
        search=SearchService(home=home, config=config, db_path=db_path, runtime=runtime),
        image_search=ImageSearchService(
            home=home, config=config, db_path=db_path, objects_root=objects_root, runtime=runtime
        ),
        governance=GovernanceService(
            home=home, config=config, db_path=db_path, objects_root=objects_root, runtime=runtime
        ),
        transfers=TransferService(config=config, db_path=db_path, objects_root=objects_root, session_key=session_key),
        contracts=ContractProvider(home=home),
        vectors=runtime,
    )
