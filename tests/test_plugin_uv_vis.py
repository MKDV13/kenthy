"""Focused tests for UV-Vis parsing, analysis, batching, laziness, and export."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from jsonschema import Draft202012Validator

from engine.protocol import CancelledError
from engine.plugins.uv_vis.analysis import PLANCK_LIGHT_EV_NM, analyze_spectrum
from engine.plugins.uv_vis.parser import parse_spectrum_bytes
from engine.plugins.uv_vis.plotting import render_uv_vis_figure
from engine.plugins.uv_vis.plugin import handle_action

REPO_ROOT = Path(__file__).resolve().parent.parent
DATASET_SCHEMA = json.loads(
    (REPO_ROOT / "schemas" / "dataset.schema.json").read_text(encoding="utf-8")
)


def _spectrum_for_gap(gap_ev: float, kind: str) -> tuple[list[float], list[float]]:
    energy = np.linspace(gap_ev + 0.04, gap_ev + 1.2, 36)
    if kind == "direct":
        absorbance = np.sqrt(energy - gap_ev) / energy
    else:
        absorbance = (energy - gap_ev) ** 2 / energy
    wavelength = PLANCK_LIGHT_EV_NM / energy
    return wavelength.tolist(), absorbance.tolist()


def _emit(_percent: float, _message: str, _stage: str | None = None) -> None:
    return None


def test_parser_normalizes_absorbance_and_transmittance_and_matches_dataset_schema() -> None:
    csv_text = (
        "Wavelength (nm),Transmittance (%)\n"
        "300,50\n"
        "350,25\n"
        "400,10\n"
        "450,5\n"
    )
    dataset = parse_spectrum_bytes(csv_text.encode(), "sample.asc")
    Draft202012Validator(DATASET_SCHEMA).validate(dataset)
    values = {series["name"]: series for series in dataset["series"]}
    assert values["wavelength"]["unit"] == "nm"
    assert values["absorbance"]["unit"] == "AU"
    assert values["transmittance"]["values"] == pytest.approx([0.5, 0.25, 0.1, 0.05])
    assert values["absorbance"]["values"] == pytest.approx([0.30103, 0.60206, 1.0, 1.30103])

    one_percent = parse_spectrum_bytes(
        b"Wavelength (nm),Transmittance (%)\n300,1\n350,0.5\n400,0.25\n",
        "low-transmission.csv",
    )
    low_t = next(series["values"] for series in one_percent["series"] if series["name"] == "transmittance")
    assert low_t == pytest.approx([0.01, 0.005, 0.0025])

    decimal_comma = (
        "Wavelength (nm);Absorbance (AU)\n"
        "300,0;0,20\n350,0;0,35\n400,0;0,50\n"
    )
    parsed_comma = parse_spectrum_bytes(decimal_comma.encode(), "decimal.csv")
    vals = {series["name"]: series["values"] for series in parsed_comma["series"]}
    assert vals["wavelength"] == pytest.approx([300, 350, 400])
    assert vals["absorbance"] == pytest.approx([0.2, 0.35, 0.5])


@pytest.mark.parametrize("kind", ["direct", "indirect"])
def test_tauc_bandgap_recovery_and_units(kind: str) -> None:
    wavelength, absorbance = _spectrum_for_gap(2.0, kind)
    result = analyze_spectrum(wavelength, absorbance)
    assert result["units"]["wavelength"] == "nm"
    assert result["units"]["bandgap"] == "eV"
    assert result["tauc"][kind]["bandgap_ev"] == pytest.approx(2.0, abs=1e-9)
    assert len(result["tauc"][kind]["photon_energy_ev"]) == len(wavelength)


def test_tauc_uses_physical_absorption_coefficient_when_thickness_is_supplied() -> None:
    wavelength, absorbance = _spectrum_for_gap(1.8, "direct")
    result = analyze_spectrum(wavelength, absorbance, thickness_cm=0.01)
    assert result["absorption_unit"] == "cm⁻¹"
    assert result["units"]["absorption_coefficient"] == "cm⁻¹"
    assert result["tauc"]["direct"]["bandgap_ev"] == pytest.approx(1.8, abs=1e-9)


def test_batch_returns_item_results_and_propagates_cancel_code() -> None:
    wavelength, absorbance = _spectrum_for_gap(2.0, "direct")
    params = {
        "items": [
            {"name": "one", "wavelength_nm": wavelength, "absorbance_au": absorbance},
            {"name": "two", "wavelength_nm": wavelength, "absorbance_au": absorbance},
        ]
    }
    progress: list[float] = []
    result = handle_action(
        "batch_process",
        params,
        lambda percent, _message, _stage=None: progress.append(percent),
        threading.Event(),
    )
    assert result["summary"]["succeeded"] == 2
    assert result["results"][0]["result"]["analysis"]["tauc"]["direct"]["bandgap_ev"] == pytest.approx(2.0)
    assert progress[0] == 0
    assert progress[-1] == 100

    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(CancelledError) as exc:
        handle_action("batch_process", params, _emit, cancelled)
    assert exc.value.code == -32001


def test_plugin_imports_are_lazy_and_prepare_action_is_thread_safe() -> None:
    lazy_code = (
        "import sys; "
        "import engine.plugins.uv_vis.plugin; "
        "import engine.plugins.uv_vis.parser; "
        "import engine.plugins.uv_vis.analysis; "
        "import engine.plugins.uv_vis.plotting; "
        "blocked=('matplotlib','numpy','scipy','pandas'); "
        "assert not [name for name in blocked if name in sys.modules]"
    )
    lazy = subprocess.run(
        [sys.executable, "-c", lazy_code],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert lazy.returncode == 0, lazy.stdout + lazy.stderr

    prepare_code = (
        "from concurrent.futures import ThreadPoolExecutor; "
        "from engine.plugins.uv_vis.plugin import prepare_action; "
        "actions=['parse_files','analyze_spectrum','export_figure','batch_process']*3; "
        "pool=ThreadPoolExecutor(max_workers=8); "
        "list(pool.map(prepare_action, actions)); pool.shutdown();"
    )
    prepared = subprocess.run(
        [sys.executable, "-c", prepare_code],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert prepared.returncode == 0, prepared.stdout + prepared.stderr


def test_export_writes_atomically_and_overwrites_existing_file(tmp_path: Path) -> None:
    wavelength, absorbance = _spectrum_for_gap(2.0, "direct")
    target = tmp_path / "uv_vis.png"
    target.write_bytes(b"old")
    result: dict[str, Any] = render_uv_vis_figure(
        [{"label": "sample", "wavelength_nm": wavelength, "absorbance_au": absorbance}],
        fmt="PNG",
        dpi=300,
        output_path=target,
        overwrite=True,
    )
    assert result["output_path"] == str(target)
    assert target.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert not list(tmp_path.glob("*.tmp"))
