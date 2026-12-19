"""阶段 5 单元测试：CLI 启动提示/自动打开浏览器、启动脚本与 bench 基准脚本。"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from cubby_library.errors import CubbyError
from cubby_library.interfaces import cli

ROOT = Path(__file__).resolve().parents[2]


def _load_script(module_name: str, filename: str) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, ROOT / "scripts" / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _load_bench() -> types.ModuleType:
    return _load_script("cubby_bench_script", "bench.py")


def _load_eval() -> types.ModuleType:
    return _load_script("cubby_eval_script", "eval_retrieval.py")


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
    secret = "cb_" + "a" * 43
    assert cli._maybe_open_browser(config, secret) is None  # type: ignore[arg-type]
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True)
    config_off = types.SimpleNamespace(server=types.SimpleNamespace(open_browser=False, host="127.0.0.1", port=8765))
    assert cli._maybe_open_browser(config_off, secret) is None  # type: ignore[arg-type]
    captured: list[str] = []
    monkeypatch.setattr(cli, "_schedule_browser", lambda url, delay=0.8: captured.append(url))
    result = cli._maybe_open_browser(config, secret)  # type: ignore[arg-type]
    assert result is None and captured == ["http://127.0.0.1:8765/#host-token=" + secret]
    assert cli.host_login_url("http://127.0.0.1:8765/", "cb_a b") == "http://127.0.0.1:8765/#host-token=cb_a%20b"


def test_dev_scripts_initialize_venv_and_activate_dev_environment() -> None:
    assert not (ROOT / "launchers").exists()
    assert not (ROOT / "scripts" / "dev-env.cmd").exists()
    assert not (ROOT / "scripts" / "dev-env.sh").exists()
    assert not (ROOT / "dev-env").exists()

    setup_ps1 = (ROOT / "scripts" / "setup-dev.ps1").read_text(encoding="utf-8")
    setup_sh = (ROOT / "scripts" / "setup-dev.sh").read_text(encoding="utf-8")
    shell_ps1 = (ROOT / "scripts" / "dev-shell.ps1").read_text(encoding="utf-8")
    shell_cmd = (ROOT / "scripts" / "dev-shell.cmd").read_text(encoding="utf-8")
    shell_sh = (ROOT / "scripts" / "dev-shell.sh").read_text(encoding="utf-8")

    for content in (setup_ps1, setup_sh):
        assert ".venv" in content and 'pip install -e ".[dev]"' in content
        assert "CUBBY_HOME" not in content and "dev-env" not in content and "--home" not in content
    for content in (shell_ps1, shell_cmd, shell_sh):
        assert "CUBBY_ENV" in content and "dev" in content and ".venv" in content
        assert "CUBBY_HOME" not in content and "dev-env" not in content and "--home" not in content
    assert "Activate.ps1" in shell_ps1
    assert "activate.bat" in shell_cmd and "CUBBY_ENV=dev" in shell_cmd
    assert "export CUBBY_ENV=dev" in shell_sh and ".venv/bin/activate" in shell_sh
    assert setup_sh.startswith("#!/usr/bin/env bash")
    assert shell_sh.startswith("#!/usr/bin/env bash")


def test_release_workflow_builds_wheel_and_source_zip() -> None:
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "tags:" in workflow and '"v*"' in workflow
    assert "python -m build --wheel" in workflow
    assert "git archive --format=zip" in workflow and "Cubby-${VERSION}.zip" in workflow
    assert "gh release create" in workflow and "cubby_library-${VERSION}-py3-none-any.whl" in workflow
    assert "contents: write" in workflow


def test_windows_batch_scripts_use_crlf_without_bom() -> None:
    cmd_files = sorted((ROOT / "scripts").glob("*.cmd"))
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
        models_from=None,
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


def test_eval_and_bench_default_model_dirs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: Any) -> None:
    bench = _load_bench()
    eval_script = _load_eval()
    env_models = tmp_path / "env-models"
    monkeypatch.setenv("CUBBY_EVAL_MODELS_DIR", str(env_models))
    assert bench._default_models_from() == env_models
    assert eval_script._default_models_from() == env_models

    monkeypatch.delenv("CUBBY_EVAL_MODELS_DIR", raising=False)
    home = tmp_path / "current-home"
    monkeypatch.setattr(bench.runtime, "resolve_home", lambda: home)
    assert bench._default_models_from() == home / "models"
    assert eval_script._default_models_from() == home / "models"

    def _no_home() -> Path:
        raise CubbyError("CONFIG_ERROR", "尚未设置 Cubby 数据目录", hint="cubby home set <目录>")

    monkeypatch.setattr(bench.runtime, "resolve_home", _no_home)
    assert bench._default_models_from() is None
    assert eval_script._default_models_from() is None
    assert eval_script.main([]) == 2
    err = capsys.readouterr().err
    assert "CUBBY_EVAL_MODELS_DIR" in err and "--models-from" in err
