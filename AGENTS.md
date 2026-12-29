# Kenthy — Polyglot Architecture & Engineering Rules

Kenthy is a desktop scientific workbench for Materials Science built with:
- **Python Scientific Engine** (`engine/`) — JSON-RPC 2.0 NDJSON sidecar over `stdin`/`stdout`.
- **Rust Desktop Shell** (`src-tauri/`) — Tauri v2 host managing windowing, sidecar lifecycle, logging, and `.kenthy` archives.
- **Workbench UI** (`ui/`) — React + strict TypeScript + Vite + Zustand.
- **Shared Contracts** (`schemas/`) — JSON Schema Draft 2020-12 as the single source of truth.

## Non-Negotiable Rules

1. **Lone-wolf plugin isolation**
   - Every scientific technique lives in its own self-contained folder:
     - Engine: `engine/plugins/<slug>/` (`manifest.json` + `plugin.py`).
     - UI: `ui/src/plugins/<slug>/`.
   - Zero cross-plugin imports or coupling between plugins (in both Python and TypeScript).
   - Folders starting with `_` (such as `engine/plugins/_template/`) are ignored at runtime.
   - A broken plugin must be logged and exposed in `plugin_errors`, never crashing the server or blocking healthy plugins.

2. **IPC exclusively via NDJSON over `stdin`/`stdout`**
   - Rust <-> Python communication uses JSON-RPC 2.0, one UTF-8 JSON object per line (NDJSON).
   - **FORBIDDEN:** opening local TCP, HTTP, or WebSocket ports for IPC between Rust and Python.

3. **`stdout` is 100% reserved for JSON-RPC frames**
   - Never call `print()`, write logs, or emit diagnostics to `stdout` in Python.
   - All logs and tracebacks go exclusively to `stderr` and the rotating log file `<data_dir>/logs/engine.log`.
   - Serialize JSON with `allow_nan=False` so `NaN`, `Infinity`, and `-Infinity` are never emitted.

4. **Contract-first schema governance**
   - Update `schemas/*.schema.json` before changing wire envelopes, plugin manifests, or `.kenthy` project format.
   - Mirror schema changes across Python (`engine/`), Rust (`src-tauri/`), and TypeScript (`ui/src/core/types.ts`).

5. **Testing & scope hygiene**
   - Python tests live in `tests/`, run with `-q`, and must isolate all filesystem writes inside `tmp_path`.
   - Work in focused, reviewable batches/phases without pulling unrelated scientific physics or dependencies ahead of schedule.
   - Never commit `.venv/`, `ui/node_modules/`, `ui/dist/`, `src-tauri/target/`, logs, or temporary `.kenthy` files. Keep `ui/package-lock.json` and `src-tauri/Cargo.lock` tracked.

### Layer Boundaries & Core Reuse
- Reuse shared `engine/core/` utilities (`batch`, `export_bundle`, `json_safe`, `plotting`, `style`, `tabular`) instead of duplicating atomic writers, JSON sanitizers, rendering locks, or tabular parsers inside plugins.
- Keep `numpy`, `pandas`, `scipy`, `matplotlib`, and `xlrd` out of module top-level scope in `engine/core/` and `engine/plugins/*/` (import lazily inside functions or under `if TYPE_CHECKING:`).
- Render Matplotlib figures exclusively through `engine.core.plotting.matplotlib_render_context(...)` (no unprotected global `plt.rcParams` mutation) and publish files via `atomic_write_bytes` / `save_figure_bytes`.
- Scaffold new plugins exclusively via `scripts/new_plugin.py` from `engine/plugins/_template/` and `ui/src/plugins/_template/`.

### Release & Packaging Parity
- Keep version parity across `src-tauri/tauri.conf.json`, `src-tauri/Cargo.toml`, `ui/package.json`, and `engine/__init__.py` validated by `scripts/check_versions.py`.
- Keep PyInstaller `HIDDEN_IMPORTS` in `scripts/build_sidecar.py` aligned with `engine.core.*` and lazy scientific dependencies, and keep `src-tauri/tauri.conf.json` bundled plugin resources aligned with active plugins.
- Rebuild and verify `src-tauri/binaries/kenthy-engine*.exe` and verify `src-tauri/icons/icon.ico` integrity before packaging or release.

## Operational Skills & Quality Gates

- Plugin workflow (3 mandatory stops): `.agent/skills/kenthy-plugin-builder/SKILL.md`
- Anti-slop quality floor: `.agent/skills/kenthy-plugin-builder/references/piso-qualidade.md`
- Pre-merge / pre-release checklist: `.agent/skills/kenthy-release-check/SKILL.md`
- Static plugin auditor: `scripts/audit_plugin.py`
- Numerical oracle comparator: `scripts/oracle_compare.py`

## Windows (CMD) Validation Commands

```cmd
.venv\Scripts\python.exe scripts\audit_plugin.py
.venv\Scripts\ruff.exe check engine scripts tests
.venv\Scripts\python.exe -m pytest tests -q
npm --prefix ui run typecheck
npm --prefix ui test
npm --prefix ui run build
cargo test --manifest-path src-tauri\Cargo.toml
cargo clippy --manifest-path src-tauri\Cargo.toml --all-targets -- -D warnings
```

To run the desktop shell in development from the repository root (with Cargo on `PATH`):

```cmd
ui\node_modules\.bin\tauri.cmd dev
```
