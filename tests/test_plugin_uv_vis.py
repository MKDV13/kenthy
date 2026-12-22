"""Focused tests for UV-Vis parsing, analysis, Beer-Lambert, batching, laziness, and export."""

from __future__ import annotations

import json
import math
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from jsonschema import Draft202012Validator

from engine.protocol import CancelledError, RpcError
from engine.plugins.uv_vis.analysis import (
    PLANCK_LIGHT_EV_NM,
    analyze_beer_lambert,
    analyze_spectrum,
)
from engine.plugins.uv_vis.parser import parse_spectra_bytes, parse_spectrum_bytes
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


def _series_map(dataset: dict[str, Any]) -> dict[str, list[float]]:
    return {series["name"]: series["values"] for series in dataset["series"]}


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
    vals = _series_map(parsed_comma)
    assert vals["wavelength"] == pytest.approx([300, 350, 400])
    assert vals["absorbance"] == pytest.approx([0.2, 0.35, 0.5])


def test_parser_uses_real_decimal_dialect_tsv_encodings_and_fortran_exponents(tmp_path: Path) -> None:
    # US dot decimal with scientific notation and Fortran D exponent in .tsv
    us_tsv = (
        "Wavelength (nm)\tAbsorbance (AU)\n"
        "300.0\t1.25D-01\n"
        "350.0\t2.50e-01\n"
        "400.0\t1,000.5e-03\n"
    )
    p_us = tmp_path / "us_run.tsv"
    p_us.write_bytes(us_tsv.encode("utf-16"))
    ds_us = parse_spectrum_bytes(p_us.read_bytes(), p_us.name)
    Draft202012Validator(DATASET_SCHEMA).validate(ds_us)
    assert ds_us["metadata"]["encoding"] == "utf-16"
    assert ds_us["metadata"]["decimal"] == "."
    assert _series_map(ds_us)["absorbance"] == pytest.approx([0.125, 0.25, 1.0005])

    # BR comma decimal in CP1252 .tsv with both absorbance and transmittance
    br_tsv = (
        "Comprimento de onda (nm)\tAbsorbância (AU)\tTransmitância (%)\n"
        "300,0\t0,301\t50,0\n"
        "350,0\t0,602\t25,0\n"
        "400,0\t1,000\t10,0\n"
    )
    p_br = tmp_path / "br_run.tsv"
    p_br.write_bytes(br_tsv.encode("cp1252"))
    ds_br = parse_spectrum_bytes(p_br.read_bytes(), p_br.name)
    Draft202012Validator(DATASET_SCHEMA).validate(ds_br)
    assert ds_br["metadata"]["encoding"] == "cp1252"
    assert ds_br["metadata"]["decimal"] == ","
    vals_br = _series_map(ds_br)
    assert vals_br["absorbance"] == pytest.approx([0.301, 0.602, 1.0])
    assert vals_br["transmittance"] == pytest.approx([0.5, 0.25, 0.1])

    # US comma-delimited with dot decimal must NOT parse absorbance/transmittance with ','
    us_abs_trans = (
        "Wavelength (nm),Absorbance (AU),Transmittance (%)\n"
        "300.0,0.301,50.0\n"
        "350.0,0.602,25.0\n"
        "400.0,1.000,10.0\n"
    )
    ds_at = parse_spectrum_bytes(us_abs_trans.encode("utf-8"), "us_at.csv")
    vals_at = _series_map(ds_at)
    assert vals_at["absorbance"] == pytest.approx([0.301, 0.602, 1.0])
    assert vals_at["transmittance"] == pytest.approx([0.5, 0.25, 0.1])


