from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from cubby_library.auth.principal import host_principal
from cubby_library.errors import CubbyError
from cubby_library.storage.audit import list_audit
from cubby_library.storage.db import connect
from tests.helpers import (
    create_image,
    harness,
    image_bytes,
    image_create_payload,
    make_home,
    sha256_hex,
    tool_ok,
    upload_object,
)


def test_concurrent_create_same_file_yields_single_asset(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        content = image_bytes("PNG", (44, 33))
        first_key = str(upload_object(files, main, "asset", "image/png", content)["object_key"])
        second_key = str(upload_object(files, main, "asset", "image/png", content)["object_key"])
        assert first_key != second_key
        barrier = threading.Barrier(2)
        payloads = [
            image_create_payload(first_key, file_hash=sha256_hex(content)),
            image_create_payload(second_key, file_hash=sha256_hex(content)),
        ]

        def run_create(payload: dict[str, Any]) -> dict[str, Any]:
            barrier.wait(timeout=5)
            return ctx.services.assets.create_asset(host_principal(), payload)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(run_create, payloads))
        duplicates = [item for item in results if item["duplicate"]]
        created = [item for item in results if not item["duplicate"]]
        assert len(duplicates) == 1 and len(created) == 1
        assert duplicates[0]["asset"]["asset_id"] == created[0]["asset"]["asset_id"]
        arena = home / "data" / "objects"
        remaining = [key for key in (first_key, second_key) if (arena / key).exists()]
        assert len(remaining) == 1
        conn = connect(ctx.db_path)
        try:
            assert conn.execute("SELECT COUNT(*) AS c FROM assets").fetchone()["c"] == 1
            assert len(list_audit(conn, action="asset.create")) == 1
        finally:
            conn.close()


def test_concurrent_update_if_revision_one_wins(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        asset = create_image(main, files)["asset"]
        asset_id = asset["asset_id"]
        barrier = threading.Barrier(2)

        def run_update(caption: str) -> object:
            barrier.wait(timeout=5)
            try:
                return ctx.services.assets.update_asset(
                    host_principal(), asset_id, {"caption": caption, "if_revision": 1}
                )
            except CubbyError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(run_update, ["并发标题甲", "并发标题乙"]))
        successes = [item for item in results if isinstance(item, dict)]
        errors = [item for item in results if isinstance(item, CubbyError)]
        assert len(successes) == 1 and len(errors) == 1
        assert successes[0]["revision"] == 2
        assert errors[0].code == "REVISION_CONFLICT"
        assert errors[0].details["current_revision"] == 2
        final = tool_ok(main, "get_asset", {"asset_id": asset_id})
        assert final["revision"] == 2
        conn = connect(ctx.db_path)
        try:
            assert len(list_audit(conn, action="asset.update")) == 1
        finally:
            conn.close()


def test_concurrent_searches_during_updates(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home) as (ctx, main, files):
        asset = create_image(main, files, caption="并发读取测试", tags=["并发"])["asset"]
        asset_id = asset["asset_id"]
        errors: list[BaseException] = []

        def run_search(index: int) -> None:
            try:
                for _ in range(5):
                    ctx.services.search.search(host_principal(), {"query": "并发"})
            except BaseException as exc:
                errors.append(exc)

        def run_updates() -> None:
            try:
                for index in range(5):
                    ctx.services.assets.update_asset(
                        host_principal(),
                        asset_id,
                        {"description": f"并发更新描述内容用于测试写入与读取并发行为 {index}"},
                    )
            except BaseException as exc:
                errors.append(exc)

        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(run_search, i) for i in range(3)]
            futures.append(pool.submit(run_updates))
            for future in futures:
                future.result()
        assert errors == []
        final = tool_ok(main, "get_asset", {"asset_id": asset_id})
        assert final["revision"] == 6
