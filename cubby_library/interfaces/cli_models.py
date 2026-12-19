"""`cubby models pull` / `cubby models list` 子命令实现（docs/04 §3、docs/05 §4）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from cubby_library.config import load_config
from cubby_library.embedding.manifest import list_models, pull_models
from cubby_library.runtime import ensure_home, resolve_home


def run_models_pull(args: Any) -> int:
    home = resolve_home(getattr(args, "home", None))
    ensure_home(home)
    config = load_config(home)
    raw_from = getattr(args, "from_dir", None)
    from_dir = Path(raw_from) if isinstance(raw_from, str) and raw_from else None
    target = str(getattr(args, "target", None) or "all")
    result = pull_models(home, config, target=target, from_dir=from_dir)
    models = result["models"]
    assert isinstance(models, dict)
    for item in models.values():
        if not isinstance(item, dict):
            continue
        label = "文本模型" if item.get("modality") == "text" else "图像模型"
        if item["action"] == "skipped":
            print(f"{label}已就绪，校验通过，跳过：{item['path']}", flush=True)
        else:
            print(f"{label}已拉取：{item['name']}（来源 {item['source']}）→ {item['path']}", flush=True)
    return 0


def _model_line(entry: dict[str, Any]) -> str:
    name = entry.get("name", "?")
    if "error" in entry:
        marker = "·当前使用" if entry.get("configured") else ""
        return f"  [?] {name}{marker}  模型卡非法：{entry['error']}"
    modality = entry.get("modality", "?")
    role = "文本" if modality == "text" else "图像"
    status = "已安装" if entry.get("installed") else "未安装"
    markers = [status]
    if entry.get("configured"):
        markers.append(f"当前使用（{entry['configured']}）")
    if entry.get("builtin"):
        markers.append("内置")
    else:
        markers.append("自定义")
    spec = (
        f"arch={entry.get('arch')} dim={entry.get('dim')} "
        f"max_tokens={entry.get('max_tokens')} pooling={entry.get('pooling')}"
    )
    suffix = f"  {entry['description']}" if entry.get("description") else ""
    return f"  [{role}] {name}  {spec}  · {' · '.join(markers)}{suffix}"


def run_models_list(args: Any) -> int:
    home = resolve_home(getattr(args, "home", None))
    ensure_home(home)
    config = load_config(home)
    result = list_models(home, config)
    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
        return 0
    entries = result["models"]
    assert isinstance(entries, list)
    builtin_lines = [_model_line(entry) for entry in entries if isinstance(entry, dict) and entry.get("builtin")]
    custom_lines = [_model_line(entry) for entry in entries if isinstance(entry, dict) and not entry.get("builtin")]
    print("内置模型（按模型名或 text / image / all 拉取）：", flush=True)
    for line in builtin_lines:
        print(line, flush=True)
    if custom_lines:
        print("自定义模型（models/<模型名>/model.json）：", flush=True)
        for line in custom_lines:
            print(line, flush=True)
    print(
        f"当前配置：文本模型={config.vector.text_model}，图像模型={config.vector.image_model}；"
        "拉取示例：cubby models pull <模型名|text|image|all>",
        flush=True,
    )
    return 0