def test_parser_supports_cary_paired_with_ragged_columns_and_footer() -> None:
    cary_text = (
        "Sample Alpha,,Sample Beta,,\n"
        "Wavelength (nm),Abs,Wavelength (nm),Abs\n"
        "800,0.01,800,0.02\n"
        "700,0.05,700,0.08\n"
        "600,0.12,600,0.15\n"
        "500,0.25,,\n"
        "400,0.40,,\n"
        "Collection Time: 2026-12-22 04:00:00\n"
        "Operator: Lab\n"
        "Scan Rate: 600 nm/min\n"
    )
    result = handle_action(
        "parse_files",
        {"files": [{"name": "cary.csv", "content_text": cary_text}]},
        _emit,
        threading.Event(),
    )
    datasets = result["datasets"]
    assert len(datasets) == 2
    assert result["errors"] == []
    json.dumps(result, allow_nan=False)

    for ds in datasets:
        Draft202012Validator(DATASET_SCHEMA).validate(ds)
        assert ds["metadata"]["layout"] == "cary_paired"

    assert datasets[0]["name"] == "Sample Alpha"
    assert datasets[1]["name"] == "Sample Beta"
    assert _series_map(datasets[0])["wavelength"] == pytest.approx([400, 500, 600, 700, 800])
    assert _series_map(datasets[0])["absorbance"] == pytest.approx([0.40, 0.25, 0.12, 0.05, 0.01])
    assert _series_map(datasets[1])["wavelength"] == pytest.approx([600, 700, 800])
    assert _series_map(datasets[1])["absorbance"] == pytest.approx([0.15, 0.08, 0.02])


def test_parser_supports_sequential_blocks_and_matrices() -> None:
    seq_text = (
        "Sample: Film A\n"
        "Wavelength (nm),Abs\n"
        "300,0.50\n"
        "400,0.20\n"
        "500,0.05\n"
        "\n"
        "Sample: Film B\n"
        "Wavelength (nm),Abs\n"
        "300,0.80\n"
        "400,0.35\n"
        "500,0.09\n"
    )
    seq_datasets = parse_spectra_bytes(seq_text.encode("utf-8"), "runs.txt")
    assert len(seq_datasets) == 2
    assert [d["name"] for d in seq_datasets] == ["Film A", "Film B"]
    assert all(d["metadata"]["layout"] == "sequential_block" for d in seq_datasets)
    assert _series_map(seq_datasets[1])["absorbance"] == pytest.approx([0.80, 0.35, 0.09])

    matrix_text = (
        "Wavelength (nm),S1,S2,S3\n"
        "300,0.10,0.20,0.30\n"
        "400,0.15,0.25,0.35\n"
        "500,0.05,0.10,0.15\n"
    )
    matrix_datasets = parse_spectra_bytes(matrix_text.encode("utf-8"), "matrix.csv")
    assert len(matrix_datasets) == 3
    assert [d["name"] for d in matrix_datasets] == ["S1", "S2", "S3"]
    assert all(d["metadata"]["layout"] == "matrix" for d in matrix_datasets)
    assert _series_map(matrix_datasets[2])["absorbance"] == pytest.approx([0.30, 0.35, 0.15])

    matrix_trans = (
        "Wavelength (nm),T1 (%T),T2 (%T)\n"
        "300,50,100\n"
        "400,25,102\n"
        "500,10,95\n"
    )
    t_datasets = parse_spectra_bytes(matrix_trans.encode("utf-8"), "matrix_t.csv")
    assert len(t_datasets) == 2
    assert _series_map(t_datasets[1])["transmittance"] == pytest.approx([1.0, 1.02, 0.95])


