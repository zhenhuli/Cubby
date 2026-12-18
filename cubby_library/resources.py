"""随包资源定位：Schema 与 Agent 指南在源码树与 wheel 安装包中的唯一入口。"""

from __future__ import annotations

from pathlib import Path


def contracts_root() -> Path:
    """优先使用随 wheel 打包的 `cubby_library/contracts`，源码树回退到仓库根 `contracts/`。"""
    package_root = Path(__file__).resolve().parent
    bundled = package_root / "contracts"
    if bundled.is_dir():
        return bundled
    return package_root.parent / "contracts"
