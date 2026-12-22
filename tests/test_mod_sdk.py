"""Tests for the official plugin SDK template, generator, and hygiene auditor."""

from __future__ import annotations

import json
import shutil
import threading
from pathlib import Path
from typing import Any

import pytest

from engine.core.export_bundle import atomic_write_bytes
from engine.plugins._template.plugin import handle_action
from engine.protocol import ErrorCode, RpcError
from engine.registry import PluginRegistry
from scripts.audit_plugin import audit_repository
from scripts.new_plugin import generate_plugin

REPO_ROOT = Path(__file__).resolve().parent.parent


def _copy_plugin_schema(root: Path) -> None:
    schema_dir = root / "schemas"
    schema_dir.mkdir(parents=True)
    shutil.copy2(REPO_ROOT / "schemas" / "plugin.schema.json", schema_dir / "plugin.schema.json")


def test_generator_creates_valid_isolated_plugin_under_tmp_path(tmp_path: Path) -> None:
    _copy_plugin_schema(tmp_path)

    engine_dir, ui_dir = generate_plugin("sample_technique", tmp_path)

    assert {
        "manifest.json",
        "plugin.py",
        "parser.py",
        "analysis.py",
        "plotting.py",
    } == {path.name for path in engine_dir.iterdir()}
    manifest: dict[str, Any] = json.loads((engine_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["id"] == "sample_technique"
    assert manifest["name"] == "Sample Technique"
    assert (ui_dir / "index.tsx").is_file()
    ui_source = (ui_dir / "index.tsx").read_text(encoding="utf-8")
    assert 'id: "sample_technique"' in ui_source
    assert not (tmp_path / "ui" / "src" / "plugins" / "registry.ts").exists()

    count, violations = audit_repository(tmp_path)
    assert count == 1
    assert violations == []

    registry = PluginRegistry(
        plugins_dir=tmp_path / "engine" / "plugins",
        schema_path=tmp_path / "schemas" / "plugin.schema.json",
    )
    registry.discover()
    assert registry.list_errors() == []
    assert [item["id"] for item in registry.list_manifests()] == ["sample_technique"]

    analysis = registry.dispatch(
        "sample_technique",
        "analyze",
        {"x": [0.0, 1.0, 2.0], "y": [1.0, 3.0, 2.0]},
        lambda *_: None,
        threading.Event(),
    )
    assert analysis["metrics"]["peak_y"] == pytest.approx(3.0)

    out_png = tmp_path / "out.png"
    fig_result = registry.dispatch(
        "sample_technique",
        "export_figure",
        {"x": [0.0, 1.0, 2.0], "y": [1.0, 3.0, 2.0], "output_path": str(out_png)},
        lambda *_: None,
        threading.Event(),
    )
    assert fig_result["output_path"] == str(out_png)
    assert out_png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


@pytest.mark.parametrize("slug", ["_private", "Uppercase", "x", "contains space", "../escape"])
def test_generator_rejects_invalid_slugs(tmp_path: Path, slug: str) -> None:
    with pytest.raises(ValueError, match="Plugin slug"):
        generate_plugin(slug, tmp_path)


def test_generator_refuses_to_overwrite_existing_plugin(tmp_path: Path) -> None:
    engine_target = tmp_path / "engine" / "plugins" / "sample_technique"
    engine_target.mkdir(parents=True)
    sentinel = engine_target / "keep.txt"
    sentinel.write_text("unchanged", encoding="utf-8")

    with pytest.raises(FileExistsError, match="already exists"):
        generate_plugin("sample_technique", tmp_path)
    assert sentinel.read_text(encoding="utf-8") == "unchanged"


def test_template_dispatcher_validates_series_and_emits_progress() -> None:
    progress: list[float] = []
    result = handle_action(
        "analyze",
        {"x": [1, 2, 3], "y": [2, 4, 1], "x_unit": "s", "y_unit": "A"},
        lambda percent, *_: progress.append(percent),
        threading.Event(),
    )

    assert result == {
        "metrics": {"count": 3, "mean_y": pytest.approx(7 / 3), "peak_x": 2.0, "peak_y": 4.0},
        "units": {"x": "s", "y": "A"},
    }
    assert progress == [0.0, 100.0]
    with pytest.raises(RpcError) as error:
        handle_action(
            "analyze",
            {"x": [1], "y": [float("inf")]},
            lambda *_: None,
            threading.Event(),
        )
    assert error.value.code == ErrorCode.INVALID_PARAMS


def test_template_atomic_writer_publishes_and_cleans_temp_files(tmp_path: Path) -> None:
    target = tmp_path / "figure.png"
    atomic_write_bytes(target, b"first")
    with pytest.raises(FileExistsError):
        atomic_write_bytes(target, b"second")
    atomic_write_bytes(target, b"second", overwrite=True)

    assert target.read_bytes() == b"second"
    assert list(tmp_path.iterdir()) == [target]


def test_auditor_rejects_mutated_module_level_container(tmp_path: Path) -> None:
    _copy_plugin_schema(tmp_path)
    engine_dir, _ = generate_plugin("sample_technique", tmp_path)
    analysis_path = engine_dir / "analysis.py"
    with analysis_path.open("a", encoding="utf-8") as stream:
        stream.write("\nCACHE = []\n\ndef cache_result(value):\n    CACHE.append(value)\n")

    _, violations = audit_repository(tmp_path)

    assert any("module-level mutable state 'CACHE'" in violation for violation in violations)


def test_auditor_requires_plot_cleanup_and_atomic_writes(tmp_path: Path) -> None:
    _copy_plugin_schema(tmp_path)
    engine_dir, _ = generate_plugin("sample_technique", tmp_path)
    (engine_dir / "plotting.py").write_text(
        "def render():\n"
        "    fig, axes = plt.subplots()\n"
        "    return fig\n",
        encoding="utf-8",
    )

    _, violations = audit_repository(tmp_path)

    assert any("close figures in a try/finally" in violation for violation in violations)
    assert any("atomic writer" in violation for violation in violations)
