"""Generate an isolated engine and UI plugin from the official Kenthy SDK template."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

PLUGIN_SLUG_RE = re.compile(r"^[a-z][a-z0-9_-]{1,47}$")


def _display_name(slug: str) -> str:
    return slug.replace("_", " ").replace("-", " ").title()


def generate_plugin(slug: str, root: Path) -> tuple[Path, Path]:
    """Create engine and UI plugin directories beneath ``root`` without overwriting."""
    if not PLUGIN_SLUG_RE.fullmatch(slug):
        raise ValueError("Plugin slug must match ^[a-z][a-z0-9_-]{1,47}$.")

    root = root.resolve()
    template_root = Path(__file__).resolve().parent.parent
    engine_template = template_root / "engine" / "plugins" / "_template"
    ui_template = template_root / "ui" / "src" / "plugins" / "_template"
    engine_target = root / "engine" / "plugins" / slug
    ui_target = root / "ui" / "src" / "plugins" / slug
    if engine_target.exists() or ui_target.exists():
        raise FileExistsError(f"Plugin target already exists for '{slug}'.")
    if not engine_template.is_dir() or not ui_template.is_dir():
        raise FileNotFoundError("Official engine and UI plugin templates must both exist.")

    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".kenthy-plugin-", dir=root) as staging:
        staging_root = Path(staging)
        staged_engine = staging_root / "engine_plugin"
        staged_ui = staging_root / "ui_plugin"
        shutil.copytree(
            engine_template,
            staged_engine,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        shutil.copytree(
            ui_template,
            staged_ui,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )

        manifest_path = staged_engine / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["id"] = slug
        manifest["name"] = _display_name(slug)
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        for source_path in staged_ui.rglob("*"):
            if source_path.is_file() and source_path.suffix in {".ts", ".tsx"}:
                source = source_path.read_text(encoding="utf-8")
                source_path.write_text(
                    source.replace("template_example", slug),
                    encoding="utf-8",
                )

        engine_target.parent.mkdir(parents=True, exist_ok=True)
        ui_target.parent.mkdir(parents=True, exist_ok=True)
        installed_engine = False
        try:
            os.rename(staged_engine, engine_target)
            installed_engine = True
            os.rename(staged_ui, ui_target)
        except OSError:
            if installed_engine:
                shutil.rmtree(engine_target)
            raise

    return engine_target, ui_target


def _build_parser() -> argparse.ArgumentParser:
    default_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        description="Generate an engine and UI plugin from Kenthy's official template."
    )
    parser.add_argument("slug", help="Plugin ID and directory name.")
    parser.add_argument(
        "--root",
        type=Path,
        default=default_root,
        help="Target repository root (defaults to the current Kenthy repository).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        engine_path, ui_path = generate_plugin(args.slug, args.root)
    except (FileExistsError, FileNotFoundError, OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"Created engine plugin: {engine_path}")
    print(f"Created UI skeleton: {ui_path}")
    print("The UI skeleton is not registered; add it to ui/src/plugins/registry.ts when ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
