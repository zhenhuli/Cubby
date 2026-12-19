# Contributing to Cubby

[中文](CONTRIBUTING.md) | English

Thanks for helping improve Cubby! This guide covers the development setup, code and testing requirements, and how to submit changes. By participating you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md) and to license your contributions under the [MIT License](LICENSE).

## Before you start

- **Language**: the project is Chinese-first. Issues, pull requests and comments are welcome in Chinese or English; documentation is maintained in Chinese.
- **Open an issue first** if your change: adds or replaces a dependency; modifies `contracts/schema/*.json` or `contracts/guides/*.md`; changes MCP tools, REST endpoints or CLI flags; changes database tables or migrations; changes retrieval weights, models or text composition; or changes product scope or deployment modes. Aligning on an issue first avoids rework.
- **Direct PRs are welcome** for clear bug fixes, additional tests, documentation fixes and small behavior-preserving refactors.
- **Security vulnerabilities**: do not open a public issue. Report them privately as described in [SECURITY.md](SECURITY.md).

## Development setup

Requirements: Python 3.11+ on Windows or macOS.

```text
git clone https://github.com/zhenhuli/Cubby.git
cd Cubby

# Windows PowerShell
.\scripts\setup-dev.ps1
pwsh -NoExit -File .\scripts\dev-shell.ps1

# macOS / Linux
bash scripts/setup-dev.sh
. scripts/dev-shell.sh
```

In the dev shell (`.venv` activated, `CUBBY_ENV=dev` set) pick a separate dev data directory once:

```text
cubby home set <dev-data-dir>
```

The dev environment is fully isolated from the production one (separate data pointer `home-dev.json`, config, default ports `8865/8866`) and both can run side by side. Details are in [docs/install.md](docs/install.md) (Chinese); start with [docs/architecture.md](docs/architecture.md) for the code map.

## Verification gate

The full gate must pass before you submit (offline, no model downloads):

```text
python scripts/verify.py           # full: docs/contracts/static checks + pytest + coverage thresholds
python scripts/verify.py --quick   # fast feedback while developing
```

- Never weaken the gate to make it green (no skipped tests, no lowered coverage thresholds, no bypassed checks). Any change to the gate must be discussed in an issue and recorded as a decision.
- There is no pull-request CI yet: run the full `verify.py` locally and paste the result in your PR description.

## Code standards

Full rules: [docs/design/01-AI开发治理.md](docs/design/01-AI开发治理.md) §3 (Chinese). Essentials:

- **One-way layering**: `interfaces → services → storage / embedding / retrieval / auth`. No reverse imports; SQL lives only in `storage/`; validation has a single implementation in `validation/`.
- **Size limits**: target ≤400 lines per file (hard fail above 600), ≤50 lines per function, cyclomatic complexity ≤12, nesting ≤3.
- **Typing and style**: Python 3.11+; `mypy --strict cubby_library`; `ruff check` and `ruff format` (line length 120); no bare `except`, unused imports/variables, or swallowed exceptions.
- **Errors**: raise `CubbyError(code, message, hint, details)` with codes from `docs/03` §5; interface layers translate to the unified error object and never leak stack traces.
- **Naming and comments**: English identifiers; Chinese comments and docstrings explaining *why* and the boundaries.
- **Config and data**: config is validated once at startup with unknown keys rejected; parameterized SQL only; forward-only migrations with a backup first.
- **Dependencies**: keep them minimal — only the names in `ALLOWED_RUNTIME_DEPS` / `ALLOWED_DEV_DEPS` in `scripts/verify.py`. New dependencies need an agreed issue and a decision record.
- **Frontend**: `cubby_library/static/index.html` stays a single file of vanilla HTML/CSS/JS — no framework, no CDN, no external scripts or fonts; user content is rendered as plain text; do not relax the CSP.
- **Cross-platform**: use `pathlib` and forward slashes in object keys; no hard-coded drive letters or case assumptions; pass `CREATE_NO_WINDOW` to subprocesses on Windows only; everything must work on Windows and macOS.

## Tests

- Layers: `tests/unit`, `tests/integration`, `tests/contract`, `tests/security`, `tests/journeys` (P0 user journeys), `tests/concurrency`, `tests/faults`.
- Every behavior change needs tests; prefer a real temporary SQLite database over mocking core logic.
- Automated tests use temporary directories and synthetic data, run offline and never download models (fake deterministic encoders stand in for ONNX models). Never put real data, real tokens or local absolute paths into tests, docs or commits.
- Coverage thresholds: ≥85% overall branch coverage and ≥90% for each of `validation`, `storage`, `retrieval`, `embedding`, `auth`; do not use `pragma: no cover` to dodge the gate.
- For UI or API changes, start the service locally once and smoke-test the affected flow (see `docs/07` §1).
- See [docs/design/07-工程质量与验收.md](docs/design/07-工程质量与验收.md) for test layers, the P0 journey list and performance baselines.

## Contracts, docs and decision records

- **Single source of truth**: field and API contracts live only in `contracts/schema/*.json`; agent guides live only in `contracts/guides/*.md`. Design docs describe semantics and reference sections instead of copying schemas.
- **Sync docs**: update the matching design spec (`docs/03` / `04` / `05` …) in the same commit as the behavior change.
- **Decision records**: append design trade-offs to the end of [docs/adr/decisions.md](docs/adr/decisions.md) without rewriting old entries. Format: `## D-NNN Title`, followed by `- 日期` (date), `- 决策` (decision), `- 原因` (rationale), `- 影响` (impact); continue from the current highest number and note when a record supersedes an older one.
- **Doc map**: [docs/README.md](docs/README.md) (Chinese). The gate checks relative links, index entries, decision numbering and leaked secrets or local paths.
- **Changelog**: add user-visible changes under `[Unreleased]` in [CHANGELOG.md](CHANGELOG.md) using Added / Changed / Fixed.

## Commits and pull requests

- **Commit messages**: Conventional Commits prefix plus a short description (Chinese is fine), e.g. `feat: ...`, `fix: ...`, `docs: ...`, `refactor: ...`, `test: ...`, `chore: ...`. Mark breaking changes with `BREAKING CHANGE:` in the body or `!` in the type.
- Keep one PR focused on one thing; do not refactor unrelated code or commit temporary/debug files.
- Fill in the PR template: what changed, linked issue, how it was verified and the result, docs/contract sync, and anything left undone or known issues.
- Maintainers may ask for changes; user-visible changes land in the CHANGELOG with the next release.

## Pre-submit checklist

- [ ] Only task-related files changed; no temporary or debug files
- [ ] Behavior changes come with tests
- [ ] `python scripts/verify.py` passes in full (state the result in the PR)
- [ ] API/field/behavior changes are reflected in the design docs and contracts, with a decision record when needed
- [ ] No real tokens, real library data or local absolute paths in code, tests, docs or commits
- [ ] UI/API changes were smoke-tested against a locally started service