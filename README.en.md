# Cubby

English | [中文](README.md)

[![Version](https://img.shields.io/badge/version-0.2.0-blue.svg)](CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS-lightgrey.svg)

**Cubby is a small all-in-one media asset library for individuals and small teams, built for AI agents.** You hand media to an agent; the agent understands and organizes it, then ingests and searches it over MCP. Cubby itself calls no LLM and does no media processing — it focuses on four things: **strict ingest validation, structured storage, embeddings, and hybrid retrieval**. Runs on Windows and macOS, on localhost or your LAN.

## Features

- **Agent-first (MCP)**: 14 MCP tools over `streamable-http`. Agents fetch the contract (`get_contract`), deduplicate, upload, create, search and download on their own; rejected fields come back with per-field hints the agent can fix without a human or reading the source.
- **Strict ingest validation**: required `caption` / `description` / `tags` with length limits; videos require a cover frame plus duration/size, `voice` audio requires a transcript. Incomplete metadata is rejected up front so everything stored is actually searchable. Content-addressed deduplication keeps one copy per file.
- **Four-route hybrid search**: tags + SQLite FTS5 full text + Chinese text semantics (`bge-small-zh-v1.5`) + image semantics (Chinese-CLIP, text-to-image and text-to-video-cover), fused with RRF and reranked. Every hit explains why it matched; missing models or pending vectors degrade gracefully with a note.
- **LAN sharing and permissions**: multiple read-only / read-write tokens plus a built-in local-owner token. Read-write tokens can only edit assets they created; deleting archives first and purging needs the owner plus a second confirmation. One click “Copy MCP config” on the token page.
- **Program and data separated**: no implicit data directory — you pick it once on first run, and upgrades keep it. The production and development environments use separate data pointers, ports and config, and can run side by side.
- **Lightweight and self-contained**: SQLite and object files stay on your disk; single-file Web UI with no CDN, no external fonts/scripts and no telemetry; models are not bundled and are pulled on demand.

## Quick start

Requires Python 3.11+.

```text
pipx install https://github.com/zhenhuli/Cubby/releases/download/v0.2.0/cubby_library-0.2.0-py3-none-any.whl
cubby home set ~/CubbyData
cubby models pull
cubby desktop
```

Without `pipx` first: `py -m pip install --user pipx` on Windows or `brew install pipx` on macOS, then `pipx ensurepath` and reopen the terminal. If the network is slow, append `--pip-args="-i https://pypi.tuna.tsinghua.edu.cn/simple"`.

When the desktop window opens, go to the Tokens (令牌管理) page, click “复制 MCP 配置” (Copy MCP config) on the “本机主人” owner card and paste it into your agent. For full instructions — source zip install, upgrade/uninstall, dual environments, `serve` options, model mirrors, troubleshooting — see [docs/install.md](docs/install.md) (Chinese).

## Connect an agent (MCP)

- **Endpoint**: `http://127.0.0.1:8765/mcp` on localhost, or `http://<host-ip>:8765/mcp` on the LAN (start with `cubby serve --host 0.0.0.0` or set `server.host`).
- **Auth**: `/mcp` only accepts `Authorization: Bearer <token>` — source IP never grants access. The Tokens page copies the endpoint, token and usage hint for you.
- **First call**: ask the agent to call `get_contract` for schemas, guides and vocabulary before ingesting or searching.

Example client config (adapt to your MCP client):

```json
{
  "mcpServers": {
    "cubby": {
      "url": "http://127.0.0.1:8765/mcp",
      "headers": {
        "Authorization": "Bearer <token>"
      }
    }
  }
}
```

## Limits and non-goals

- **Scale**: one library holds up to 50,000 assets and serves 10–20 concurrent LAN users; beyond that, use a commercial asset manager.
- **Not included**: media processing (no editing, transcoding, frame extraction or thumbnails), server-side AI (no LLM calls, OCR, ASR or face recognition), public-internet exposure, cloud sync, distributed deployment, multi-account RBAC, or uploads from the Web UI.

## Architecture

Python 3.11+ · Starlette / Uvicorn · SQLite (FTS5 trigram) · ONNX Runtime (defaults: `bge-small-zh-v1.5` for text, `chinese-clip-vit-b16` for images; model cards make them swappable — optional built-in `multilingual-e5-small` / `bge-m3` or your own `model.json`) · single-file vanilla HTML/CSS/JS Web UI. Ports: `8765` for MCP + REST + Web UI and `8766` for the signed file channel. Design docs in [docs/](docs/) are written in Chinese; start from the [doc map](docs/README.md), the [architecture overview](docs/architecture.md) or [README.md](README.md).

## Development

```text
git clone https://github.com/zhenhuli/Cubby.git
.\scripts\setup-dev.ps1     # macOS / Linux: bash scripts/setup-dev.sh
python scripts/verify.py
```

See [CONTRIBUTING.en.md](CONTRIBUTING.en.md) for the full contributor guide (dev setup, gate, coding and testing standards, PR flow). Also relevant: [SECURITY.md](SECURITY.md), [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE) © 2026 Cubby contributors