def test_parser_units_overflow_negatives_over_100t_dedupe_and_sort() -> None:
    # µm header + separate unit row
    um_text = (
        "Wavelength,Abs\n"
        "µm,AU\n"
        "0.500,0.10\n"
        "0.300,0.60\n"
        "0.400,0.30\n"
    )
    ds_um = parse_spectrum_bytes(um_text.encode("utf-8"), "um.tsv")
    assert ds_um["metadata"]["source_wavelength_unit"] == "µm"
    assert _series_map(ds_um)["wavelength"] == pytest.approx([300.0, 400.0, 500.0])
    assert _series_map(ds_um)["absorbance"] == pytest.approx([0.60, 0.30, 0.10])

    # Å header
    ang_text = (
        "Wavelength (Å),Absorbance\n"
        "3000,0.4\n"
        "4000,0.2\n"
        "5000,0.1\n"
    )
    ds_ang = parse_spectrum_bytes(ang_text.encode("utf-8"), "ang.dat")
    assert ds_ang["metadata"]["source_wavelength_unit"] == "Å"
    assert _series_map(ds_ang)["wavelength"] == pytest.approx([300.0, 400.0, 500.0])

    # OFLO/NaN intercalated + negative absorbance + duplicate wavelengths + unsorted
    messy_text = (
        "Wavelength (nm),Absorbance (AU)\n"
        "500,-0.015\n"
        "400,OFLO\n"
        "350,NaN\n"
        "300,0.40\n"
        "300,0.60\n"
        "450,0.12\n"
        "550,0.00\n"
    )
    ds_messy = parse_spectrum_bytes(messy_text.encode("utf-8"), "messy.csv")
    json.dumps(ds_messy, allow_nan=False)
    Draft202012Validator(DATASET_SCHEMA).validate(ds_messy)
    vals = _series_map(ds_messy)
    assert vals["wavelength"] == pytest.approx([300.0, 450.0, 500.0, 550.0])
    assert vals["absorbance"] == pytest.approx([0.50, 0.12, -0.015, 0.0])
    assert ds_messy["metadata"]["overflow_points_count"] == 1
    assert ds_messy["metadata"]["dropped_non_finite_count"] == 1
    assert ds_messy["metadata"]["duplicate_wavelengths_merged"] == 1
    assert ds_messy["metadata"]["sorted_ascending"] is True

    # >100%T as fraction (1.015) must NOT be divided by 100
    frac_over_1 = (
        "Wavelength (nm),Transmittance\n"
        "400,1.015\n"
        "500,0.950\n"
        "600,0.500\n"
    )
    ds_over = parse_spectrum_bytes(frac_over_1.encode("utf-8"), "over_frac.csv")
    vals_over = _series_map(ds_over)
    assert vals_over["transmittance"] == pytest.approx([1.015, 0.95, 0.5])
    assert vals_over["absorbance"][0] == pytest.approx(-math.log10(1.015))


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


