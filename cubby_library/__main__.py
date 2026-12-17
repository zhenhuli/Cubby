"""支持 `python -m cubby_library` 入口。"""

from __future__ import annotations

from cubby_library.interfaces.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
