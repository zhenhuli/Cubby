"""`cubby models pull` 子命令实现（docs/04 §3、docs/05 §4）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cubby_library.config import load_config
from cubby_library.embedding.manifest import pull_models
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
    for kind in ("text", "image"):
        item = models.get(kind)
        if not isinstance(item, dict):
            continue
        label = "文本模型" if kind == "text" else "图像模型"
        if item["action"] == "skipped":
            print(f"{label}已就绪，校验通过，跳过：{item['path']}", flush=True)
        else:
            print(f"{label}已拉取：{item['name']}（来源 {item['source']}）→ {item['path']}", flush=True)
    return 0