def test_analysis_outlier_mask_baseline_normalization_saturation_and_derivative() -> None:
    wl = np.linspace(300.0, 900.0, 121)
    peak = 1.8 * np.exp(-0.5 * ((wl - 500.0) / 25.0) ** 2)
    baseline_shift = 0.08
    absorbance = peak + baseline_shift

    # Inject an outlier spike and a saturated plateau
    mask = [False] * len(wl)
    mask[10] = True
    absorbance[10] = 9.9
    sat_res = analyze_spectrum(
        wl.tolist(),
        absorbance.tolist(),
        outlier_mask=mask,
        baseline_offset=True,
        normalization="peak",
        saturation_threshold_au=1.7,
        derivative_window=11,
        derivative_polyorder=3,
    )
    json.dumps(sat_res, allow_nan=False)
    assert sat_res["n_masked_excluded"] == 1
    assert sat_res["baseline"]["applied"] is True
    assert sat_res["baseline"]["offset_au"] == pytest.approx(baseline_shift, abs=1e-3)
    assert sat_res["normalization"]["mode"] == "peak"
    assert sat_res["normalization"]["applied"] is True
    assert max(sat_res["normalized_absorbance"]) == pytest.approx(1.0)
    assert sat_res["absorbance_au"][-1] == pytest.approx(0.0, abs=1e-3)
    assert sat_res["saturation"]["detected"] is True
    assert any(p["is_saturated"] for p in sat_res["peaks"])

    # Derivative should be positive on rising edge (< 500 nm) and negative on falling edge (> 500 nm)
    deriv = sat_res["derivative"]
    assert deriv["unit"] == "AU/nm"
    # Masking index 10 creates a 10 nm gap in the 5 nm grid, triggering non-uniform SavGol derivative
    assert deriv["method"] == "savgol_smooth_gradient"
    assert deriv["lambda_max_da_nm"] < 500.0
    assert deriv["lambda_min_da_nm"] > 500.0

    # Unmasked uniform grid uses direct uniform SavGol derivative
    uniform_res = analyze_spectrum(wl.tolist(), (peak + baseline_shift).tolist(), derivative_window=11, derivative_polyorder=3)
    assert uniform_res["derivative"]["method"] == "savgol_uniform"
    assert uniform_res["derivative"]["lambda_max_da_nm"] < 500.0
    assert uniform_res["derivative"]["lambda_min_da_nm"] > 500.0

    # Minmax normalization and baseline window outside spectral range
    short_wl = np.array([300.0, 350.0, 420.0, 500.0])
    short_abs = np.array([0.2, 0.8, 0.5, 0.2])
    short_res = analyze_spectrum(
        short_wl.tolist(),
        short_abs.tolist(),
        baseline_offset=True,
        normalization="minmax",
    )
    assert short_res["baseline"]["applied"] is False
    assert short_res["baseline"]["offset_au"] is None
    assert min(short_res["normalized_absorbance"]) == pytest.approx(0.0)
    assert max(short_res["normalized_absorbance"]) == pytest.approx(1.0)
    assert short_res["derivative"]["method"] == "gradient"

    # Flat-top clipping detection below threshold
    clip_wl = np.linspace(400.0, 600.0, 41)
    clip_abs = np.minimum(2.2 * np.exp(-0.5 * ((clip_wl - 500.0) / 30.0) ** 2), 1.8)
    clip_res = analyze_spectrum(clip_wl.tolist(), clip_abs.tolist(), saturation_threshold_au=2.5)
    assert clip_res["saturation"]["detected"] is True
    assert clip_res["saturation"]["flat_top_detected"] is True

    # >100%T fraction accepted by analyze_spectrum
    over_res = analyze_spectrum([400.0, 500.0, 600.0], transmittance_fraction=[1.02, 0.9, 0.5])
    assert over_res["absorbance_au"][0] == pytest.approx(-math.log10(1.02))


def test_tauc_auto_window_on_s_curve_and_makula_baseline() -> None:
    # Realistic S-curve: flat low-E tail + linear direct edge (Eg = 2.6 eV) + high-E saturation
    energy = np.linspace(1.6, 4.2, 130)
    eg_true = 2.6
    # Construct Tauc Y = (alpha*hv)^2
    tauc_y = np.where(
        energy <= eg_true,
        0.05,
        np.where(energy <= 3.3, 0.05 + 4.0 * (energy - eg_true), 0.05 + 4.0 * (3.3 - eg_true) + 0.15 * (energy - 3.3)),
    )
    absorbance = np.sqrt(tauc_y) / energy
    wavelength = PLANCK_LIGHT_EV_NM / energy

    auto_res = analyze_spectrum(wavelength.tolist(), absorbance.tolist())
    direct_auto = auto_res["tauc"]["direct"]
    assert direct_auto["auto_window"] is True
    assert direct_auto["r_squared"] > 0.995
    assert direct_auto["bandgap_ev"] == pytest.approx(eg_true, abs=0.05)

    # Spectrum with elevated sub-bandgap baseline -> Makuła recovers Eg = 2.6 eV better than standard Tauc
    base_y = 0.6 + 0.35 * energy
    tauc_y_makula = np.where(
        energy <= eg_true,
        base_y,
        base_y + 5.0 * (energy - eg_true),
    )
    abs_makula = np.sqrt(tauc_y_makula) / energy
    wl_makula = PLANCK_LIGHT_EV_NM / energy

    mk_res = analyze_spectrum(
        wl_makula.tolist(),
        abs_makula.tolist(),
        fit_min_ev=2.7,
        fit_max_ev=3.4,
        makula_baseline=True,
        makula_baseline_min_ev=1.6,
        makula_baseline_max_ev=2.4,
    )
    json.dumps(mk_res, allow_nan=False)
    mk = mk_res["tauc"]["direct"]["makula"]
    assert mk["enabled"] is True
    assert mk["applied"] is True
    assert mk["bandgap_ev"] == pytest.approx(eg_true, abs=0.03)
    assert mk_res["tauc"]["direct"]["bandgap_ev"] == pytest.approx(eg_true, abs=0.03)
    # Standard x-axis intercept ignores sub-bandgap baseline and underestimates Eg
    assert mk_res["tauc"]["direct"]["bandgap_standard_ev"] < eg_true - 0.15


