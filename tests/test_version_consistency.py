import json
from pathlib import Path

import pytest

from scripts.check_versions import read_versions, validate_versions


def _write_version_sources(root: Path, versions: dict[str, str]) -> None:
    (root / "src-tauri").mkdir(parents=True)
    (root / "ui").mkdir()
    (root / "engine").mkdir()
    (root / "src-tauri" / "tauri.conf.json").write_text(
        json.dumps({"version": versions["tauri.conf.json"]}), encoding="utf-8"
    )
    (root / "src-tauri" / "Cargo.toml").write_text(
        f'[package]\nversion = "{versions["Cargo.toml"]}"\n', encoding="utf-8"
    )
    (root / "ui" / "package.json").write_text(
        json.dumps({"version": versions["ui/package.json"]}), encoding="utf-8"
    )
    (root / "engine" / "__init__.py").write_text(
        f'__version__ = "{versions["engine/__init__.py"]}"\n', encoding="utf-8"
    )


def test_project_component_versions_match_release_tag() -> None:
    root = Path(__file__).resolve().parents[1]
    project_versions = read_versions(root)
    version = next(iter(project_versions.values()))
    versions = validate_versions(root, f"v{version}")
    assert set(versions.values()) == {version}


def test_version_validation_rejects_component_drift(tmp_path: Path) -> None:
    _write_version_sources(
        tmp_path,
        {
            "tauri.conf.json": "0.1.0",
            "Cargo.toml": "0.1.0",
            "ui/package.json": "0.2.0",
            "engine/__init__.py": "0.1.0",
        },
    )
    with pytest.raises(ValueError, match="Component versions do not match"):
        validate_versions(tmp_path)


def test_version_validation_rejects_release_tag_mismatch() -> None:
    root = Path(__file__).resolve().parents[1]
    with pytest.raises(ValueError, match="Release tag"):
        validate_versions(root, "v9.9.9")
