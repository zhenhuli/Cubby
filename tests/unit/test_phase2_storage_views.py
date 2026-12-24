"""Phase 2 多视图与 Schema v7 存储、迁移、worker 与多视图召回测试（D-100）。"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from cubby_library.auth.principal import host_principal
from cubby_library.embedding.cache import LoadedVectors, VectorCache
from cubby_library.embedding.compose import compose_text, text_hash
from cubby_library.embedding.provider import EncoderSet
from cubby_library.embedding.views import (
    TEXT_EXTRA_VIEWS,
    TEXT_VIEWS,
    compose_view_texts,
    expected_text_views,
    view_text_hash,
)
from cubby_library.errors import CubbyError
from cubby_library.interfaces.context import build_context
from cubby_library.retrieval import constants as retr_constants
from cubby_library.retrieval.constants import ROUTE_K
from cubby_library.services.search_multiview import (
    build_view_score_map,
    load_extra_text_views,
    merge_text_route_ids,
)
from cubby_library.storage.assets import count_embeddings_by_modality, get_asset_row
from cubby_library.storage.db import MIGRATIONS, Migration, connect, get_schema_version, migrate
from cubby_library.storage.embeddings import (
    delete_embedding,
    get_embedding_meta,
    has_other_model_embeddings,
    load_asset_presence,
    load_embedding_hashes,
    load_model_vectors,
    load_presence,
    load_presence_for_assets,
    prune_embeddings,
    upsert_embedding,
)
from cubby_library.storage.objects import ObjectStore
from scripts.eval_kit.library_ops import (
    _link_or_copy_dir,
    ensure_selected_vectors_ready,
    insert_fixture_assets,
)
from tests.fake_encoders import FakeImageEncoder, FakeTextEncoder
from tests.helpers import create_image, harness, image_bytes, make_home, tool_ok

BASE_TS = "2026-12-24T00:00:00Z"


def _view_values(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "media_type": "video",
        "category": "clip",
        "caption": "主标题摘要",
        "description": "首段摘要内容。" * 20 + "\n" + "第二段剪辑细节：" + "运镜与光线构图色彩氛围补充说明。" * 40,
        "extra_keywords": ["英文关键词", "同义词"],
        "attributes": {"景别": "中景", "水印": False},
        "transcript": "逐字稿内容",
    }
    data.update(overrides)
    return data


def _upsert(
    conn: sqlite3.Connection,
    asset_id: str,
    model: str,
    vector: list[float],
    text_hash: str,
    view: str = "full",
    modality: str = "text",
) -> None:
    upsert_embedding(
        conn,
        asset_id=asset_id,
        modality=modality,
        model=model,
        vector=vector,
        text_hash=text_hash,
        view=view,
    )


def _insert_asset_row(conn: sqlite3.Connection, asset_id: str, caption: str = "测试标题") -> None:
    file_hash = ("ab" * 32).encode()[:64].decode()
    file_hash = (file_hash[:50] + asset_id[-12:]).ljust(64, "0")[:64]
    key_tail = asset_id[-12:]
    conn.execute(
        "INSERT INTO assets(asset_id, asset_key, file_hash, media_type, caption, created_at, updated_at) "
        "VALUES(?, ?, ?, 'video', ?, ?, ?)",
        (asset_id, f"videos/2026/12/{key_tail}.mp4", file_hash, caption, BASE_TS, BASE_TS),
    )


def test_view_constants_and_compose_quotas() -> None:
    assert TEXT_EXTRA_VIEWS == ("summary", "keyword", "detail:0", "detail:1")
    assert TEXT_VIEWS[0] == "full" and len(TEXT_VIEWS) == 5
    tags = ["标签一", "标签二"]
    views = compose_view_texts(_view_values(), tags)
    assert next(iter(views)) == "full"
    assert views["full"] == compose_text(_view_values(), tags)
    assert len(views["summary"]) <= 160
    assert "主标题摘要" in views["summary"] and "视频片段" in views["summary"]
    assert len(views["keyword"]) <= 220
    assert "英文关键词" in views["keyword"] and "景别" in views["keyword"]
    assert "detail:0" in views and len(views["detail:0"]) <= 480
    assert "detail:1" in views and len(views["detail:1"]) <= 480

    empty_kw = compose_view_texts(_view_values(extra_keywords=[], attributes={}), [])
    assert "keyword" not in empty_kw
    assert compose_view_texts({"caption": "", "description": ""}, []) == {}


def test_view_detail_window_boundaries_and_hashes() -> None:
    short_rest = "首" * 170
    views_short = compose_view_texts(_view_values(description=short_rest), [])
    assert "detail:0" not in views_short

    exact20 = "甲" * 20
    views_20 = compose_view_texts(_view_values(description="第一行摘要\n" + exact20), [])
    assert views_20.get("detail:0") == exact20 and "detail:1" not in views_20

    views_500 = compose_view_texts(_view_values(description="摘要\n" + "乙" * 500), [])
    assert views_500["detail:0"] == "乙" * 480 and views_500["detail:1"] == "乙" * 20
    views_499 = compose_view_texts(_view_values(description="摘要\n" + "丙" * 499), [])
    assert "detail:1" not in views_499
    views_long = compose_view_texts(_view_values(description="摘要\n" + "丁" * 1010), [])
    assert {k for k in views_long if k.startswith("detail")} == {"detail:0", "detail:1"}

    hk = "model#fp"
    assert view_text_hash(hk, "full", views_500["full"]) == text_hash(hk, views_500["full"])
    h_kw = view_text_hash(hk, "keyword", "相同文本")
    h_sum = view_text_hash(hk, "summary", "相同文本")
    assert h_kw != h_sum and h_kw != text_hash(hk, "相同文本")
    expected = expected_text_views(_view_values(), ["标签"], hk)
    assert set(expected) == set(compose_view_texts(_view_values(), ["标签"]))
    assert expected["full"][1] == text_hash(hk, expected["full"][0])


def test_schema_v7_migration_preserves_data_backup_and_fk(tmp_path: Path) -> None:
    db = tmp_path / "lib.db"
    migrate(db, migrations=MIGRATIONS[:6])
    conn = connect(db)
    try:
        _insert_asset_row(conn, "as_000000000001")
        conn.execute(
            "INSERT INTO asset_embeddings(asset_id, modality, model, dim, vec, text_hash, updated_at) "
            "VALUES('as_000000000001', 'text', 'm1', 2, ?, 'h1', ?)",
            (b"\x00" * 8, BASE_TS),
        )
        conn.execute("INSERT INTO assets_fts(asset_id, caption, tags) VALUES('as_000000000001', 'a', 'b')")
    finally:
        conn.close()
    backup_dir = tmp_path / "backups"
    assert migrate(db, backup_dir=backup_dir) == 7
    assert list(backup_dir.glob("*.db")), "v6→v7 迁移前应生成备份"
    conn = connect(db)
    try:
        assert get_schema_version(conn) == 7
        cols = {r["name"]: r for r in conn.execute("PRAGMA table_info(asset_embeddings)").fetchall()}
        assert cols["view"]["dflt_value"] in ("'full'", "full") and cols["view"]["notnull"] == 1
        pk_cols = sorted((r["name"] for r in cols.values() if r["pk"]), key=lambda n: int(cols[n]["pk"]))
        assert pk_cols == ["asset_id", "modality", "model", "view"]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        meta = get_embedding_meta(conn, "as_000000000001", "text", model="m1")
        assert meta is not None and meta[2] == "h1"
        idx_rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='asset_embeddings'"
        ).fetchall()
        assert any(r["name"] == "idx_asset_embeddings_model_view" for r in idx_rows)
    finally:
        conn.close()
    assert migrate(db) == 7


def test_schema_v5_to_v7_and_migration_rollback(tmp_path: Path) -> None:
    db5 = tmp_path / "v5.db"
    migrate(db5, migrations=MIGRATIONS[:5])
    assert migrate(db5) == 7
    db_bad = tmp_path / "rollback.db"
    migrate(db_bad, migrations=MIGRATIONS[:6])
    broken = Migration(8, ("CREATE TABLE should_not_exist(x)", "THIS IS NOT VALID SQL"))
    with pytest.raises(CubbyError) as err:
        migrate(db_bad, migrations=(*MIGRATIONS, broken))
    assert err.value.code == "STORAGE_ERROR"
    conn = connect(db_bad)
    try:
        assert get_schema_version(conn) == 6
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "should_not_exist" not in tables and "asset_embeddings_v7" not in tables
        pk_cols = [r[1] for r in conn.execute("PRAGMA table_info(asset_embeddings)").fetchall() if r[5]]
        assert pk_cols == ["asset_id", "modality"]
    finally:
        conn.close()


def test_embedding_storage_view_isolation_and_presence(tmp_path: Path) -> None:
    db = tmp_path / "v7.db"
    migrate(db)
    conn = connect(db)
    try:
        _insert_asset_row(conn, "as_00000000000a")
        _upsert(conn, "as_00000000000a", "m1", [1.0, 0.0], "h_full")
        _upsert(conn, "as_00000000000a", "m1", [0.0, 1.0], "h_kw", view="keyword")
        _upsert(conn, "as_00000000000a", "m2", [0.5, 0.5], "h_m2")
        _insert_asset_row(conn, "as_00000000000b")
        _upsert(conn, "as_00000000000b", "m1", [1.0, 1.0], "h_only_kw", view="keyword")

        assert len(load_model_vectors(conn, "text", "m1", view="full")) == 1
        assert load_model_vectors(conn, "text", "m1")[0].view == "full"
        kw_rows = load_model_vectors(conn, "text", "m1", view="keyword")
        assert len(kw_rows) == 2 and {r.text_hash for r in kw_rows} == {"h_kw", "h_only_kw"}

        _upsert(conn, "as_00000000000a", "m1", [0.2, 0.8], "h_kw2", view="keyword")
        hashes = load_embedding_hashes(conn, "as_00000000000a", "text", "m1")
        assert set(hashes) == {"full", "keyword"} and hashes["keyword"][2] == "h_kw2"
        assert load_embedding_hashes(conn, "as_00000000000a", "text", "m2")["full"][2] == "h_m2"
        assert has_other_model_embeddings(conn, "as_00000000000a", "text", "m1") is True
        assert has_other_model_embeddings(conn, "as_00000000000b", "text", "m1") is False

        presence = load_presence(conn, text_model="m1", image_model="img_m")
        assert presence.ready_text == frozenset({"as_00000000000a"})
        pa = load_asset_presence(conn, "as_00000000000a", text_model="m1", image_model="img_m")
        assert pa.ready_text == frozenset({"as_00000000000a"})
        pb = load_presence_for_assets(conn, ["as_00000000000b"], text_model="m1", image_model="img_m")
        assert pb.ready_text == frozenset()
        # a 的 m1/m2 两行 view='full' 计入，b 仅有 keyword 行不计入
        assert count_embeddings_by_modality(conn) == {"text": 2}

        with conn:
            prune_embeddings(conn, "as_00000000000a", "text", "m1", ("full",))
        assert set(load_embedding_hashes(conn, "as_00000000000a", "text", "m1")) == {"full"}
        assert load_model_vectors(conn, "text", "m2", view="full") == []

        _upsert(conn, "as_00000000000a", "img_m", [1.0], "hi", modality="image")
        delete_embedding(conn, "as_00000000000a", "text")
        assert load_model_vectors(conn, "text", "m1") == []
        assert len(load_model_vectors(conn, "image", "img_m")) == 1

        _upsert(conn, "as_00000000000a", "m1", [1.0], "hx")
        prune_embeddings(conn, "as_00000000000a", "text", "m1", ())
        assert load_model_vectors(conn, "text", "m1") == []
    finally:
        conn.close()


def test_storage_error_wrapping_and_vector_cache_views(tmp_path: Path) -> None:
    class BrokenConn:
        def execute(self, *args: Any, **kwargs: Any) -> Any:
            raise sqlite3.OperationalError("simulated sql failure")

    bc = BrokenConn()
    with pytest.raises(CubbyError):
        upsert_embedding(bc, asset_id="a", modality="text", model="m", vector=[1.0], text_hash="h")  # type: ignore[arg-type]
    with pytest.raises(CubbyError):
        get_embedding_meta(bc, "a", "text")  # type: ignore[arg-type]
    with pytest.raises(CubbyError):
        load_embedding_hashes(bc, "a", "text", "m")  # type: ignore[arg-type]
    with pytest.raises(CubbyError):
        has_other_model_embeddings(bc, "a", "text", "m")  # type: ignore[arg-type]
    with pytest.raises(CubbyError):
        prune_embeddings(bc, "a", "text", "m", ("full",))  # type: ignore[arg-type]
    with pytest.raises(CubbyError):
        delete_embedding(bc, "a", "text")  # type: ignore[arg-type]
    with pytest.raises(CubbyError):
        load_model_vectors(bc, "text", "m")  # type: ignore[arg-type]
    with pytest.raises(CubbyError):
        count_embeddings_by_modality(bc)  # type: ignore[arg-type]

    ok_conn = connect(tmp_path / "ok.db")
    try:
        with pytest.raises(CubbyError):
            _upsert(ok_conn, "a", "m", [float("nan")], "h")
    finally:
        ok_conn.close()

    db = tmp_path / "cache.db"
    migrate(db)
    conn = connect(db)
    try:
        _insert_asset_row(conn, "as_00000000000c")
        _upsert(conn, "as_00000000000c", "m", [0.0, 1.0], "hf")
        _upsert(conn, "as_00000000000c", "m", [1.0, 0.0], "hk", view="keyword")
        cache = VectorCache()
        full_v = cache.load(conn, "text", "m")
        kw_v = cache.load(conn, "text", "m", view="keyword")
        assert full_v.top_k(np.array([0.0, 1.0], dtype=np.float32), None, 1)[0][0] == "as_00000000000c"
        assert kw_v.top_k(np.array([1.0, 0.0], dtype=np.float32), None, 1)[0][0] == "as_00000000000c"
        assert cache.load(conn, "text", "m", view="summary").ids == ()
        cache.invalidate("text")
        assert cache.load(conn, "text", "m", view="keyword").ids == ("as_00000000000c",)
    finally:
        conn.close()


class RecordingTextEncoder:
    model_name = "bge-small-zh-v1.5"

    def __init__(self) -> None:
        self.inner = FakeTextEncoder()
        self.batches: list[list[str]] = []
        self.fail = False

    def encode_texts(self, texts: Any) -> Any:
        items = [str(t) for t in texts]
        self.batches.append(items)
        if self.fail:
            raise RuntimeError("simulated view batch encode failure")
        return self.inner.encode_texts(items)


def test_worker_incremental_views_prune_and_atomic_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = make_home(tmp_path)
    text_enc = RecordingTextEncoder()
    with harness(home, encoders=EncoderSet(text_enc, FakeImageEncoder()), start_worker=False) as (ctx, main, files):
        line1_only = "首段摘要内容定长标记。" * 30
        assert len(line1_only) > 220
        long_desc = line1_only + "\n" + "细节镜头说明与光线构图补充。" * 40
        asset = create_image(
            main,
            files,
            data=image_bytes(color=(10, 20, 30)),
            caption="工作台静物",
            description=long_desc,
            tags=["室内"],
        )["asset"]
        aid = asset["asset_id"]
        conn = connect(ctx.db_path)
        try:
            row = get_asset_row(conn, aid)
            assert row is not None
            worker = ctx.services.vectors.worker
            text_enc.batches.clear()
            worker._process_text(conn, row)
            expected_keys = set(compose_view_texts(ctx.services.assets._compose_values(row), ["室内"]))
            assert len(text_enc.batches) == 1 and len(text_enc.batches[0]) == len(expected_keys)
            hashes1 = load_embedding_hashes(conn, aid, "text", text_enc.model_name)
            assert set(hashes1) == expected_keys

            _upsert(conn, aid, "old-model", [0.1] * 16, "old")
            _upsert(conn, aid, text_enc.model_name, [0.1] * 16, "bad", view="detail:9")
            text_enc.batches.clear()
            worker._process_text(conn, row)
            assert text_enc.batches == []
            hashes2 = load_embedding_hashes(conn, aid, "text", text_enc.model_name)
            assert set(hashes2) == expected_keys
            assert not has_other_model_embeddings(conn, aid, "text", text_enc.model_name)

            # 只改后段：full 文本不变，仅 detail 视图哈希变化
            new_desc = line1_only + "\n" + ("全新细节片段替换原后段描述内容。" * 35)
            conn.execute("UPDATE assets SET description=? WHERE asset_id=?", (new_desc, aid))
            conn.commit()
            row2 = get_asset_row(conn, aid)
            assert row2 is not None
            text_enc.batches.clear()
            worker._process_text(conn, row2)
            assert len(text_enc.batches) == 1 and len(text_enc.batches[0]) < len(expected_keys)
            hashes3 = load_embedding_hashes(conn, aid, "text", text_enc.model_name)
            assert hashes3["full"] == hashes2["full"] and hashes3["detail:0"][2] != hashes2["detail:0"][2]

            # 批次失败无半量写入
            conn.execute("DELETE FROM asset_embeddings WHERE asset_id=? AND view='keyword'", (aid,))
            conn.execute("UPDATE asset_embeddings SET text_hash='stale' WHERE asset_id=? AND view='summary'", (aid,))
            conn.commit()
            row3 = get_asset_row(conn, aid)
            assert row3 is not None
            before_fail = load_embedding_hashes(conn, aid, "text", text_enc.model_name)
            text_enc.fail = True
            worker._process_text(conn, row3)
            text_enc.fail = False
            assert load_embedding_hashes(conn, aid, "text", text_enc.model_name) == before_fail
            fail_row = conn.execute(
                "SELECT error FROM vector_failures WHERE asset_id=? AND modality='text'", (aid,)
            ).fetchone()
            assert fail_row is not None and "views=" in fail_row["error"]

            class BadShape:
                model_name = text_enc.model_name

                def encode_texts(self, texts: Any) -> Any:
                    return np.ones((1, 16), dtype=np.float32)

            monkeypatch.setattr(worker.provider, "text_encoder", lambda: BadShape())
            worker._process_text(conn, row3)
            assert load_embedding_hashes(conn, aid, "text", text_enc.model_name) == before_fail

            class ZeroVec:
                model_name = text_enc.model_name

                def encode_texts(self, texts: Any) -> Any:
                    return np.zeros((len(texts), 16), dtype=np.float32)

            monkeypatch.setattr(worker.provider, "text_encoder", lambda: ZeroVec())
            worker._process_text(conn, row3)
            assert load_embedding_hashes(conn, aid, "text", text_enc.model_name) == before_fail
        finally:
            conn.close()


def test_worker_image_prune_and_update_invalidation_beyond_compose_quota(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder()), start_worker=False) as (
        ctx,
        main,
        files,
    ):
        asset = create_image(main, files, data=image_bytes(), caption="初始标题")["asset"]
        conn = connect(ctx.db_path)
        try:
            _upsert(conn, asset["asset_id"], "old-img", [0.1] * 16, "o", modality="image")
            row = get_asset_row(conn, asset["asset_id"])
            assert row is not None
            ctx.services.vectors.worker._process_image(conn, row)
            img_models = {
                r[0]
                for r in conn.execute("SELECT DISTINCT model FROM asset_embeddings WHERE modality='image'").fetchall()
            }
            assert img_models == {"chinese-clip-vit-b16"}
        finally:
            conn.close()

    with harness(make_home(tmp_path / "upd"), encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder())) as (
        ctx2,
        main2,
        files2,
    ):
        base_d = "前" * 220 + "旧后段细节" * 40
        a = create_image(main2, files2, caption="后段修改测试", description=base_d)["asset"]
        assert ctx2.services.vectors.wait_idle(5.0)
        new_d = "前" * 220 + "新后段细节" * 40
        patched = tool_ok(main2, "update_asset", {"asset_id": a["asset_id"], "description": new_d})
        assert patched["vector_status"]["text"] == "pending"
        assert ctx2.services.vectors.wait_idle(5.0)
        assert tool_ok(main2, "get_asset", {"asset_id": a["asset_id"]})["vector_status"]["text"] == "ready"


def test_multiview_merge_and_cache_helpers(tmp_path: Path) -> None:
    extra = LoadedVectors(["b", "c"], np.array([[1.0, 0.0], [0.7, 0.7]], dtype=np.float32))
    q = np.array([1.0, 0.0], dtype=np.float32)
    merged = merge_text_route_ids(
        ["a", "b"],
        {"a": 0.99, "b": 0.4},
        {"detail:0": extra},
        q,
        None,
        None,
        route_k=10,
        multiview_enabled=True,
    )
    assert merged == ("b", "a", "c")
    assert merge_text_route_ids(["a", "b"], {}, {}, q, None, None, route_k=10, multiview_enabled=False) == ("a", "b")
    assert merge_text_route_ids(["a", "b"], {}, {}, None, None, None, route_k=1, multiview_enabled=True) == ("a",)

    vs = build_view_score_map({"a": 0.9, "c": 0.1}, {"detail:0": extra}, q, ["a", "b", "c"])
    assert vs["full"] == {"a": 0.9, "c": 0.1} and set(vs["detail:0"]) == {"b", "c"}
    assert build_view_score_map({"a": 0.9}, {"detail:0": extra}, None, ["a"]) == {"full": {"a": 0.9}}

    db = tmp_path / "empty.db"
    migrate(db)
    conn = connect(db)
    try:
        assert load_extra_text_views(VectorCache(), conn, "m", multiview_enabled=True) == {}
        assert load_extra_text_views(VectorCache(), conn, "m", multiview_enabled=False) == {}
    finally:
        conn.close()


class _QueryCounterText(FakeTextEncoder):
    def __init__(self) -> None:
        super().__init__()
        self.text_batches = 0

    def encode_texts(self, texts: Any) -> Any:
        self.text_batches += 1
        return super().encode_texts(texts)


def test_online_multiview_recall_single_query_encode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    text_enc = _QueryCounterText()
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(text_enc, FakeImageEncoder())) as (ctx, main, files):
        # line1 只命中 FakeTextEncoder 第 0 组（橘猫），查询「海边」只命中第 1 组，
        # 两组在 16 维向量空间正交 → full 视图余弦严格为 0（不进 positive_only Top200），detail 视图为 1.0。
        line1 = "橘猫窗台静物陈设与白色瓷杯。" * 18
        assert len(line1) > 240
        desc = line1 + "\n" + "海边日落沙滩波光粼粼的远景画面。" * 10
        target = create_image(
            main,
            files,
            data=image_bytes(color=(90, 10, 10)),
            caption="窗台桌面白瓷杯",
            description=desc,
            tags=["静物"],
        )["asset"]
        assert ctx.services.vectors.wait_idle(5.0)

        text_enc.text_batches = 0
        r_multi, d_multi = ctx.services.search.search_with_diagnostics(host_principal(), {"query": "海边"})
        assert text_enc.text_batches == 1, "多视图合并不得增加查询编码次数"
        assert len(d_multi["route_ranks"].get("text", {})) <= ROUTE_K
        in_text_multi = target["asset_id"] in d_multi["route_ranks"].get("text", {})

        monkeypatch.setattr(retr_constants, "MULTIVIEW_ENABLED", False)
        text_enc.text_batches = 0
        _r_single, d_single = ctx.services.search.search_with_diagnostics(host_principal(), {"query": "海边"})
        assert text_enc.text_batches == 1
        in_text_single = target["asset_id"] in d_single["route_ranks"].get("text", {})
        assert in_text_multi is True and in_text_single is False
        _ = r_multi


def test_link_or_copy_dir_entity_copy_and_multiview_coverage(tmp_path: Path) -> None:
    src = tmp_path / "src_model"
    src.mkdir()
    (src / "model.onnx").write_bytes(b"onnx-bytes")
    dst = tmp_path / "dst_model"
    _link_or_copy_dir(src, dst)
    assert not dst.is_symlink() and (dst / "model.onnx").read_bytes() == b"onnx-bytes"
    (dst / "stale.txt").write_text("old", encoding="utf-8")
    _link_or_copy_dir(src, dst)
    assert (dst / "model.onnx").exists() and not (dst / "stale.txt").exists()

    h = make_home(tmp_path / "eval_home")
    ctx = build_context(
        h,
        encoders=EncoderSet(FakeTextEncoder(), FakeImageEncoder()),
        start_worker=False,
        start_maintenance=False,
    )
    try:
        insert_fixture_assets(ctx, ObjectStore(ctx.objects_root), host_principal())
        summary = ensure_selected_vectors_ready(ctx, source_objects_root=ctx.objects_root, check_multiview=True)
        assert summary["text_coverage"] == 1.0 and summary["text_view_coverage"]
        assert all(item["coverage"] == 1.0 for item in summary["text_view_coverage"].values())
        summary_off = ensure_selected_vectors_ready(ctx, source_objects_root=ctx.objects_root, check_multiview=False)
        assert summary_off["text_view_coverage"] == {}
    finally:
        ctx.close()
