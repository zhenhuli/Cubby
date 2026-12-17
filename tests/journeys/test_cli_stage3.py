from __future__ import annotations

import contextlib
import json
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import uvicorn

from cubby_library.interfaces.cli import main
from cubby_library.interfaces.context import build_context
from cubby_library.interfaces.file_channel import create_file_app
from cubby_library.interfaces.rest.app import create_app
from tests.helpers import DEFAULT_DESCRIPTION, image_bytes, make_home, write_config


def _free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


class _LiveServer:
    def __init__(self, app: Any, port: int) -> None:
        self.server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False)
        )
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def start(self) -> None:
        self.thread.start()
        deadline = time.time() + 10
        while time.time() < deadline:
            if self.server.started:
                return
            time.sleep(0.01)
        raise RuntimeError("uvicorn server failed to start")

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


@contextlib.contextmanager
def _servers(home: Path) -> Iterator[tuple[int, int]]:
    main_port = _free_port()
    file_port = _free_port()
    write_config(
        home,
        {
            "server": {
                "host": "127.0.0.1",
                "port": main_port,
                "file_port": file_port,
                "open_browser": False,
            }
        },
    )
    context = build_context(home)
    main_server = _LiveServer(create_app(context=context), main_port)
    file_server = _LiveServer(create_file_app(context=context), file_port)
    main_server.start()
    file_server.start()
    try:
        yield main_port, file_port
    finally:
        main_server.stop()
        file_server.stop()
        context.close()


def _run(argv: list[str], capsys: Any) -> tuple[int, str, str]:
    code = main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_cli_doctor_pass_warn_and_fail(tmp_path: Path, capsys: Any) -> None:
    home = make_home(tmp_path)
    port = _free_port()
    file_port = _free_port()
    write_config(
        home,
        {
            "server": {
                "host": "127.0.0.1",
                "port": port,
                "file_port": file_port,
                "open_browser": False,
            }
        },
    )
    code, out, err = _run(["doctor", "--home", str(home)], capsys)
    assert code == 0 and not err
    assert "[PASS]" in out and "[WARN]" in out and "[FAIL]" not in out
    assert "文本模型" in out and "cubby models pull text" in out
    code_json, out_json, _ = _run(["doctor", "--home", str(home), "--json"], capsys)
    assert code_json == 0
    report = json.loads(out_json)
    assert report["ok"] is True
    statuses = {item["name"]: item["status"] for item in report["checks"]}
    assert statuses["Python 版本"] == "PASS" and statuses["端口可用性"] == "PASS"
    assert statuses["文本模型"] == "WARN"

    occupied = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    occupied.bind(("127.0.0.1", port))
    occupied.listen(1)
    try:
        code_busy, out_busy, _ = _run(["doctor", "--home", str(home)], capsys)
        assert code_busy == 1 and "[FAIL] 端口可用性" in out_busy
    finally:
        occupied.close()

    bad_home = tmp_path / "badhome"
    (bad_home / "config").mkdir(parents=True)
    (bad_home / "config" / "cubby.json").write_text("{bad", encoding="utf-8")
    code_bad, out_bad, _ = _run(["doctor", "--home", str(bad_home)], capsys)
    assert code_bad == 1 and "配置加载" in out_bad

    vector_off_home = make_home(tmp_path / "voff")
    write_config(
        vector_off_home, {"vector": {"mode": "off"}, "server": {"port": _free_port(), "file_port": _free_port()}}
    )
    code_off, out_off, _ = _run(["doctor", "--home", str(vector_off_home)], capsys)
    assert code_off == 0 and "vector.mode=off" in out_off


