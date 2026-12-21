# Kenthy — Polyglot Architecture & Engineering Rules

Kenthy is a desktop scientific workbench for Materials Science built with:
- **Python Scientific Engine** (`engine/`) — JSON-RPC 2.0 NDJSON sidecar over `stdin`/`stdout`.
- **Rust Desktop Shell** (`src-tauri/`) — Tauri v2 host managing windowing, sidecar lifecycle, logging, and `.kth` archives.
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
   - Update `schemas/*.schema.json` before changing wire envelopes, plugin manifests, or `.kth` project format.
   - Mirror schema changes across Python (`engine/`), Rust (`src-tauri/`), and TypeScript (`ui/src/core/types.ts`).

5. **Testing & scope hygiene**
   - Python tests live in `tests/`, run with `-q`, and must isolate all filesystem writes inside `tmp_path`.
   - Work in focused, reviewable batches/phases without pulling unrelated scientific physics or dependencies ahead of schedule.
   - Never commit `.venv/`, `ui/node_modules/`, `ui/dist/`, `src-tauri/target/`, logs, or temporary `.kth` files. Keep `ui/package-lock.json` and `src-tauri/Cargo.lock` tracked.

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