def test_analyze_beer_lambert_action_and_edge_cases() -> None:
    conc = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]
    true_eps = 0.25
    absorb = [0.02 + true_eps * c for c in conc]
    # Inject one masked outlier
    conc_out = [*conc, 6.0]
    abs_out = [*absorb, 0.30]
    mask = [False] * 6 + [True]

    res = handle_action(
        "analyze_beer_lambert",
        {
            "concentrations": conc_out,
            "absorbances": abs_out,
            "outlier_mask": mask,
            "path_length_cm": 2.0,
            "concentration_unit": "mmol/L",
            "wavelength_nm": 520.0,
            "unknown_absorbances": [0.52, 1.80],
            "unknown_labels": ["U1", "U2"],
            "blank_std_au": 0.005,
        },
        _emit,
        threading.Event(),
    )
    json.dumps(res, allow_nan=False)
    assert res["n_points"] == 6
    assert res["n_masked_excluded"] == 1
    assert res["slope"] == pytest.approx(true_eps, abs=1e-9)
    assert res["intercept"] == pytest.approx(0.02, abs=1e-9)
    assert res["molar_absorptivity"] == pytest.approx(true_eps / 2.0, abs=1e-9)
    assert res["r_squared"] == pytest.approx(1.0, abs=1e-12)
    assert res["lod"] == pytest.approx(3.3 * 0.005 / true_eps, abs=1e-9)
    assert res["loq"] == pytest.approx(10.0 * 0.005 / true_eps, abs=1e-9)
    assert res["predictions"][0]["concentration"] == pytest.approx(2.0, abs=1e-9)
    assert res["predictions"][0]["in_calibration_range"] is True
    assert res["predictions"][1]["in_calibration_range"] is False

    # Direct function call through origin
    origin_res = analyze_beer_lambert([1.0, 2.0, 3.0], [0.4, 0.8, 1.2], include_intercept=False)
    assert origin_res["intercept"] == 0.0
    assert origin_res["slope"] == pytest.approx(0.4, abs=1e-9)

    # Cancel propagation
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(CancelledError) as exc:
        handle_action(
            "analyze_beer_lambert",
            {"concentrations": conc, "absorbances": absorb},
            _emit,
            cancelled,
        )
    assert exc.value.code == -32001

    # Invalid mask length
    with pytest.raises(RpcError):
        handle_action(
            "analyze_beer_lambert",
            {"concentrations": conc, "absorbances": absorb, "outlier_mask": [True]},
            _emit,
            threading.Event(),
        )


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
        "actions=['parse_files','analyze_spectrum','analyze_beer_lambert','export_figure','batch_process']*3; "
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
    assert result["plugin_id"] == "uv_vis"
    assert result["format"] == "PNG"
    assert result["dpi"] == 300
    assert result["mime_type"] == "image/png"
    assert result["byte_size"] == target.stat().st_size
    assert result["output_path"] == str(target)
    assert isinstance(result["plot_style"], dict)
    assert "image_base64" not in result
    assert "base64" not in result
    assert target.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert not list(tmp_path.glob("*.tmp"))

    mem_res = render_uv_vis_figure(
        [{"label": "sample", "wavelength_nm": wavelength, "absorbance_au": absorbance}],
        plot_style={"preset": "abnt_thesis", "palette": "grayscale_pub", "legend_loc": "outside_top"},
    )
    assert mem_res["plugin_id"] == "uv_vis"
    assert mem_res["output_path"] is None
    assert mem_res["image_base64"] == mem_res["base64"]
    assert mem_res["byte_size"] > 0
    assert mem_res["plot_style"]["decimal_comma"] is True
