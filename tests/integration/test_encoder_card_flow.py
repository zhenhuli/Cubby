"""模型可插拔集成测试：前缀编码、模型指纹哈希、切换模型触发重算（docs/05 §4）。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from cubby_library.embedding.compose import image_source_hash, text_hash
from cubby_library.embedding.provider import EncoderSet
from cubby_library.storage.assets import get_asset_row, get_asset_tags, list_asset_ids
from cubby_library.storage.db import connect
from tests.fake_encoders import FakeImageEncoder, FakeTextEncoder, composed_text_for
from tests.helpers import create_image, harness, image_bytes, make_home, tool_ok

FloatArray = NDArray[np.float32]


class PrefixedTextEncoder:
    def __init__(
        self,
        model_name: str = "bge-small-zh-v1.5",
        *,
        query_prefix: str = "",
        passage_prefix: str = "",
        hash_key: str | None = None,
    ) -> None:
        self.inner = FakeTextEncoder(model_name)
        self.model_name = model_name
        if query_prefix:
            self.query_prefix = query_prefix
        if passage_prefix:
            self.passage_prefix = passage_prefix
        if hash_key:
            self.hash_key = hash_key
        self.seen: list[str] = []

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        self.seen.extend(texts)
        return self.inner.encode_texts(texts)


class PrefixedImageEncoder:
    def __init__(
        self, model_name: str = "chinese-clip-vit-b16", *, query_prefix: str = "", hash_key: str | None = None
    ) -> None:
        self.inner = FakeImageEncoder(model_name)
        self.model_name = model_name
        if query_prefix:
            self.query_prefix = query_prefix
        if hash_key:
            self.hash_key = hash_key
        self.seen_texts: list[str] = []

    def encode_texts(self, texts: Sequence[str]) -> FloatArray:
        self.seen_texts.extend(texts)
        return self.inner.encode_texts(texts)

    def encode_images(self, images: Sequence[Any]) -> FloatArray:
        return self.inner.encode_images(images)


def _stored_rows(home: Path) -> list[dict[str, Any]]:
    conn = connect(home / "data" / "library.db")
    try:
        rows = conn.execute(
            "SELECT asset_id, modality, model, text_hash FROM asset_embeddings "
            "WHERE view='full' ORDER BY asset_id, modality"
        ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


def test_worker_passage_prefix_hash_key_and_search_query_prefix(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    text_encoder = PrefixedTextEncoder(
        query_prefix="query: ",
        passage_prefix="passage: ",
        hash_key="bge-small-zh-v1.5#fp-test",
    )
    image_encoder = PrefixedImageEncoder(query_prefix="photo: ", hash_key="chinese-clip-vit-b16#fp-test")
    with harness(home, encoders=EncoderSet(text_encoder, image_encoder)) as (ctx, main, files):
        asset = create_image(main, files, data=image_bytes(), caption="窗台上的橘猫", tags=["室内", "暖光"])["asset"]
        assert ctx.services.vectors.wait_idle(5.0)
        conn = connect(home / "data" / "library.db")
        try:
            row = get_asset_row(conn, asset["asset_id"])
            assert row is not None
            tags = get_asset_tags(conn, asset["asset_id"])
            composed = composed_text_for(row, tags)
        finally:
            conn.close()
        assert "passage: " + composed in text_encoder.seen

        rows = _stored_rows(home)
        text_row = next(row for row in rows if row["modality"] == "text")
        image_row = next(row for row in rows if row["modality"] == "image")
        assert text_row["model"] == "bge-small-zh-v1.5"
        assert text_row["text_hash"] == text_hash("bge-small-zh-v1.5#fp-test", composed)
        assert image_row["text_hash"] == image_source_hash("chinese-clip-vit-b16#fp-test", asset["asset_key"])

        text_encoder.seen.clear()
        image_encoder.seen_texts.clear()
        tool_ok(main, "search_assets", {"query": "橘猫"})
        assert "query: 橘猫" in text_encoder.seen
        assert "photo: 橘猫" in image_encoder.seen_texts


def test_switching_model_name_reencodes_vectors(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder("bge-small-zh-v1.5"), FakeImageEncoder())) as (
        ctx,
        main,
        files,
    ):
        create_image(main, files, data=image_bytes(), caption="窗台上的橘猫", tags=["室内", "暖光"])
        assert ctx.services.vectors.wait_idle(5.0)
        rows = _stored_rows(home)
        assert {row["model"] for row in rows if row["modality"] == "text"} == {"bge-small-zh-v1.5"}

    config_path = home / "config" / "cubby.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config.setdefault("vector", {})["text_model"] = "multilingual-e5-small"
    config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")

    with harness(home, encoders=EncoderSet(FakeTextEncoder("multilingual-e5-small"), FakeImageEncoder())) as (
        ctx,
        _main,
        _files,
    ):
        assert ctx.services.vectors.wait_idle(5.0)
        composed = _composed_of_only_asset(home)
        rows = _stored_rows(home)
        text_row = next(row for row in rows if row["modality"] == "text")
        assert text_row["model"] == "multilingual-e5-small"
        assert text_row["text_hash"] == text_hash("multilingual-e5-small", composed)
        image_row = next(row for row in rows if row["modality"] == "image")
        assert image_row["model"] == "chinese-clip-vit-b16"


def _composed_of_only_asset(home: Path) -> str:
    conn = connect(home / "data" / "library.db")
    try:
        asset_ids = list_asset_ids(conn)
        assert len(asset_ids) == 1
        row = get_asset_row(conn, asset_ids[0])
        assert row is not None
        return composed_text_for(row, get_asset_tags(conn, asset_ids[0]))
    finally:
        conn.close()


def test_fingerprint_change_reencodes_even_with_same_model_name(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, encoders=EncoderSet(FakeTextEncoder("bge-small-zh-v1.5"), FakeImageEncoder())) as (
        ctx,
        main,
        files,
    ):
        create_image(main, files, data=image_bytes(), caption="窗台上的橘猫", tags=["室内"])
        assert ctx.services.vectors.wait_idle(5.0)
        composed = _composed_of_only_asset(home)
        first = next(row for row in _stored_rows(home) if row["modality"] == "text")
        assert first["text_hash"] == text_hash("bge-small-zh-v1.5", composed)

    second_encoder = PrefixedTextEncoder("bge-small-zh-v1.5", hash_key="bge-small-zh-v1.5#fp2")
    with harness(home, encoders=EncoderSet(second_encoder, FakeImageEncoder())) as (ctx, _main, _files):
        assert ctx.services.vectors.wait_idle(5.0)
        second = next(row for row in _stored_rows(home) if row["modality"] == "text")
        assert second["model"] == "bge-small-zh-v1.5"
        assert second["text_hash"] != first["text_hash"]
        assert second["text_hash"] == text_hash("bge-small-zh-v1.5#fp2", composed)
        assert "窗台上的橘猫" in "".join(second_encoder.seen)
