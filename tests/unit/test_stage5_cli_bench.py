"""阶段 5 单元测试：CLI 启动提示/自动打开浏览器、启动脚本与 bench 基准脚本。"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from cubby_library.interfaces import cli

ROOT = Path(__file__).resolve().parents[2]


def _load_bench() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("cubby_bench_script", ROOT / "scripts" / "bench.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_startup_prints_local_lan_and_mcp(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    monkeypatch.setattr(cli, "_lan_addresses", lambda: ["192.168.1.10"])
    cli._print_startup("127.0.0.1", 8765, 8766)
    output = capsys.readouterr().out
    assert "127.0.0.1:8765" in output and "8766" in output and "/mcp" in output
    assert "主服务：" in output
    cli._print_startup("0.0.0.0", 8765, 8766, public_host="cubby.example:8765")
    lan_output = capsys.readouterr().out
    assert "局域网访问：http://192.168.1.10:8765/" in lan_output
    assert "公开访问：http://cubby.example:8765/" in lan_output
    assert "本机 http://127.0.0.1:8765/" in lan_output
    monkeypatch.setattr(cli, "_lan_addresses", lambda: [])
    cli._print_startup("0.0.0.0", 8765, 8766)
    assert "请使用本机局域网 IP" in capsys.readouterr().out


def test_browser_url_scheduling_and_open_browser_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    assert cli._browser_url("127.0.0.1", 8765) == "http://127.0.0.1:8765/"
    assert cli._browser_url("0.0.0.0", 8765) == "http://127.0.0.1:8765/"
    assert cli._browser_url("::", 8765) == "http://127.0.0.1:8765/"
    opened: list[str] = []
    monkeypatch.setattr(cli.webbrowser, "open", lambda url: opened.append(url) or True)
    timer = cli._schedule_browser("http://127.0.0.1:8765/", delay=0.01)
    timer.join(timeout=2.0)
    assert opened == ["http://127.0.0.1:8765/"]
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: False)
    config = types.SimpleNamespace(server=types.SimpleNamespace(open_browser=True, host="127.0.0.1", port=8765))
    assert cli._maybe_open_browser(config) is None  # type: ignore[arg-type]
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True)
    config_off = types.SimpleNamespace(server=types.SimpleNamespace(open_browser=False, host="127.0.0.1", port=8765))
    assert cli._maybe_open_browser(config_off) is None  # type: ignore[arg-type]
    captured: list[str] = []
    monkeypatch.setattr(cli, "_schedule_browser", lambda url, delay=0.8: captured.append(url))
    result = cli._maybe_open_browser(config)  # type: ignore[arg-type]
    assert result is None and captured == ["http://127.0.0.1:8765/"]


def test_launchers_and_dev_scripts_exist_and_are_cross_platform() -> None:
    local_cmd = (ROOT / "launchers" / "start-local.cmd").read_text(encoding="utf-8")
    lan_cmd = (ROOT / "launchers" / "start-lan.cmd").read_text(encoding="utf-8")
    local_sh = (ROOT / "launchers" / "start-local.command").read_text(encoding="utf-8")
    lan_sh = (ROOT / "launchers" / "start-lan.command").read_text(encoding="utf-8")
    dev_cmd = (ROOT / "scripts" / "dev-env.cmd").read_text(encoding="utf-8")
    dev_sh = (ROOT / "scripts" / "dev-env.sh").read_text(encoding="utf-8")
    for content in (local_cmd, lan_cmd, local_sh, lan_sh):
        assert "Python 3.11" in content
        assert "python -m cubby_library serve" in content or "python3 -m cubby_library serve" in content
    assert "--host 127.0.0.1 --port 8765 --file-port 8766" in local_cmd
    assert "--host 0.0.0.0 --port 8765 --file-port 8766" in lan_cmd
    assert "--host 127.0.0.1 --port 8765 --file-port 8766" in local_sh
    assert "--host 0.0.0.0 --port 8765 --file-port 8766" in lan_sh
    for content in (dev_cmd, dev_sh):
        assert "CUBBY_HOME" in content and "8865" in content and "8866" in content and "dev-env" in content
    assert local_sh.startswith("#!/usr/bin/env bash") and lan_sh.startswith("#!/usr/bin/env bash")
    assert dev_sh.startswith("#!/usr/bin/env bash")


def test_windows_batch_scripts_use_crlf_without_bom() -> None:
    cmd_files = [
        *sorted((ROOT / "launchers").glob("*.cmd")),
        *sorted((ROOT / "scripts").glob("*.cmd")),
    ]
    assert cmd_files
    for path in cmd_files:
        data = path.read_bytes()
        data.decode("utf-8")
        assert not data.startswith(b"\xef\xbb\xbf"), path
        assert b"\r\n" in data, path
        assert b"\n" not in data.replace(b"\r\n", b""), path
    attrs = (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
    assert "*.cmd text eol=crlf" in attrs


def test_bench_p95_and_smoke_run() -> None:
    bench = _load_bench()
    assert bench._p95([]) == 0.0
    assert bench._p95([1.0, 2.0, 3.0, 4.0, 5.0]) == 4.8 or bench._p95([1.0, 2.0, 3.0, 4.0, 5.0]) == 5.0
    assert bench._rss_mb() > 0.0
    assert len(bench.VECTOR_POOL) == 256 and len(bench.VECTOR_POOL[0]) == bench.DIM * 4
    enc = bench.BenchTextEncoder().encode_texts(["测试"])
    assert enc.shape == (1, bench.DIM)
    assert abs(float((enc**2).sum()) - 1.0) < 1e-4
    args = types.SimpleNamespace(
        mode="fake",
        assets=60,
        models_from=str(ROOT / "dev-env" / "models"),
        concurrency_seconds=0.0,
        mixed_clients=2,
        search_samples=2,
        list_samples=2,
        create_samples=1,
        json_out=None,
    )
    report = bench.run_bench(args)
    assert report["mode"] == "fake" and report["assets"] == 60
    assert report["mixed_requests"] == 0 and report["mixed_errors"] == 0
    assert report["rss_mb"] > 0.0
    assert {item["metric"] for item in report["targets"]} >= {"search_p95_ms", "rss_mb"}
    json_out = ROOT / "tests" / "_bench_smoke_tmp.json"
    try:
        code = bench.main(
            [
                "--assets",
                "60",
                "--search-samples",
                "1",
                "--list-samples",
                "1",
                "--create-samples",
                "1",
                "--concurrency-seconds",
                "0",
                "--json-out",
                str(json_out),
            ]
        )
        assert code == 0 and json_out.is_file()
    finally:
        if json_out.exists():
            json_out.unlink()
    assert bench.main(["--assets", "5"]) == 2
    assert (
        bench.main(
            [
                "--mode",
                "real",
                "--assets",
                "10",
                "--models-from",
                str(ROOT / "tests" / "missing-models"),
                "--concurrency-seconds",
                "0",
                "--search-samples",
                "1",
                "--list-samples",
                "1",
                "--create-samples",
                "1",
            ]
        )
        == 2
    )
