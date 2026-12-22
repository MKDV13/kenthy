"""Focused tests for EIS parsing, normalization, cancellation, and export."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from engine.plugins.eis.analysis import analyze_spectrum
from engine.plugins.eis.parser import parse_eis_bytes
from engine.plugins.eis.plugin import handle_action
from engine.protocol import CancelledError

REPO_ROOT = Path(__file__).resolve().parent.parent
DATASET_SCHEMA = json.loads(
    (REPO_ROOT / "schemas" / "dataset.schema.json").read_text(encoding="utf-8")
)


def _emit(_percent: float, _message: str, _stage: str | None = None) -> None:
    return None


def _spectrum() -> dict[str, list[float]]:
    return {
        "frequency_hz": [1.0, 10.0, 100.0],
        "z_real_ohm": [12.0, 7.0, 4.0],
        "z_imag_ohm": [-3.0, -2.0, -1.0],
    }


def test_parser_normalizes_units_and_matches_dataset_schema() -> None:
    content = (
        "Instrument: potentiostat\n"
        "Frequency (kHz);Z' (kΩ);Z'' (kΩ);Phase (rad)\n"
        "0,1;2,0;-1,0;-0,5\n"
        "1,0;1,0;-0,5;-0,4\n"
        "10,0;0,5;-0,1;-0,2\n"
    ).encode("utf-8")
    dataset = parse_eis_bytes(content, "sample.csv")
    Draft202012Validator(DATASET_SCHEMA).validate(dataset)
    values = {series["name"]: series for series in dataset["series"]}
    assert values["frequency"]["values"] == pytest.approx([100.0, 1000.0, 10000.0])
    assert values["z_real"]["values"] == pytest.approx([2000.0, 1000.0, 500.0])
    assert values["z_imag"]["values"] == pytest.approx([-1000.0, -500.0, -100.0])
    assert values["phase"]["values"] == pytest.approx([-0.5 * 180 / 3.141592653589793, -0.4 * 180 / 3.141592653589793, -0.2 * 180 / 3.141592653589793])
    assert dataset["metadata"]["normalized_frequency_unit"] == "Hz"
    assert dataset["metadata"]["normalized_impedance_unit"] == "Ω"


def test_analysis_sorts_spectrum_and_computes_basic_metrics() -> None:
    result = analyze_spectrum(
        [100.0, 1.0, 10.0],
        [4.0, 12.0, 7.0],
        [-1.0, -3.0, -2.0],
    )
    assert result["frequency_hz"] == [1.0, 10.0, 100.0]
    assert result["magnitude_ohm"] == pytest.approx([12.3693168769, 7.2801098893, 4.123105626])
    assert result["phase_deg"] == pytest.approx(
        [-14.0362434679, -15.9453959009, -14.0362434679]
    )
    assert result["metrics"]["high_frequency_resistance_ohm"] == 4.0
    assert result["metrics"]["low_frequency_resistance_ohm"] == 12.0
    assert result["units"] == {"frequency": "Hz", "impedance": "Ω", "phase": "°"}


def test_file_import_and_atomic_plot_export_are_isolated_to_tmp_path(tmp_path: Path) -> None:
    source = tmp_path / "measurement.csv"
    source.write_text(
        "Frequency (Hz),Z' (Ohm),Z'' (Ohm)\n"
        "1,12,-3\n10,7,-2\n100,4,-1\n",
        encoding="utf-8",
    )
    parsed = handle_action(
        "parse_files",
        {"files": [{"name": source.name, "path": str(source)}]},
        _emit,
        threading.Event(),
    )
    assert parsed["datasets"][0]["source_file"] == source.name

    output = tmp_path / "eis.png"
    output.write_bytes(b"old")
    result: dict[str, Any] = handle_action(
        "export_figure",
        {
            "output_path": str(output),
            "overwrite": True,
            "series": [_spectrum()],
        },
        _emit,
        threading.Event(),
    )
    assert result["output_path"] == str(output)
    assert output.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert set(tmp_path.iterdir()) == {source, output}


def test_batch_cancel_uses_json_rpc_code_minus_32001() -> None:
    progress: list[float] = []
    completed = handle_action(
        "batch_process",
        {
            "items": [
                {"name": "sample", **_spectrum()},
                {"name": "second", **_spectrum()},
            ]
        },
        lambda percent, _message, _stage=None: progress.append(percent),
        threading.Event(),
    )
    assert completed["summary"]["succeeded"] == 2
    assert progress[0] == 0
    assert progress[-1] == 100

    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(CancelledError) as exc:
        handle_action(
            "batch_process",
            {"items": [{"name": "sample", **_spectrum()}]},
            _emit,
            cancelled,
        )
    assert exc.value.code == -32001


def test_plugin_imports_do_not_load_scientific_or_plotting_dependencies() -> None:
    code = (
        "import sys; "
        "import engine.plugins.eis.plugin; "
        "import engine.plugins.eis.parser; "
        "import engine.plugins.eis.analysis; "
        "import engine.plugins.eis.plotting; "
        "blocked=('matplotlib','numpy','scipy','pandas'); "
        "assert not [name for name in blocked if name in sys.modules]"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
