"""Validate that all shipped Kenthy components use the same release version."""

from __future__ import annotations

import argparse
import ast
import json
import sys
import tomllib
from pathlib import Path


def _engine_version(path: Path) -> str:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "__version__"
            for target in node.targets
        ):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                return node.value.value
    raise ValueError(f"{path}: __version__ must be a string literal")


def read_versions(root: Path) -> dict[str, str]:
    tauri = json.loads((root / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    package = json.loads((root / "ui" / "package.json").read_text(encoding="utf-8"))
    with (root / "src-tauri" / "Cargo.toml").open("rb") as cargo_file:
        cargo = tomllib.load(cargo_file)
    return {
        "tauri.conf.json": str(tauri["version"]),
        "Cargo.toml": str(cargo["package"]["version"]),
        "ui/package.json": str(package["version"]),
        "engine/__init__.py": _engine_version(root / "engine" / "__init__.py"),
    }


def validate_versions(root: Path, tag: str | None = None) -> dict[str, str]:
    versions = read_versions(root)
    unique_versions = set(versions.values())
    errors = []
    if len(unique_versions) != 1:
        details = ", ".join(f"{name}={version}" for name, version in versions.items())
        errors.append(f"Component versions do not match: {details}")

    version = next(iter(versions.values()))
    if tag is not None and tag != f"v{version}":
        errors.append(f"Release tag {tag!r} must match v{version!s}")
    if errors:
        raise ValueError("; ".join(errors))
    return versions


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", help="Release tag to validate against the component version")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    try:
        versions = validate_versions(root, args.tag)
    except (OSError, KeyError, json.JSONDecodeError, tomllib.TOMLDecodeError, ValueError) as error:
        print(f"Version validation failed: {error}", file=sys.stderr)
        return 1
    print(f"Release version {next(iter(versions.values()))} is consistent across all components.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