def test_cli_upload_download_journey(tmp_path: Path, capsys: Any, monkeypatch: Any) -> None:
    home = make_home(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    image_file = work / "cat.png"
    image_data = image_bytes("PNG", (48, 36))
    image_file.write_bytes(image_data)
    transcript_file = work / "script.txt"
    transcript_file.write_text("大家好，这是语音逐字稿。", encoding="utf-8")
    with _servers(home) as (_main_port, _file_port):
        args = [
            "upload",
            str(image_file),
            "--caption",
            "窗台橘猫",
            "--description",
            DEFAULT_DESCRIPTION,
            "--tags",
            "猫,室内",
            "--extra-keywords",
            "橘猫,阳光",
            "--attributes",
            "景别=中景",
            "--attributes",
            "色调=暖",
            "--batch-id",
            "b1",
            "--json",
            "--home",
            str(home),
        ]
        code, out, err = _run(args, capsys)
        assert code == 0, err
        created = json.loads(out)
        asset = created["asset"]
        assert asset["media_type"] == "image" and asset["owner"] == "本机"
        assert asset["technical"]["source_filename"] == "cat.png"
        assert asset["technical"]["width"] == 48 and asset["technical"]["height"] == 36
        assert asset["tags"] == ["猫", "室内"] and asset["extra_keywords"] == ["橘猫", "阳光"]
        assert asset["attributes"] == {"景别": "中景", "色调": "暖"}
        assert asset["batch_id"] == "b1"
        asset_id = asset["asset_id"]

        code_dup, out_dup, _ = _run(args, capsys)
        assert code_dup == 0
        duplicate = json.loads(out_dup)
        assert duplicate["duplicate"] is True and duplicate["asset"]["asset_id"] == asset_id

        code_text, out_text, _ = _run([arg for arg in args if arg != "--json"], capsys)
        assert code_text == 0 and "已存在相同内容" in out_text

        download_dir = work / "downloads"
        target = download_dir / "copy.png"
        code_dl, out_dl, err_dl = _run(["download", asset_id, "-o", str(target), "--json", "--home", str(home)], capsys)
        assert code_dl == 0, err_dl
        download_body = json.loads(out_dl)
        assert download_body["variant"] == "original" and target.read_bytes() == image_data
        assert download_body["saved_to"] == str(target)
        code_exists, _, err_exists = _run(["download", asset_id, "-o", str(target), "--home", str(home)], capsys)
        assert code_exists == 1 and "目标文件已存在" in err_exists
        code_force, out_force, _ = _run(
            ["download", asset_id, "-o", str(target), "--force", "--home", str(home)], capsys
        )
        assert code_force == 0 and "已下载" in out_force

        preview_file = work / "cover.jpg"
        preview_data = image_bytes("JPEG", (32, 24))
        preview_file.write_bytes(preview_data)
        proxy_file = work / "proxy.mp4"
        proxy_data = b"\x00\x00\x00\x18ftypmp42" + b"\x21" * 40
        proxy_file.write_bytes(proxy_data)
        video_file = work / "clip.mp4"
        video_file.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x22" * 50)
        code_v, out_v, err_v = _run(
            [
                "upload",
                str(video_file),
                "--preview",
                str(preview_file),
                "--proxy",
                str(proxy_file),
                "--duration",
                "6.5",
                "--width",
                "1280",
                "--height",
                "720",
                "--caption",
                "视频片段",
                "--description",
                DEFAULT_DESCRIPTION,
                "--tags",
                "视频,片段",
                "--json",
                "--home",
                str(home),
            ],
            capsys,
        )
        assert code_v == 0, err_v
        video = json.loads(out_v)["asset"]
        assert video["category"] == "clip" and video["technical"]["duration"] == 6.5
        assert video["preview_key"] and video["proxy_key"]
        preview_target = work / "cover-out.jpg"
        code_p, _out_p, err_p = _run(
            ["download", video["asset_id"], "--variant", "preview", "-o", str(preview_target), "--home", str(home)],
            capsys,
        )
        assert code_p == 0, err_p
        assert preview_target.read_bytes() == preview_data
        proxy_target = work / "proxy-out.mp4"
        code_pr, _out_pr, err_pr = _run(
            ["download", video["asset_id"], "--variant", "proxy", "-o", str(proxy_target), "--home", str(home)],
            capsys,
        )
        assert code_pr == 0, err_pr
        assert proxy_target.read_bytes() == proxy_data

        (work / "src").mkdir()
        audio_file = work / "src" / "talk.mp3"
        audio_file.write_bytes(b"ID3" + b"\x23" * 80)
        code_a, out_a, err_a = _run(
            [
                "upload",
                str(audio_file),
                "--category",
                "voice",
                "--duration",
                "12.5",
                "--transcript-file",
                str(transcript_file),
                "--caption",
                "语音旁白",
                "--description",
                DEFAULT_DESCRIPTION,
                "--tags",
                "旁白,语音",
                "--json",
                "--home",
                str(home),
            ],
            capsys,
        )
        assert code_a == 0, err_a
        audio = json.loads(out_a)["asset"]
        assert audio["category"] == "voice" and audio["transcript"] == "大家好,这是语音逐字稿。"
        code_audio_dl, _out_a2, _err_a2 = _run(
            ["download", audio["asset_id"], "--variant", "preview", "--home", str(home)],
            capsys,
        )
        assert code_audio_dl == 1

        monkeypatch.chdir(work)
        code_default, out_default, _ = _run(["download", audio["asset_id"], "--home", str(home)], capsys)
        assert code_default == 0 and "已下载" in out_default
        assert (work / "talk.mp3").read_bytes() == audio_file.read_bytes()


def test_cli_upload_validation_and_connection_errors(tmp_path: Path, capsys: Any) -> None:
    home = make_home(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    with _servers(home):
        missing = _run(
            [
                "upload",
                str(work / "none.png"),
                "--caption",
                "x",
                "--description",
                "y",
                "--tags",
                "z",
                "--home",
                str(home),
            ],
            capsys,
        )
        assert missing[0] == 1 and "输入文件不存在" in missing[2]
        unknown_ext = work / "file.txt"
        unknown_ext.write_text("hello", encoding="utf-8")
        bad_ext = _run(
            [
                "upload",
                str(unknown_ext),
                "--caption",
                "标题",
                "--description",
                DEFAULT_DESCRIPTION,
                "--tags",
                "a",
                "--home",
                str(home),
            ],
            capsys,
        )
        assert bad_ext[0] == 1 and "错误" in bad_ext[2]
        image_file = work / "a.png"
        image_file.write_bytes(image_bytes())
        mismatch = _run(
            [
                "upload",
                str(image_file),
                "--media-type",
                "video",
                "--caption",
                "标题",
                "--description",
                DEFAULT_DESCRIPTION,
                "--tags",
                "a",
                "--home",
                str(home),
            ],
            capsys,
        )
        assert mismatch[0] == 1
        image_duration = _run(
            [
                "upload",
                str(image_file),
                "--duration",
                "2",
                "--caption",
                "标题",
                "--description",
                DEFAULT_DESCRIPTION,
                "--tags",
                "a",
                "--home",
                str(home),
            ],
            capsys,
        )
        assert image_duration[0] == 1
        bad_attr = _run(
            [
                "upload",
                str(image_file),
                "--attributes",
                "bad",
                "--caption",
                "标题",
                "--description",
                DEFAULT_DESCRIPTION,
                "--tags",
                "a",
                "--home",
                str(home),
            ],
            capsys,
        )
        assert bad_attr[0] == 1
        missing_transcript = _run(
            [
                "upload",
                str(image_file),
                "--transcript-file",
                str(work / "none.txt"),
                "--caption",
                "标题",
                "--description",
                DEFAULT_DESCRIPTION,
                "--tags",
                "a",
                "--home",
                str(home),
            ],
            capsys,
        )
        assert missing_transcript[0] == 1
        image_preview = _run(
            [
                "upload",
                str(image_file),
                "--preview",
                str(image_file),
                "--caption",
                "标题",
                "--description",
                DEFAULT_DESCRIPTION,
                "--tags",
                "a",
                "--home",
                str(home),
            ],
            capsys,
        )
        assert image_preview[0] == 1
        video_file = work / "v.mp4"
        video_file.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x24" * 20)
        missing_duration = _run(
            [
                "upload",
                str(video_file),
                "--preview",
                str(image_file),
                "--caption",
                "标题",
                "--description",
                DEFAULT_DESCRIPTION,
                "--tags",
                "a",
                "--home",
                str(home),
            ],
            capsys,
        )
        assert missing_duration[0] == 1
        missing_preview = _run(
            [
                "upload",
                str(video_file),
                "--duration",
                "2",
                "--width",
                "100",
                "--height",
                "100",
                "--caption",
                "标题",
                "--description",
                DEFAULT_DESCRIPTION,
                "--tags",
                "a",
                "--home",
                str(home),
            ],
            capsys,
        )
        assert missing_preview[0] == 1
        audio_file = work / "a.mp3"
        audio_file.write_bytes(b"ID3" + b"\x25" * 20)
        audio_missing_duration = _run(
            [
                "upload",
                str(audio_file),
                "--caption",
                "标题",
                "--description",
                DEFAULT_DESCRIPTION,
                "--tags",
                "a",
                "--home",
                str(home),
            ],
            capsys,
        )
        assert audio_missing_duration[0] == 1
        audio_width = _run(
            [
                "upload",
                str(audio_file),
                "--duration",
                "2",
                "--width",
                "10",
                "--caption",
                "标题",
                "--description",
                DEFAULT_DESCRIPTION,
                "--tags",
                "a",
                "--home",
                str(home),
            ],
            capsys,
        )
        assert audio_width[0] == 1
        preview_not_image = _run(
            [
                "upload",
                str(audio_file),
                "--duration",
                "2",
                "--preview",
                str(audio_file),
                "--caption",
                "标题",
                "--description",
                DEFAULT_DESCRIPTION,
                "--tags",
                "a",
                "--home",
                str(home),
            ],
            capsys,
        )
        assert preview_not_image[0] == 1
    closed_port = _free_port()
    offline = _run(
        [
            "upload",
            str(image_file),
            "--caption",
            "标题",
            "--description",
            DEFAULT_DESCRIPTION,
            "--tags",
            "a",
            "--server",
            f"http://127.0.0.1:{closed_port}",
            "--home",
            str(home),
        ],
        capsys,
    )
    assert offline[0] == 1 and "无法连接" in offline[2]
