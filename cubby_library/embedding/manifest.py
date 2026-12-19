"""模型拉取、校验与列表（model.json 模型卡驱动，docs/05 §4、docs/04 CLI）。"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from cubby_library.config import Config
from cubby_library.embedding.model_cards import (
    CARD_FILENAME,
    ModelCard,
    builtin_card,
    builtin_cards,
    is_safe_model_name,
    missing_files,
    read_card,
    select_file_group,
)
from cubby_library.embedding.model_files import (
    _load_onnx_session as _load_onnx_session,
)
from cubby_library.embedding.model_files import (
    _structural_onnx_check as _structural_onnx_check,
)
from cubby_library.embedding.model_files import (
    validate_model_folder,
)
from cubby_library.errors import CubbyError

DOWNLOAD_ATTEMPTS_PER_SOURCE = 2
DOWNLOAD_TIMEOUT_SECONDS = 120
DOWNLOAD_RETRY_DELAY_SECONDS = 0.5


def _download_file(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "Cubby-Model-Puller/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response, target.open("wb") as handle:
            shutil.copyfileobj(response, handle)
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        target.unlink(missing_ok=True)
        raise RuntimeError(f"{type(exc).__name__}: {exc}") from exc
    if target.stat().st_size == 0:
        target.unlink(missing_ok=True)
        raise RuntimeError("下载文件为空")


def _download_with_retry(url: str, target: Path) -> None:
    last_error: Exception | None = None
    for attempt in range(DOWNLOAD_ATTEMPTS_PER_SOURCE):
        try:
            _download_file(url, target)
            return
        except RuntimeError as exc:
            last_error = exc
            if attempt + 1 < DOWNLOAD_ATTEMPTS_PER_SOURCE:
                time.sleep(DOWNLOAD_RETRY_DELAY_SECONDS)
    raise RuntimeError(str(last_error))


def _install_directory(temp: Path, destination: Path) -> None:
    backup: Path | None = None
    if destination.exists():
        backup = destination.with_name(f".{destination.name}.bak-{os.getpid()}-{temp.name}")
        try:
            os.replace(destination, backup)
        except OSError as exc:
            raise CubbyError("STORAGE_ERROR", "替换旧模型目录失败", hint="检查 models 目录权限后重试") from exc
    try:
        os.replace(temp, destination)
    except OSError as exc:
        if backup is not None and backup.exists() and not destination.exists():
            os.replace(backup, destination)
        raise CubbyError("STORAGE_ERROR", "写入模型目录失败", hint="检查 models 目录权限后重试") from exc
    if backup is not None:
        shutil.rmtree(backup, ignore_errors=True)


def _copy_from_local(card: ModelCard, source: Path, temp: Path) -> None:
    for name in select_file_group(card, source):
        shutil.copy2(source / name, temp / name)
    if (source / CARD_FILENAME).is_file():
        shutil.copy2(source / CARD_FILENAME, temp / CARD_FILENAME)


def _resolve_local_source(name: str, from_dir: Path, *, single: bool) -> Path:
    nested = from_dir / name
    if nested.is_dir():
        return nested
    if single:
        return from_dir
    raise CubbyError(
        "INVALID_ARGUMENT",
        f"本地模型目录缺少子目录：{name}",
        hint="拉取 all 时 --from 应指向包含各模型子目录的父目录，或指定 text/image/模型名 单个目标",
    )


def _existing_is_valid(card: ModelCard, destination: Path) -> bool:
    if not destination.is_dir():
        return False
    try:
        validate_model_folder(card, destination)
    except CubbyError:
        return False
    return True


def _result(card: ModelCard, action: str, source: str, destination: Path) -> dict[str, object]:
    return {
        "name": card.name,
        "modality": card.modality,
        "action": action,
        "source": source,
        "path": str(destination),
    }


def _card_for_online(name: str, destination: Path) -> ModelCard:
    if (destination / CARD_FILENAME).is_file():
        card = read_card(destination, expected_name=name)
        assert card is not None
        return card
    builtin = builtin_card(name)
    if builtin is not None:
        return builtin
    raise CubbyError(
        "INVALID_ARGUMENT",
        f"未知模型：{name}",
        hint=(
            "用 cubby models list 查看内置模型名，或先用 "
            "cubby models pull <模型名> --from <本地目录> 导入带 model.json 的自定义模型"
        ),
    )


def _card_for_source(name: str, source_dir: Path) -> ModelCard:
    card = read_card(source_dir, expected_name=name)
    if card is not None:
        return card
    builtin = builtin_card(name)
    if builtin is not None:
        return builtin
    raise CubbyError(
        "MODEL_UNAVAILABLE",
        f"本地模型目录缺少模型卡 model.json，无法识别自定义模型：{name}",
        hint="在源目录提供 model.json（字段见 docs/05 §4），或使用内置模型名（cubby models list 查看）",
    )


def _pull_from_local(
    card: ModelCard,
    destination: Path,
    models_root: Path,
    source_dir: Path,
) -> dict[str, object]:
    missing = missing_files(card, source_dir)
    if missing:
        raise CubbyError(
            "MODEL_UNAVAILABLE",
            f"本地目录模型不完整，缺少：{', '.join(missing)}",
            hint="检查 --from 路径是否包含齐备的模型文件",
        )
    temp = Path(tempfile.mkdtemp(prefix="-pull-", dir=models_root))
    try:
        _copy_from_local(card, source_dir, temp)
        validate_model_folder(card, temp)
        _install_directory(temp, destination)
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    return _result(card, "pulled", f"local:{source_dir}", destination)


def _pull_from_remote(card: ModelCard, destination: Path, models_root: Path) -> dict[str, object]:
    if not card.sources or not card.downloads:
        raise CubbyError(
            "MODEL_UNAVAILABLE",
            f"模型卡未声明下载源：{card.name}",
            hint=f"请用 cubby models pull {card.name} --from <本地目录> 提供模型文件",
        )
    failures: list[dict[str, str]] = []
    for source in card.sources:
        temp = Path(tempfile.mkdtemp(prefix="-pull-", dir=models_root))
        try:
            for item in card.downloads:
                _download_with_retry(f"{source.base_url}/{item.remote_path}", temp / item.filename)
            validate_model_folder(card, temp)
            if (destination / CARD_FILENAME).is_file():
                # 自定义模型目录自带的模型卡不随原子替换丢失
                shutil.copy2(destination / CARD_FILENAME, temp / CARD_FILENAME)
            _install_directory(temp, destination)
        except (RuntimeError, CubbyError, OSError) as exc:
            failures.append({"source": source.name, "reason": str(exc)})
            continue
        finally:
            shutil.rmtree(temp, ignore_errors=True)
        return _result(card, "pulled", source.name, destination)
    raise CubbyError(
        "MODEL_UNAVAILABLE",
        f"模型下载失败：{card.name}",
        hint=f"检查网络/代理，或改用 cubby models pull {card.name} --from <本地目录>",
        details={"sources": failures},
    )


def _pull_one(models_root: Path, name: str, *, from_dir: Path | None, single: bool) -> dict[str, object]:
    destination = models_root / name
    if from_dir is None:
        card = _card_for_online(name, destination)
        if _existing_is_valid(card, destination):
            return _result(card, "skipped", "existing", destination)
        return _pull_from_remote(card, destination, models_root)
    source_dir = _resolve_local_source(name, from_dir, single=single)
    card = _card_for_source(name, source_dir)
    return _pull_from_local(card, destination, models_root, source_dir)


def _resolve_targets(config: Config, target: str) -> list[str]:
    if target == "all":
        names = [config.vector.text_model, config.vector.image_model]
        if names[0] == names[1]:
            raise CubbyError(
                "INVALID_ARGUMENT",
                "文本模型与图像模型不能同名",
                hint="在 config/cubby.json 的 vector 中分别配置不同的模型名",
            )
        return names
    if target == "text":
        return [config.vector.text_model]
    if target == "image":
        return [config.vector.image_model]
    if not is_safe_model_name(target):
        raise CubbyError(
            "INVALID_ARGUMENT",
            f"模型名称非法：{target}",
            hint="模型名只能是单层目录名，或使用 text / image / all",
        )
    return [target]


def pull_models(
    home: Path,
    config: Config,
    *,
    target: str = "all",
    from_dir: Path | None = None,
) -> dict[str, object]:
    """拉取一个或全部模型，返回以模型名为键的处理结果。"""
    if from_dir is not None and not from_dir.is_dir():
        raise CubbyError("INVALID_ARGUMENT", f"本地模型目录不存在：{from_dir}")
    names = _resolve_targets(config, target)
    models_root = home / "models"
    models_root.mkdir(parents=True, exist_ok=True)
    results: dict[str, dict[str, object]] = {}
    for name in names:
        results[name] = _pull_one(models_root, name, from_dir=from_dir, single=len(names) == 1)
    return {"ok": True, "models": results}


def _configured_as(name: str, config: Config) -> str | None:
    roles = [
        kind
        for kind, current in (("text", config.vector.text_model), ("image", config.vector.image_model))
        if current == name
    ]
    return "+".join(roles) if roles else None


def _model_entry(card: ModelCard, folder: Path, config: Config) -> dict[str, object]:
    installed = folder.is_dir() and not missing_files(card, folder)
    return {
        "name": card.name,
        "modality": card.modality,
        "arch": card.arch,
        "dim": card.dim,
        "max_tokens": card.max_tokens,
        "pooling": card.pooling,
        "description": card.description,
        "builtin": builtin_card(card.name) is not None,
        "installed": installed,
        "configured": _configured_as(card.name, config),
        "online_pull": bool(card.sources and card.downloads),
    }


def list_models(home: Path, config: Config) -> dict[str, object]:
    """列出内置模型与 models 目录下的自定义模型（只检查文件齐备性，不加载 ONNX）。"""
    models_root = home / "models"
    entries: list[dict[str, object]] = []
    seen: set[str] = set()
    for builtin in builtin_cards():
        seen.add(builtin.name)
        entries.append(_model_entry(builtin, models_root / builtin.name, config))
    if models_root.is_dir():
        for folder in sorted(path for path in models_root.iterdir() if path.is_dir()):
            if folder.name in seen or not (folder / CARD_FILENAME).is_file():
                continue
            try:
                custom_card = read_card(folder, expected_name=folder.name)
            except CubbyError as exc:
                entries.append(
                    {
                        "name": folder.name,
                        "configured": _configured_as(folder.name, config),
                        "builtin": False,
                        "installed": False,
                        "error": exc.message,
                    }
                )
                continue
            if custom_card is not None:
                entries.append(_model_entry(custom_card, folder, config))
    return {"ok": True, "models": entries}
