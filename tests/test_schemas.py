"""Validate Kenthy JSON Schema Draft 2020-12 contracts."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMAS_DIR = REPO_ROOT / "schemas"
TEMPLATE_MANIFEST = REPO_ROOT / "engine" / "plugins" / "_template" / "manifest.json"


def _load_validator(filename: str) -> Draft202012Validator:
    schema = json.loads((SCHEMAS_DIR / filename).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


@pytest.mark.parametrize(
    "schema_file",
    ["rpc.schema.json", "plugin.schema.json", "dataset.schema.json"],
)
def test_all_schemas_are_valid_draft_2020_12(schema_file: str) -> None:
    validator = _load_validator(schema_file)
    assert validator.schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"


def test_template_manifest_matches_plugin_schema() -> None:
    validator = _load_validator("plugin.schema.json")
    manifest = json.loads(TEMPLATE_MANIFEST.read_text(encoding="utf-8"))
    validator.validate(manifest)


def test_plugin_schema_rejects_invalid_manifests() -> None:
    validator = _load_validator("plugin.schema.json")
    invalid = {
        "id": "INVALID SLUG",
        "name": "Bad",
        "version": "1.0",
        "icon": "flask",
        "order": -1,
        "description": "Invalid plugin manifest",
        "extensions": ["csv"],
        "actions": [],
        "capabilities": {"import": True, "export": False, "fit": False, "batch": False},
    }
    errors = list(validator.iter_errors(invalid))
    assert len(errors) >= 4


def test_rpc_schema_accepts_valid_and_rejects_invalid_frames() -> None:
    validator = _load_validator("rpc.schema.json")

    valid_frames = [
        {"jsonrpc": "2.0", "id": "req-1", "method": "system.health"},
        {
            "jsonrpc": "2.0",
            "id": 42,
            "method": "system.cancel",
            "params": {"request_id": "req-1"},
        },
        {"jsonrpc": "2.0", "id": "req-2", "method": "plugin.sample_x.run", "params": {"n": 5}},
        {"jsonrpc": "2.0", "id": "req-1", "result": {"status": "ok"}},
        {
            "jsonrpc": "2.0",
            "id": "req-1",
            "error": {"code": -32001, "message": "Request cancelled"},
        },
        {
            "jsonrpc": "2.0",
            "method": "progress",
            "params": {"request_id": "req-1", "percent": 50.0, "message": "halfway"},
        },
    ]
    for frame in valid_frames:
        validator.validate(frame)

    invalid_frames = [
        # system.cancel requires params.request_id
        {"jsonrpc": "2.0", "id": "c-1", "method": "system.cancel"},
        # Unknown error code
        {"jsonrpc": "2.0", "id": "e-1", "error": {"code": -123, "message": "bad"}},
        # Progress out of range
        {
            "jsonrpc": "2.0",
            "method": "progress",
            "params": {"request_id": "r-1", "percent": 150, "message": "overflow"},
        },
    ]
    for frame in invalid_frames:
        assert not validator.is_valid(frame)


def test_dataset_and_kth_project_schema() -> None:
    validator = _load_validator("dataset.schema.json")

    dataset = {
        "id": "ds-1",
        "name": "Sample Series",
        "plugin_id": "sample_plugin",
        "source_file": "data.csv",
        "series": [{"name": "x", "label": "X", "unit": "nm", "values": [1.0, 2.0, 3.0]}],
        "outlier_mask": [False, False, True],
        "metadata": {"operator": "lab"},
        "created_at": "2026-12-21T15:00:00Z",
    }
    validator.validate(dataset)

    project = {
        "schema_version": "1.0.0",
        "app_version": "0.1.0",
        "name": "Phase 0 Project",
        "active_plugin": None,
        "datasets": [dataset],
        "workspace_state": {"theme": "dark"},
        "created_at": "2026-12-21T15:00:00Z",
        "updated_at": "2026-12-21T15:01:00Z",
    }
    validator.validate(project)

    styled_project = dict(
        project,
        plot_style={
            "preset": "origin_publication",
            "palette": "okabe_ito",
            "dpi": 600,
            "format": "SVG",
            "grid": False,
            "ticks_in": True,
            "minor_ticks": True,
            "box_frame": True,
            "font_family": "sans-serif",
            "font_size": 11.0,
            "line_width": 1.5,
            "marker_size": 3.8,
            "spine_width": 1.1,
            "figure_width_in": 7.2,
            "figure_height_in": 5.0,
        },
    )
    validator.validate(styled_project)

    bad_style_project = dict(project, plot_style={"preset": "unknown_preset", "dpi": 50})
    assert not validator.is_valid(bad_style_project)

    # New Lote 6 plot_style options remain backwards-compatible with schema_version 1.0.0.
    for preset_id in ("acs_single", "acs_double", "nature_single", "abnt_thesis"):
        for legend_loc in ("outside_top", "outside_bottom", "hidden"):
            extended_style_project = dict(
                project,
                plot_style={
                    "preset": preset_id,
                    "palette": "grayscale_pub",
                    "decimal_comma": True,
                    "legend_loc": legend_loc,
                },
            )
            validator.validate(extended_style_project)

    assert not validator.is_valid(dict(project, plot_style={"palette": "neon_rainbow"}))
    assert not validator.is_valid(dict(project, plot_style={"legend_loc": "diagonal_corner"}))
    assert not validator.is_valid(dict(project, plot_style={"decimal_comma": "sim"}))

    bad_project = dict(project, schema_version="2.0.0")
    assert not validator.is_valid(bad_project)
