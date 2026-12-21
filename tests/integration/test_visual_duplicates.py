from __future__ import annotations

from pathlib import Path

from cubby_library.errors import CubbyError
from cubby_library.maintenance import backfill_visual_hashes
from cubby_library.storage.db import connect
from cubby_library.storage.visual_hashes import (
    get_visual_hash,
    list_missing_visual_hashes,
    list_visual_hash_candidates,
    save_visual_hash_for_existing,
)
from cubby_library.visual_hash import VISUAL_HASH_ALGORITHM
from tests.helpers import (
    create_audio,
    create_image,
    create_video,
    harness,
    image_to_bytes,
    make_home,
    patterned_image,
    patterned_image_bytes,
    tool_ok,
    upload_object,
)


def _archive(main: object, asset_id: str) -> None:
    tool_ok(main, "archive_asset", {"asset_id": asset_id})  # type: ignore[arg-type]


def test_image_create_detects_near_duplicate_and_endpoint_lists_it(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    base = patterned_image(1)
    with harness(home, start_worker=False, start_maintenance=False) as (_ctx, main, files):
        first = create_image(main, files, image_to_bytes(base), caption="第一张街景")
        assert first["near_duplicates"] == []
        variant_data = image_to_bytes(base.resize((100, 75)), "JPEG", quality=70)
        variant = create_image(main, files, variant_data, caption="压缩后的街景")
        assert variant["duplicate"] is False
        matches = variant["near_duplicates"]
        assert len(matches) == 1
        assert matches[0]["asset_id"] == first["asset"]["asset_id"]
        assert matches[0]["caption"] == "第一张街景"
        assert matches[0]["media_type"] == "image" and matches[0]["status"] == "active"
        assert 0 <= matches[0]["distance"] <= 12 and matches[0]["similarity"] >= 0.8
        distinct = create_image(main, files, image_to_bytes(patterned_image(2)), caption="另一张街景")
        assert distinct["near_duplicates"] == []
        response = main.get(f"/api/assets/{first['asset']['asset_id']}/near-duplicates")
        assert response.status_code == 200
        payload = response.json()
        assert payload["asset_id"] == first["asset"]["asset_id"]
        assert [item["asset_id"] for item in payload["items"]] == [variant["asset"]["asset_id"]]
        assert payload["items"][0]["similarity"] == matches[0]["similarity"]

        _archive(main, first["asset"]["asset_id"])
        cropped = base.crop((10, 8, 190, 142))
        third = create_image(main, files, image_to_bytes(cropped, "JPEG", quality=65))
        archived = [item for item in third["near_duplicates"] if item["asset_id"] == first["asset"]["asset_id"]]
        assert archived and archived[0]["status"] == "archived"


def test_video_preview_near_duplicate_same_type_and_preview_update(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    base_one, base_two = patterned_image(1), patterned_image(2)
    with harness(home, start_worker=False, start_maintenance=False) as (_ctx, main, files):
        video_one = create_video(
            main, files, data=b"video-a-unique", preview_bytes=image_to_bytes(base_one), caption="视频一"
        )
        assert video_one["near_duplicates"] == []
        image = create_image(main, files, image_to_bytes(base_one), caption="同画面图片")
        assert image["near_duplicates"] == []
        video_two = create_video(
            main,
            files,
            data=b"video-b-unique",
            preview_bytes=image_to_bytes(base_one.resize((100, 75)), "JPEG", quality=70),
            caption="视频二",
        )
        assert [item["asset_id"] for item in video_two["near_duplicates"]] == [video_one["asset"]["asset_id"]]

        issued = upload_object(files, main, "preview", "image/jpeg", image_to_bytes(base_two, "JPEG", quality=85))
        updated = tool_ok(
            main,
            "update_asset",
            {"asset_id": video_two["asset"]["asset_id"], "preview_key": issued["object_key"]},
        )
        assert updated["preview_key"] == issued["object_key"]
        after_update = main.get(f"/api/assets/{video_two['asset']['asset_id']}/near-duplicates").json()
        assert after_update["items"] == []
        video_three = create_video(
            main,
            files,
            data=b"video-c-unique",
            preview_bytes=image_to_bytes(base_two.resize((110, 80)), "JPEG", quality=70),
            caption="视频三",
        )
        assert [item["asset_id"] for item in video_three["near_duplicates"]] == [video_two["asset"]["asset_id"]]


def test_audio_and_invalid_preview_skip_near_hash_and_endpoint_errors(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with harness(home, start_worker=False, start_maintenance=False) as (_ctx, main, files):
        audio = create_audio(main, files, "bgm")
        assert audio["near_duplicates"] == []
        audio_endpoint = main.get(f"/api/assets/{audio['asset']['asset_id']}/near-duplicates")
        assert audio_endpoint.status_code == 200 and audio_endpoint.json()["items"] == []
        bad_video = create_video(
            main, files, data=b"video-bad-preview", preview_bytes=b"not a real image", caption="坏封面视频"
        )
        assert bad_video["near_duplicates"] == []
        bad_endpoint = main.get(f"/api/assets/{bad_video['asset']['asset_id']}/near-duplicates")
        assert bad_endpoint.status_code == 200 and bad_endpoint.json()["items"] == []
        missing = main.get("/api/assets/as_000000000000/near-duplicates")
        assert missing.status_code == 404
        exact = create_image(main, files, patterned_image_bytes(3), caption="精确重复")
        duplicate = create_image(main, files, patterned_image_bytes(3), caption="精确重复二")
        assert duplicate["duplicate"] is True and duplicate["near_duplicates"] == []
        assert exact["asset"]["asset_id"] == duplicate["asset"]["asset_id"]


def test_visual_hash_storage_backfill_and_fallback(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    base_one = patterned_image(1)
    with harness(home, start_worker=False, start_maintenance=False) as (ctx, main, files):
        first = create_image(main, files, image_to_bytes(base_one), caption="存量图一")
        second = create_image(main, files, image_to_bytes(patterned_image(2)), caption="存量图二")
        variant = create_image(
            main, files, image_to_bytes(base_one.resize((100, 75)), "JPEG", quality=70), caption="存量近重复"
        )
        audio = create_audio(main, files, "bgm")
        bad_video = create_video(main, files, data=b"video-bad-2", preview_bytes=b"broken cover")
        first_id = first["asset"]["asset_id"]
        second_id = second["asset"]["asset_id"]
        conn = connect(ctx.db_path)
        try:
            candidates = list_visual_hash_candidates(conn, media_type="image", algorithm=VISUAL_HASH_ALGORITHM)
            assert {c.asset_id for c in candidates} == {first_id, second_id, variant["asset"]["asset_id"]}
            assert list_visual_hash_candidates(conn, media_type="audio", algorithm=VISUAL_HASH_ALGORITHM) == []
            assert get_visual_hash(conn, bad_video["asset"]["asset_id"], VISUAL_HASH_ALGORITHM) is None
            assert list_missing_visual_hashes(conn, algorithm=VISUAL_HASH_ALGORITHM, limit=0) == []
            assert (
                save_visual_hash_for_existing(
                    conn,
                    asset_id="as_000000000000",
                    algorithm=VISUAL_HASH_ALGORITHM,
                    hash_value="0" * 16,
                    source_key="images/2026/01/aaaaaaaaaaaa.png",
                )
                is False
            )
            assert (
                save_visual_hash_for_existing(
                    conn,
                    asset_id=audio["asset"]["asset_id"],
                    algorithm=VISUAL_HASH_ALGORITHM,
                    hash_value="0" * 16,
                    source_key="audios/2026/01/aaaaaaaaaaaa.mp3",
                )
                is False
            )
            assert (
                save_visual_hash_for_existing(
                    conn,
                    asset_id=first_id,
                    algorithm=VISUAL_HASH_ALGORITHM,
                    hash_value="0" * 16,
                    source_key="images/2026/01/aaaaaaaaaaaa.png",
                )
                is False
            )
            # 删除哈希模拟升级前的存量资产；接口按需现算，维护任务随后补齐入库。
            conn.execute(
                "DELETE FROM asset_visual_hashes WHERE asset_id IN (?, ?)", (first_id, bad_video["asset"]["asset_id"])
            )
            conn.commit()
            assert get_visual_hash(conn, first_id, VISUAL_HASH_ALGORITHM) is None
            pending = list_missing_visual_hashes(conn, algorithm=VISUAL_HASH_ALGORITHM, limit=10)
            assert {item.asset_id for item in pending} >= {first_id, bad_video["asset"]["asset_id"]}
        finally:
            conn.close()
        fallback = main.get(f"/api/assets/{first_id}/near-duplicates")
        assert fallback.status_code == 200
        assert [item["asset_id"] for item in fallback.json()["items"]] == [variant["asset"]["asset_id"]]
        conn = connect(ctx.db_path)
        try:
            assert get_visual_hash(conn, first_id, VISUAL_HASH_ALGORITHM) is None
        finally:
            conn.close()
        # 缺失对象跳过，不阻断维护；坏封面重算为空串并记为已处理。
        (ctx.objects_root / first["asset"]["asset_key"]).unlink()
        updated = backfill_visual_hashes(ctx.db_path, ctx.objects_root)
        assert updated == 1
        conn = connect(ctx.db_path)
        try:
            row = conn.execute(
                "SELECT hash, source_key FROM asset_visual_hashes WHERE asset_id=?",
                (bad_video["asset"]["asset_id"],),
            ).fetchone()
            assert row is not None and row["hash"] == ""
            pending_after = list_missing_visual_hashes(conn, algorithm=VISUAL_HASH_ALGORITHM, limit=10)
            assert [item.asset_id for item in pending_after] == [first_id]
        finally:
            conn.close()
        assert backfill_visual_hashes(ctx.db_path, ctx.objects_root) == 0
        # 素材对象消失后，近重复查询回退现算失败也不报错。
        gone = main.get(f"/api/assets/{first_id}/near-duplicates")
        assert gone.status_code == 200 and gone.json()["items"] == []


def test_visual_hash_storage_errors_on_closed_connection(tmp_path: Path) -> None:
    from cubby_library.storage.visual_hashes import (
        list_visual_hash_candidates,
        upsert_visual_hash,
    )
    from cubby_library.visual_hash import hamming_distance

    home = make_home(tmp_path)
    with harness(home, start_worker=False, start_maintenance=False) as (ctx, main, files):
        created = create_image(main, files, patterned_image_bytes(1), caption="关闭连接测试")
        conn = connect(ctx.db_path)
        conn.close()
        for call in (
            lambda: upsert_visual_hash(
                conn,
                asset_id=created["asset"]["asset_id"],
                algorithm=VISUAL_HASH_ALGORITHM,
                hash_value="0" * 16,
                source_key="images/2026/01/aaaaaaaaaaaa.png",
            ),
            lambda: get_visual_hash(conn, created["asset"]["asset_id"], VISUAL_HASH_ALGORITHM),
            lambda: list_visual_hash_candidates(conn, media_type="image", algorithm=VISUAL_HASH_ALGORITHM),
            lambda: list_missing_visual_hashes(conn, algorithm=VISUAL_HASH_ALGORITHM, limit=1),
            lambda: save_visual_hash_for_existing(
                conn,
                asset_id=created["asset"]["asset_id"],
                algorithm=VISUAL_HASH_ALGORITHM,
                hash_value="0" * 16,
                source_key="images/2026/01/aaaaaaaaaaaa.png",
            ),
        ):
            try:
                call()
            except CubbyError as exc:
                assert exc.code == "STORAGE_ERROR"
            else:
                raise AssertionError("closed connection should raise STORAGE_ERROR")
        assert hamming_distance("0" * 16, "1" + "0" * 15) == 1
        assert patterned_image(1).size == (200, 150)
