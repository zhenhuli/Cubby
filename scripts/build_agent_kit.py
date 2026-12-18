#!/usr/bin/env python3
"""构建 Cubby 轻量 Agent 安装套件（zip）：wheel + install.py + AGENT-INSTALL.md + cubby.ico。"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGING_DIR = ROOT / "packaging"


def project_version() -> str:
    """读取 pyproject.toml 中的项目版本号。"""
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def _wheel_command(out_dir: Path, *, isolated: bool) -> list[str]:
    cmd = [sys.executable, "-m", "pip", "wheel", "--no-deps"]
    if not isolated:
        cmd.append("--no-build-isolation")
    cmd += ["--wheel-dir", str(out_dir), str(ROOT)]
    return cmd


def build_wheel(out_dir: Path) -> Path:
    """用 pip wheel 构建 cubby_library 的 wheel：先尝试不建隔离环境，缺少构建后端时回退标准隔离构建。"""
    failures: list[int] = []
    for isolated in (False, True):
        result = subprocess.run(_wheel_command(out_dir, isolated=isolated), check=False)
        wheels = sorted(out_dir.glob("cubby_library-*.whl"))
        if result.returncode == 0 and wheels:
            return wheels[-1]
        failures.append(result.returncode)
    raise RuntimeError(f"构建 wheel 失败（退出码 {failures}）")


def build_icon(path: Path) -> None:
    """生成简单的 cubby.ico 图标（蓝底白色圆环），不依赖外部素材。"""
    from PIL import Image, ImageDraw

    size = 64
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((4, 4, size - 5, size - 5), radius=14, fill=(37, 99, 235, 255))
    draw.ellipse((16, 16, size - 17, size - 17), fill=(255, 255, 255, 255))
    draw.ellipse((25, 25, size - 26, size - 26), fill=(37, 99, 235, 255))
    image.save(path, format="ICO", sizes=[(64, 64), (32, 32), (16, 16)])


def build_kit(out_dir: Path, *, wheel: Path | None = None, version: str | None = None) -> Path:
    """组装 Agent 安装套件 zip；传入 wheel 时跳过构建（测试用）。"""
    kit_version = version or project_version()
    kit_name = f"Cubby-{kit_version}-agent-kit"
    with tempfile.TemporaryDirectory(prefix="cubby-kit-") as tmp:
        staging = Path(tmp) / kit_name
        staging.mkdir(parents=True)
        if wheel is None:
            wheel_dir = Path(tmp) / "wheel"
            wheel_dir.mkdir()
            wheel = build_wheel(wheel_dir)
        shutil.copy2(wheel, staging / wheel.name)
        shutil.copy2(PACKAGING_DIR / "install.py", staging / "install.py")
        shutil.copy2(PACKAGING_DIR / "AGENT-INSTALL.md", staging / "AGENT-INSTALL.md")
        build_icon(staging / "cubby.ico")
        out_dir.mkdir(parents=True, exist_ok=True)
        zip_path = out_dir / f"{kit_name}.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(staging.rglob("*")):
                if path.is_file():
                    archive.write(path, (Path(kit_name) / path.relative_to(staging)).as_posix())
    return zip_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构建 Cubby 轻量 Agent 安装套件")
    parser.add_argument("--out", default=str(ROOT / "dist"), help="输出目录（默认 dist/）")
    args = parser.parse_args(argv)
    zip_path = build_kit(Path(args.out))
    print(f"已生成：{zip_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
