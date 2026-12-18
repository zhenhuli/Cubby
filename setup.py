"""构建钩子：把仓库根 contracts/ 复制进 wheel 包的 cubby_library/contracts 资源目录。"""

from __future__ import annotations

import shutil
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py as _build_py

ROOT = Path(__file__).resolve().parent


class BuildPy(_build_py):
    def run(self) -> None:
        super().run()
        target = Path(self.build_lib) / "cubby_library" / "contracts"
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(ROOT / "contracts", target)


setup(cmdclass={"build_py": BuildPy})
