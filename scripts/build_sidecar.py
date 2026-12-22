"""Build the PyInstaller sidecar expected by the Tauri Windows bundle."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "src-tauri" / "binaries"

HIDDEN_IMPORTS = (
    "engine.core",
    "engine.core.batch",
    "engine.core.export_bundle",
    "engine.core.json_safe",
    "engine.core.plotting",
    "engine.core.style",
    "engine.core.tabular",
    "numpy",
    "pandas",
    "scipy.optimize",
    "scipy.signal",
    "xlrd",
    "matplotlib.pyplot",
    "matplotlib.patches",
    "matplotlib.ticker",
    "matplotlib.backends.backend_agg",
    "matplotlib.backends.backend_svg",
    "matplotlib.backends.backend_pdf",
)


def _plugin_data_entries(plugins_dir: Path) -> list[tuple[Path, str]]:
    """Return all runtime plugin folders, excluding ignored templates."""
    entries: list[tuple[Path, str]] = []
    for plugin_dir in sorted(plugins_dir.iterdir(), key=lambda path: path.name):
        if not plugin_dir.is_dir() or plugin_dir.name.startswith(("_", ".")):
            continue
        manifest_path = plugin_dir / "manifest.json"
        if not manifest_path.is_file():
            continue
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("id") != plugin_dir.name:
            raise ValueError(
                f"Plugin manifest id in {manifest_path} must match its directory name"
            )
        entries.append((plugin_dir, f"engine/plugins/{plugin_dir.name}"))
    return entries


def _host_target() -> str:
    output = subprocess.run(
        ["rustc", "-vV"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    for line in output.splitlines():
        if line.startswith("host:"):
            return line.partition(":")[2].strip()
    raise RuntimeError("Could not determine the Rust host target from `rustc -vV`")


def _arguments(target: str) -> list[str]:
    arguments = [
        str(ROOT / "engine" / "rpc_server.py"),
        "--noconfirm",
        "--clean",
        "--onefile",
        "--console",
        "--name",
        f"kenthy-engine-{target}",
        "--distpath",
        str(OUTPUT_DIR),
        "--workpath",
        str(ROOT / "build" / "pyinstaller"),
        "--specpath",
        str(ROOT / "build" / "pyinstaller"),
        "--paths",
        str(ROOT),
    ]
    for module in HIDDEN_IMPORTS:
        arguments.extend(["--hidden-import", module])

    assets = [
        (ROOT / "schemas" / "plugin.schema.json", "schemas"),
        *_plugin_data_entries(ROOT / "engine" / "plugins"),
    ]
    for source, destination in assets:
        if not source.exists():
            raise FileNotFoundError(f"Required sidecar bundle input does not exist: {source}")
        arguments.extend(["--add-data", f"{source};{destination}"])
    return arguments


def _stop_residual_sidecar_processes(target_dir: Path) -> None:
    """Stop residual Kenthy/sidecar processes launched from ``src-tauri/`` on Windows."""
    if sys.platform != "win32":
        return
    prefix = str(target_dir.resolve()).rstrip("\\/") + "\\"
    escaped_prefix = prefix.replace("'", "''")
    ps_script = (
        "$ErrorActionPreference = 'Stop'; "
        f"$prefix = '{escaped_prefix}'.ToLowerInvariant(); "
        "$procs = Get-CimInstance Win32_Process | Where-Object { "
        "$_.ExecutablePath -and "
        "$_.ExecutablePath.ToLowerInvariant().StartsWith($prefix) -and "
        "($_.Name -ieq 'kenthy.exe' -or $_.Name -ilike 'kenthy-engine*.exe') "
        "}; "
        "if ($procs) { "
        "foreach ($p in $procs) { "
        "Write-Output \"Stopping residual process $($p.Name) (pid=$($p.ProcessId))\"; "
        "Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue "
        "}; "
        "$deadline = (Get-Date).AddSeconds(3); "
        "while ((Get-Date) -lt $deadline) { "
        "$alive = $procs | Where-Object { Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }; "
        "if (-not $alive) { break }; "
        "Start-Sleep -Milliseconds 100 "
        "} "
        "}"
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.stdout.strip():
            print(result.stdout.strip(), file=sys.stderr)
        if result.returncode != 0 and result.stderr.strip():
            print(
                f"Warning: could not inspect residual processes: {result.stderr.strip()}",
                file=sys.stderr,
            )
    except OSError as exc:
        print(f"Warning: could not run residual process check: {exc}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--target",
        default=None,
        help="Rust target triple (defaults to the host reported by rustc)",
    )
    args = parser.parse_args()
    target = args.target or _host_target()

    try:
        import PyInstaller.__main__
    except ImportError as exc:
        parser.error(f"PyInstaller is required to build the sidecar: {exc}")

    _stop_residual_sidecar_processes(ROOT / "src-tauri")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    (ROOT / "build" / "pyinstaller").mkdir(parents=True, exist_ok=True)
    executable = OUTPUT_DIR / f"kenthy-engine-{target}{'.exe' if sys.platform == 'win32' else ''}"
    try:
        PyInstaller.__main__.run(_arguments(target))
        if not executable.is_file():
            raise FileNotFoundError(f"PyInstaller did not produce the expected sidecar: {executable}")
    except PermissionError as exc:
        raise RuntimeError(
            f"Sidecar file is locked by another process (close Kenthy/kenthy-engine and retry): {executable}"
        ) from exc
    print(f"Built sidecar: {executable}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
