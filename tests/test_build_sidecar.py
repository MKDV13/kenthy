"""Focused tests for PyInstaller sidecar bundle inputs."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.build_sidecar import HIDDEN_IMPORTS, ROOT, _arguments, _plugin_data_entries


def _write_plugin(plugins_dir: Path, slug: str) -> Path:
    plugin_dir = plugins_dir / slug
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "manifest.json").write_text(json.dumps({"id": slug}), encoding="utf-8")
    (plugin_dir / "plugin.py").write_text("def handle_action(*args): return {}\n", encoding="utf-8")
    return plugin_dir


def test_plugin_bundle_inputs_follow_runtime_catalog(tmp_path: Path) -> None:
    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()
    _write_plugin(plugins_dir, "eis")
    _write_plugin(plugins_dir, "i_t")
    _write_plugin(plugins_dir, "_template")
    (plugins_dir / "not_a_plugin").mkdir()

    assert _plugin_data_entries(plugins_dir) == [
        (plugins_dir / "eis", "engine/plugins/eis"),
        (plugins_dir / "i_t", "engine/plugins/i_t"),
    ]


def test_plugin_bundle_rejects_mismatched_manifest_id(tmp_path: Path) -> None:
    plugins_dir = tmp_path / "plugins"
    plugin_dir = _write_plugin(plugins_dir, "wrong_name")
    (plugin_dir / "manifest.json").write_text(json.dumps({"id": "other"}), encoding="utf-8")

    with pytest.raises(ValueError, match="must match its directory name"):
        _plugin_data_entries(plugins_dir)


def test_build_arguments_include_runtime_imports_and_plugin_catalog() -> None:
    arguments = _arguments("test-target")

    assert all(
        module in arguments
        for module in (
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
        )
    )
    assert set(HIDDEN_IMPORTS).issubset(arguments)
    assert "--add-data" in arguments
    assert any(arg.endswith("engine/plugins/i_t") for arg in arguments)
    assert any(arg.endswith("engine/plugins/eis") for arg in arguments)


def test_tauri_resource_plugins_match_runtime_catalog() -> None:
    config = json.loads((ROOT / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    resources = config["bundle"]["resources"]
    expected = {
        (f"../engine/plugins/{plugin_dir.name}", destination)
        for plugin_dir, destination in _plugin_data_entries(ROOT / "engine" / "plugins")
    }

    assert {
        (source, destination)
        for source, destination in resources.items()
        if source.startswith("../engine/plugins/")
    } == expected


def test_tauri_config_and_release_signing_invariants() -> None:
    config = json.loads((ROOT / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    assert config["bundle"]["createUpdaterArtifacts"] is False
    assert not config["identifier"].endswith(".app")

    release_workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "TAURI_SIGNING_PRIVATE_KEY" in release_workflow
    assert "createUpdaterArtifacts = $true" in release_workflow
