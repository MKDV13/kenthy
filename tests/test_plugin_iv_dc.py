"""Isolated tests and numerical oracle validation for plugin ``iv_dc``.

All filesystem writes stay strictly inside ``tmp_path``. The oracle test against
the sibling ``../lab-suite/core/iv_core.py`` module gracefully skips on CI when
that sibling checkout is absent, and must pass locally with zero divergences.
"""

from __future__ import annotations

import base64
import json
import os
import queue
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import matplotlib.pyplot as plt
import numpy as np
import pytest
from jsonschema import Draft202012Validator

from engine.core import tabular as core_tabular
from engine.plugins.iv_dc import parser as iv_parser
from engine.plugins.iv_dc.analysis import (
    analyze_hysteresis_on_grid,
    compute_differential_conductance,
    compute_linear_residuals,
    compute_rectification_ratio,
    extract_opv_parameters,
    fit_ohmic_regime,
    prepare_semilog,
    summarize_opv_comparison,
)
from engine.plugins.iv_dc.parser import parse_iv_bytes
from engine.plugins.iv_dc.plotting import render_iv_figure
from scripts.oracle_compare import compare_numeric_payloads

REPO_ROOT = Path(__file__).resolve().parent.parent
LAB_SUITE_ROOT = REPO_ROOT.parent / "lab-suite"
LAB_SUITE_IV_CORE = LAB_SUITE_ROOT / "core" / "iv_core.py"
ORACLE_SCRIPT = REPO_ROOT / "scripts" / "oracle_compare.py"

DATASET_SCHEMA = json.loads((REPO_ROOT / "schemas" / "dataset.schema.json").read_text(encoding="utf-8"))
DATASET_VALIDATOR = Draft202012Validator(DATASET_SCHEMA)
RPC_SCHEMA = json.loads((REPO_ROOT / "schemas" / "rpc.schema.json").read_text(encoding="utf-8"))
RPC_VALIDATOR = Draft202012Validator(RPC_SCHEMA)


def _series_map(dataset: dict[str, Any]) -> dict[str, np.ndarray]:
    return {s["name"]: np.asarray(s["values"], dtype=float) for s in dataset["series"]}


def _make_biff2_xls(rows: list[list[Any]]) -> bytes:
    """Build a minimal valid binary BIFF2 ``.xls`` workbook readable by ``xlrd``."""

    def rec(rec_type: int, data: bytes = b"") -> bytes:
        return struct.pack("<HH", rec_type, len(data)) + data

    parts = [rec(0x0009, struct.pack("<HH", 0x0002, 0x0010))]  # BOF BIFF2 worksheet
    for r_idx, row in enumerate(rows):
        for c_idx, val in enumerate(row):
            if isinstance(val, (int, float)):
                parts.append(rec(0x0003, struct.pack("<HH3sd", r_idx, c_idx, b"\x00\x00\x00", float(val))))
            else:
                encoded = str(val).encode("latin-1", errors="replace")
                parts.append(
                    rec(0x0004, struct.pack("<HH3sB", r_idx, c_idx, b"\x00\x00\x00", len(encoded)) + encoded)
                )
    parts.append(rec(0x000A))  # EOF
    return b"".join(parts)


def _assert_no_non_finite(payload: Any, path: str = "<root>") -> None:
    if isinstance(payload, float):
        assert np.isfinite(payload), f"Non-finite float at {path}: {payload!r}"
    elif isinstance(payload, dict):
        for k, v in payload.items():
            _assert_no_non_finite(v, f"{path}.{k}")
    elif isinstance(payload, list):
        for i, item in enumerate(payload):
            _assert_no_non_finite(item, f"{path}[{i}]")


def test_plugin_discover_and_imports_stay_lazy() -> None:
    code = (
        "import sys; "
        "from engine.registry import PluginRegistry; "
        "reg = PluginRegistry(); "
        "reg.discover(); "
        "assert reg.list_errors() == []; "
        "import engine.core.batch; "
        "import engine.plugins.iv_dc.plugin; "
        "import engine.plugins.iv_dc.parser; "
        "import engine.plugins.iv_dc.analysis; "
        "import engine.plugins.iv_dc.plotting; "
        "forbidden = ('matplotlib', 'matplotlib.pyplot', 'scipy', 'pandas', 'numpy', 'xlrd'); "
        "loaded = [m for m in forbidden if m in sys.modules]; "
        "assert not loaded, f'Eager heavy imports detected: {loaded}'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_parse_multi_dialect_units_hysteresis_and_saturation(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # 1) CSV semicolon + decimal comma + mV / µA + cyclic hysteresis
    csv_br = (
        "Tempo (s);Tensão (mV);Corrente (µA)\n"
        "0,0;-1000;-20,0\n"
        "1,0;0;0,0\n"
        "2,0;1000;20,0\n"
        "3,0;0;2,0\n"
        "4,0;-1000;-18,0\n"
    ).encode("utf-8-sig")
    ds_br = parse_iv_bytes(csv_br, "amostra_br.csv")
    DATASET_VALIDATOR.validate(ds_br)
    s_br = _series_map(ds_br)
    assert np.allclose(s_br["voltage"], [-1.0, 0.0, 1.0, 0.0, -1.0])
    assert np.allclose(s_br["current"], [-20e-6, 0.0, 20e-6, 2e-6, -18e-6])
    assert ds_br["metadata"]["has_hysteresis"] is True
    assert ds_br["metadata"]["source_unit_v"] == "mV"
    assert ds_br["metadata"]["source_unit_i"] == "µA"

    # 2) TSV mixed text column + mA
    tsv_mixed = (
        "Estado\tTime (s)\tE (V)\tIm (mA)\n"
        "escuro\t0\t-1,0\t-5,0\n"
        "escuro\t1\t0,0\t0,0\n"
        "luz\t2\t1,0\t15,0\n"
    ).encode("utf-8-sig")
    ds_tsv = parse_iv_bytes(tsv_mixed, "diodo.tsv")
    DATASET_VALIDATOR.validate(ds_tsv)
    s_tsv = _series_map(ds_tsv)
    assert np.allclose(s_tsv["voltage"], [-1.0, 0.0, 1.0])
    assert np.allclose(s_tsv["current"], [-5e-3, 0.0, 15e-3])

    # 3) LabWorks log file with truncated lines and Source=Current / Measure=Voltage swap
    labworks_txt = "\n".join(
        [
            "LabWorks Log Data File",
            "[Header]",
            "Source Function=Current",
            "Measure Function=Voltage",
            "[Data]",
            "Time Stamp (sec),Source,Measure",
            "0.0,1.0e-6,0.5",
            "0.5,",
            "1.0,2.0e-6,1.0",
            "2.0,3.0e-6,1.5",
            "[Summary]",
            "Status=OK",
        ]
    ).encode("utf-8")
    ds_lw = parse_iv_bytes(labworks_txt, "swap_iv.txt")
    DATASET_VALIDATOR.validate(ds_lw)
    assert ds_lw["metadata"]["parser_origin"] == "labworks"
    s_lw = _series_map(ds_lw)
    assert np.allclose(s_lw["voltage"], [0.5, 1.0, 1.5])
    assert np.allclose(s_lw["current"], [1e-6, 2e-6, 3e-6])
    assert any("incompleta" in w for w in ds_lw["metadata"]["warnings"])

    # 4) Binary .xls (Keithley 4200 DrainV/DrainI) — must emit zero stdout bytes
    xls_bytes = _make_biff2_xls(
        [
            ["Keithley 4200-SCS", "IV Sweep"],
            ["DrainV (V)", "DrainI (mA)"],
            [-1.0, -2.0],
            [0.0, 0.0],
            [1.0, 2.0],
            [2.0, 4.0],
        ]
    )
    ds_xls = parse_iv_bytes(xls_bytes, "keithley4200.xls")
    DATASET_VALIDATOR.validate(ds_xls)
    assert ds_xls["metadata"]["parser_origin"] == "keithley_xls"
    s_xls = _series_map(ds_xls)
    assert np.allclose(s_xls["voltage"], [-1.0, 0.0, 1.0, 2.0])
    assert np.allclose(s_xls["current"], [-2e-3, 0.0, 2e-3, 4e-3])
    assert capsys.readouterr().out == ""

    # 5) Compliance / saturation plateau detection + current density J header
    dat_sat = (
        "Voltage (V)   Current (A)\n"
        "0.0   0.0\n"
        "1.0   0.5e-3\n"
        "2.0   1.0e-3\n"
        "3.0   1.0e-3\n"
        "4.0   1.0e-3\n"
    ).encode("utf-8")
    ds_sat = parse_iv_bytes(dat_sat, "compliance.dat")
    DATASET_VALIDATOR.validate(ds_sat)
    assert ds_sat["metadata"]["saturation_detected"] is True
    assert ds_sat["metadata"]["n_saturated_points"] == 3
    assert ds_sat["metadata"]["saturation_current_a"] == pytest.approx(1e-3, rel=1e-9)

    jv_csv = "Voltage (V),J (mA/cm²)\n0.0,-15.0\n0.5,-10.0\n0.8,0.0\n".encode("utf-8")
    ds_jv = parse_iv_bytes(jv_csv, "opv_j.csv")
    DATASET_VALIDATOR.validate(ds_jv)
    assert ds_jv["metadata"]["input_is_current_density"] is True
    assert ds_jv["metadata"]["input_j_unit"] == "mA/cm²"
    assert ds_jv["series"][1]["unit"] == "mA/cm²"


def test_ohmic_fit_window_and_outlier_mask() -> None:
    v = np.linspace(-2.0, 4.0, 61)
    # Non-linear below 0 V; exact ohmic R = 1000 Ω for V >= 0 V
    i = np.where(v >= 0.0, v / 1000.0 + 1e-5, v / 5000.0)
    mask = [False] * len(v)
    # Corrupt one point inside the ohmic window and mask it out
    outlier_idx = 40
    i[outlier_idx] = 0.05
    mask[outlier_idx] = True

    fit = fit_ohmic_regime(
        v, i, outlier_mask=mask, v_min=0.0, v_max=4.0, thickness_cm=0.02, area_cm2=0.10
    )
    assert fit["n_masked_excluded"] == 1
    assert fit["r_ohms"] == pytest.approx(1000.0, rel=1e-9)
    assert fit["conductance_s"] == pytest.approx(1e-3, rel=1e-9)
    assert fit["r2"] == pytest.approx(1.0, abs=1e-12)
    assert fit["intercept_a"] == pytest.approx(1e-5, abs=1e-12)
    assert fit["sigma_sm"] == pytest.approx(0.02, rel=1e-9)

    semi = prepare_semilog([-1.0, 0.0, 1.0], [-1e-4, 0.0, 5e-3], outlier_mask=[False, False, True])
    assert semi["voltage_v"] == [-1.0]
    assert semi["n_discarded"] == 2

    rr_inf = compute_rectification_ratio([-1.0, 0.0, 1.0], [0.0, 0.0, 1e-3], v0=1.0)
    assert rr_inf["is_infinite"] is True
    assert rr_inf["ratio"] is None
    _assert_no_non_finite(rr_inf)


def test_opv_extraction_mask_and_dark_curve() -> None:
    v = np.linspace(-0.2, 1.0, 121)
    # Realistic OPV J-V in mA/cm² (4th quadrant power generation, Voc ≈ 0.79 V)
    j_ma_cm2 = -15.0 + 1e-5 * (np.exp(18.0 * v) - 1.0)
    area_cm2 = 0.1
    i_amps = j_ma_cm2 * 1e-3 * area_cm2

    # Inject spike and mask it
    mask = [False] * len(v)
    i_corrupted = i_amps.copy()
    i_corrupted[60] = 5e-2
    mask[60] = True

    pv_clean = extract_opv_parameters(v, i_amps, area_cm2=area_cm2, irradiance=100.0)
    pv_masked = extract_opv_parameters(
        v, i_corrupted, outlier_mask=mask, area_cm2=area_cm2, irradiance=100.0
    )
    assert pv_clean["valid_pv"] is True
    assert pv_masked["valid_pv"] is True
    assert pv_masked["n_masked_excluded"] == 1
    assert pv_masked["metrics"]["j_sc_ma_cm2"] == pytest.approx(15.0, rel=1e-4)
    assert pv_masked["metrics"]["pce_pct"] == pytest.approx(pv_clean["metrics"]["pce_pct"], rel=1e-2)
    assert 0.5 < pv_clean["metrics"]["v_oc_v"] < 1.05
    assert 40.0 < pv_clean["metrics"]["ff_pct"] < 95.0

    # Sign inversion yields identical PV metrics
    pv_inv = extract_opv_parameters(v, -i_amps, area_cm2=area_cm2, irradiance=100.0, invert_current=True)
    assert pv_inv["metrics"]["pce_pct"] == pytest.approx(pv_clean["metrics"]["pce_pct"], rel=1e-12)

    # Dark curve produces no power and emits zero NaNs
    i_dark = 1e-6 * (np.exp(10.0 * v) - 1.0)
    pv_dark = extract_opv_parameters(v, i_dark, area_cm2=area_cm2, irradiance=100.0)
    assert pv_dark["valid_pv"] is False
    assert pv_dark["metrics"]["pce_pct"] is None
    _assert_no_non_finite(pv_dark)


def test_oracle_parity_against_lab_suite_iv_core(tmp_path: Path) -> None:
    if not LAB_SUITE_IV_CORE.is_file():
        pytest.skip(f"Sibling oracle repository not available at {LAB_SUITE_IV_CORE}")

    if str(LAB_SUITE_ROOT) not in sys.path:
        sys.path.insert(0, str(LAB_SUITE_ROOT))

    from core import iv_core  # type: ignore[import-not-found]

    # 1) Ohmic regression
    v_ohm = np.linspace(-5.0, 5.0, 41)
    i_ohm = v_ohm / 2500.0 + 1.5e-6
    act_ohm = fit_ohmic_regime(v_ohm, i_ohm, geom_factor=5.1)
    exp_ohm = iv_core.ajustar_regime_ohmico(v_ohm, i_ohm, fator_geom=5.1)

    # 2) Rectification
    v_diode = np.linspace(-2.0, 2.0, 81)
    i_diode = np.where(v_diode >= 0.0, 1e-3 * (np.exp(2.0 * v_diode) - 1.0), -1e-7 * (np.exp(-v_diode) - 1.0))
    act_rr = compute_rectification_ratio(v_diode, i_diode, v0=1.5)
    exp_rr = iv_core.calcular_razao_retificacao(v_diode, i_diode, v0=1.5)

    # 3) Differential conductance (dI/dV + SavGol)
    v_nl = np.linspace(-2.0, 2.0, 81)
    i_nl = 2e-4 * v_nl + 5e-5 * (v_nl**3)
    act_d = compute_differential_conductance(v_nl, i_nl, smooth_window=7)
    exp_d = iv_core.calcular_condutancia_diferencial(v_nl, i_nl, suavizar_janela=7)

    # 4) Hysteresis on grid
    v_grid = np.linspace(0.0, 2.0, 101)
    i_fwd = 1e-3 * v_grid + 2e-3
    i_rev = 1e-3 * v_grid
    act_h = analyze_hysteresis_on_grid(v_grid, i_fwd, i_rev, area_cm2=0.25)
    exp_h = iv_core.analisar_histerese_iv(v_grid, i_fwd, i_rev, area_cm2=0.25)

    # 5) Linear residuals (with and without intercept)
    v_res = np.linspace(-2.0, 2.0, 41)
    i_res = 2e-4 * v_res + 3e-5 * (v_res**3) + 1e-5
    act_res_int = compute_linear_residuals(v_res, i_res, geom_factor=5.1, include_intercept=True)
    exp_res_int = iv_core.calcular_residuo_linear_iv(
        v_res, i_res, fator_geom=5.1, incluir_intercepto=True
    )
    act_res_0 = compute_linear_residuals(v_res, i_res, geom_factor=5.1, include_intercept=False)
    exp_res_0 = iv_core.calcular_residuo_linear_iv(
        v_res, i_res, fator_geom=5.1, incluir_intercepto=False
    )

    # 6) Single-sweep OPV (Voc ≈ 0.79 V inside [-0.2, 1.0])
    v_pv = np.linspace(-0.2, 1.0, 121)
    i_pv = (-15.0 + 1e-5 * (np.exp(18.0 * v_pv) - 1.0)) * 1e-3 * 0.1
    act_pv = extract_opv_parameters(v_pv, i_pv, area_cm2=0.1, irradiance=100.0)
    exp_pv = iv_core.extrair_parametros_fotovoltaicos(v_pv, i_pv, area_cm2=0.1, irradiancia=100.0)

    # 7) Cyclic OPV
    v_pv_cyc = np.concatenate([v_pv, v_pv[::-1]])
    i_pv_cyc = np.concatenate([i_pv, i_pv[::-1] * 0.96])
    act_cyc = extract_opv_parameters(v_pv_cyc, i_pv_cyc, area_cm2=0.1, irradiance=100.0)
    exp_cyc = iv_core.extrair_parametros_fotovoltaicos(v_pv_cyc, i_pv_cyc, area_cm2=0.1, irradiancia=100.0)

    actual_payload = {
        "ohmic": {
            "slope": act_ohm["slope_a_per_v"],
            "intercept": act_ohm["intercept_a"],
            "r_ohms": act_ohm["r_ohms"],
            "r2": act_ohm["r2"],
            "rmse_a": act_ohm["rmse_a"],
            "sigma_sm": act_ohm["sigma_sm"],
            "resistivity_ohm_m": act_ohm["resistivity_ohm_m"],
        },
        "rectification": {
            "ratio": act_rr["ratio"],
            "log10_ratio": act_rr["log10_ratio"],
            "i_pos_a": act_rr["i_pos_a"],
            "i_neg_a": act_rr["i_neg_a"],
        },
        "didv": {
            "g_diff_s": act_d["g_diff_s"],
            "g_diff_mean_s": act_d["g_diff_mean_s"],
            "g_diff_max_s": act_d["g_diff_max_s"],
            "r_diff_median_ohm": act_d["r_diff_median_ohm"],
        },
        "hysteresis": {
            "area_w": act_h["area_histerese_w"],
            "area_signed_w": act_h["area_histerese_signed_w"],
            "max_opening_a": act_h["max_opening_a"],
            "area_w_cm2": act_h["area_histerese_w_cm2"],
            "norm_pct": act_h["normalized_hysteresis_pct"],
        },
        "linear_residuals_intercept": {
            "residuals_a": act_res_int["residuals_a"],
            "residuals_rel_pct": act_res_int["residuals_rel_pct"],
            "rmse_a": act_res_int["rmse_a"],
            "max_abs_residual_a": act_res_int["max_abs_residual_a"],
            "v_max_residual_v": act_res_int["v_max_residual_v"],
            "non_linearity_pct": act_res_int["non_linearity_pct"],
        },
        "linear_residuals_origin": {
            "residuals_a": act_res_0["residuals_a"],
            "residuals_rel_pct": act_res_0["residuals_rel_pct"],
            "rmse_a": act_res_0["rmse_a"],
            "max_abs_residual_a": act_res_0["max_abs_residual_a"],
            "v_max_residual_v": act_res_0["v_max_residual_v"],
            "non_linearity_pct": act_res_0["non_linearity_pct"],
            "slope": act_res_0["fit"]["slope_a_per_v"],
            "r2": act_res_0["fit"]["r2"],
        },
        "opv_single": {
            "j_sc": act_pv["metrics"]["j_sc_ma_cm2"],
            "v_oc": act_pv["metrics"]["v_oc_v"],
            "v_mp": act_pv["metrics"]["v_mp_v"],
            "j_mp": act_pv["metrics"]["j_mp_ma_cm2"],
            "p_max": act_pv["metrics"]["p_max_mw_cm2"],
            "ff_pct": act_pv["metrics"]["ff_pct"],
            "pce_pct": act_pv["metrics"]["pce_pct"],
            "r_s": act_pv["metrics"]["r_s_ohm_cm2"],
            "r_sh": act_pv["metrics"]["r_sh_ohm_cm2"],
        },
        "opv_cyclic": {
            "j_sc": act_cyc["metrics"]["j_sc_ma_cm2"],
            "v_oc": act_cyc["metrics"]["v_oc_v"],
            "p_max": act_cyc["metrics"]["p_max_mw_cm2"],
            "ff_pct": act_cyc["metrics"]["ff_pct"],
            "pce_pct": act_cyc["metrics"]["pce_pct"],
        },
    }
    expected_payload = {
        "ohmic": {
            "slope": exp_ohm["slope"],
            "intercept": exp_ohm["intercept"],
            "r_ohms": exp_ohm["r_ohms"],
            "r2": exp_ohm["r2"],
            "rmse_a": exp_ohm["rmse_a"],
            "sigma_sm": exp_ohm["sigma_sm"],
            "resistivity_ohm_m": exp_ohm["resistivity_ohm_m"],
        },
        "rectification": {
            "ratio": exp_rr["razao_retificacao"],
            "log10_ratio": exp_rr["log10_rr"],
            "i_pos_a": exp_rr["i_pos"],
            "i_neg_a": exp_rr["i_neg"],
        },
        "didv": {
            "g_diff_s": [float(x) for x in exp_d["g_diff_s"]],
            "g_diff_mean_s": exp_d["g_diff_media_s"],
            "g_diff_max_s": exp_d["g_diff_max_s"],
            "r_diff_median_ohm": exp_d["r_diff_mediana_ohm"],
        },
        "hysteresis": {
            "area_w": exp_h["area_histerese_w"],
            "area_signed_w": exp_h["area_histerese_signed_w"],
            "max_opening_a": exp_h["abertura_max_a"],
            "area_w_cm2": exp_h["area_histerese_w_cm2"],
            "norm_pct": exp_h["histerese_normalizada_pct"],
        },
        "linear_residuals_intercept": {
            "residuals_a": [float(x) for x in exp_res_int["residuo_a"]],
            "residuals_rel_pct": [float(x) for x in exp_res_int["residuo_rel_pct"]],
            "rmse_a": exp_res_int["rmse_a"],
            "max_abs_residual_a": exp_res_int["residuo_max_abs_a"],
            "v_max_residual_v": exp_res_int["v_residuo_max_v"],
            "non_linearity_pct": exp_res_int["nao_linearidade_pct"],
        },
        "linear_residuals_origin": {
            "residuals_a": [float(x) for x in exp_res_0["residuo_a"]],
            "residuals_rel_pct": [float(x) for x in exp_res_0["residuo_rel_pct"]],
            "rmse_a": exp_res_0["rmse_a"],
            "max_abs_residual_a": exp_res_0["residuo_max_abs_a"],
            "v_max_residual_v": exp_res_0["v_residuo_max_v"],
            "non_linearity_pct": exp_res_0["nao_linearidade_pct"],
            "slope": exp_res_0["fit"]["slope"],
            "r2": exp_res_0["fit"]["r2"],
        },
        "opv_single": {
            "j_sc": exp_pv["j_sc_ma_cm2"],
            "v_oc": exp_pv["v_oc_v"],
            "v_mp": exp_pv["v_max_v"],
            "j_mp": exp_pv["j_max_ma_cm2"],
            "p_max": exp_pv["p_max_mw_cm2"],
            "ff_pct": exp_pv["ff_pct"],
            "pce_pct": exp_pv["eta_pct"],
            "r_s": exp_pv["r_s_ohm_cm2"],
            "r_sh": exp_pv["r_sh_ohm_cm2"],
        },
        "opv_cyclic": {
            "j_sc": exp_cyc["j_sc_ma_cm2"],
            "v_oc": exp_cyc["v_oc_v"],
            "p_max": exp_cyc["p_max_mw_cm2"],
            "ff_pct": exp_cyc["ff_pct"],
            "pce_pct": exp_cyc["eta_pct"],
        },
    }

    diffs = compare_numeric_payloads(actual_payload, expected_payload, rtol=1e-9, atol=1e-12)
    assert diffs == [], "Oracle divergences found:\n" + "\n".join(diffs)

    actual_json = tmp_path / "actual.json"
    expected_json = tmp_path / "expected.json"
    actual_json.write_text(json.dumps(actual_payload, indent=2), encoding="utf-8")
    expected_json.write_text(json.dumps(expected_payload, indent=2), encoding="utf-8")

    proc = subprocess.run(
        [
            sys.executable,
            str(ORACLE_SCRIPT),
            str(actual_json),
            str(expected_json),
            "--rtol",
            "1e-9",
            "--atol",
            "1e-12",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "OK: payloads match within tolerance" in proc.stdout


def test_export_figures_valid_magic_bytes_and_no_figure_leak(tmp_path: Path) -> None:
    before_figs = set(plt.get_fignums())
    v = np.linspace(-0.2, 1.0, 61)
    i = (-14.0 + 1e-5 * (np.exp(14.0 * v) - 1.0)) * 1e-3 * 0.1
    series = [{"label": "OPV-01", "voltage": v.tolist(), "current": i.tolist(), "outlier_mask": [False] * len(v)}]

    # PNG written to disk at 300 DPI
    png_path = tmp_path / "iv_linear.png"
    res_png = render_iv_figure(series, mode="linear", fmt="PNG", dpi=300, output_path=png_path)
    assert png_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert res_png["plugin_id"] == "iv_dc"
    assert res_png["byte_size"] == png_path.stat().st_size
    assert res_png["dpi"] == 300

    # SVG returned as base64 (canonical + legacy keys)
    res_svg = render_iv_figure(series, mode="opv_combined", fmt="SVG", dpi=300, options={"area_cm2": 0.1})
    assert res_svg["plugin_id"] == "iv_dc"
    assert res_svg["output_path"] is None
    assert res_svg["byte_size"] > 0
    assert res_svg["image_base64"] == res_svg["base64"]
    svg_bytes = base64.b64decode(res_svg["image_base64"])
    assert b"<svg" in svg_bytes

    # PDF written at 600 DPI
    pdf_path = tmp_path / "iv_semilog.pdf"
    res_pdf = render_iv_figure(series, mode="semilog", fmt="PDF", dpi=600, output_path=pdf_path)
    assert pdf_path.read_bytes().startswith(b"%PDF-")
    assert res_pdf["dpi"] == 600

    after_figs = set(plt.get_fignums())
    assert after_figs == before_figs


def test_export_action_rejects_unsupported_dpi() -> None:
    from engine.plugins.iv_dc.plugin import handle_action
    from engine.protocol import ErrorCode, RpcError

    with pytest.raises(RpcError) as error:
        handle_action(
            "export_figure",
            {
                "series": [{"voltage": [0.0, 1.0], "current": [0.0, 1e-3]}],
                "dpi": 200,
            },
            lambda *_args: None,
            threading.Event(),
        )
    assert error.value.code == ErrorCode.INVALID_PARAMS


def test_export_action_preloads_rendering_modules_before_worker_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from engine.plugins.iv_dc import parser, plotting, plugin

    calls: list[str] = []
    monkeypatch.setattr(
        parser,
        "prepare_parse_dependencies",
        lambda: calls.append("parse"),
    )
    monkeypatch.setattr(
        plotting,
        "prepare_plotting_dependencies",
        lambda: calls.append("plot"),
    )
    imported: list[str] = []
    monkeypatch.setattr(
        plugin.importlib,
        "import_module",
        lambda name: imported.append(name),
    )

    plugin.prepare_action("export_figure")
    assert calls == ["plot"]

    calls.clear()
    plugin.prepare_action("analyze_linear")
    assert calls == ["parse"]
    assert "scipy.signal" in imported

    calls.clear()
    imported.clear()
    plugin.prepare_action("analyze_opv")
    assert calls == ["parse"]
    assert imported == []

    calls.clear()
    plugin.prepare_action("batch_process")
    assert calls == ["parse", "plot"]
    assert "scipy.signal" in imported


def test_export_figure_overwrite_atomic_and_batch_protection(tmp_path: Path) -> None:
    from engine.plugins.iv_dc.plugin import handle_action
    from engine.protocol import ErrorCode, RpcError

    target = tmp_path / "overwrite_me.png"
    target.write_bytes(b"old-content")

    # Direct render with overwrite=True replaces atomically without leaving .tmp files
    res = render_iv_figure(
        [{"voltage": [0.0, 1.0], "current": [0.0, 1e-3]}],
        mode="linear",
        fmt="PNG",
        dpi=150,
        output_path=target,
        overwrite=True,
    )
    assert res["output_path"] == str(target)
    assert target.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert list(tmp_path.glob("*.tmp")) == []

    # RPC export_figure defaults to overwrite=True (confirmed via native Save dialog)
    rpc_res = handle_action(
        "export_figure",
        {
            "series": [{"voltage": [0.0, 1.0], "current": [0.0, 2e-3]}],
            "mode": "linear",
            "format": "PNG",
            "dpi": 150,
            "output_path": str(target),
        },
        lambda *_args: None,
        threading.Event(),
    )
    assert rpc_res["output_path"] == str(target)
    assert target.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")

    # Explicit overwrite=False still refuses to clobber
    with pytest.raises(RpcError) as err:
        handle_action(
            "export_figure",
            {
                "series": [{"voltage": [0.0, 1.0], "current": [0.0, 2e-3]}],
                "mode": "linear",
                "format": "PNG",
                "dpi": 150,
                "output_path": str(target),
                "overwrite": False,
            },
            lambda *_args: None,
            threading.Event(),
        )
    assert err.value.code == ErrorCode.PLUGIN_ERROR


def test_batch_process_isolation_export_and_cancel_rpc(tmp_path: Path) -> None:
    from engine.plugins.iv_dc.plugin import handle_action

    export_dir = tmp_path / "batch_out"
    export_dir.mkdir()
    existing = export_dir / "existente.png"
    existing.write_bytes(b"preserve-me")

    events: list[float] = []
    valid_csv = "Voltage (V),Current (A)\n-1.0,-1e-3\n0.0,0.0\n1.0,1e-3\n"
    res = handle_action(
        "batch_process",
        {
            "mode": "linear",
            "export_dir": str(export_dir),
            "format": "PNG",
            "dpi": 150,
            "overwrite": False,
            "items": [
                {"name": "ok_curve.csv", "content_text": valid_csv},
                {"name": "broken.csv", "content_text": "not,numeric\nfoo,bar\n"},
                {"name": "existente.csv", "content_text": valid_csv},
            ],
        },
        lambda pct, _msg, _stg: events.append(pct),
        threading.Event(),
    )
    assert res["summary"]["total"] == 3
    assert res["summary"]["succeeded"] == 1
    assert res["summary"]["failed"] == 2
    assert (export_dir / "ok_curve.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert existing.read_bytes() == b"preserve-me"
    assert events[0] == 0.0 and events[-1] == 100.0
    _assert_no_non_finite(res)

    # End-to-end RPC cooperative cancellation of batch_process returns -32001
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen(
        [sys.executable, "-u", "-m", "engine.rpc_server", "--data-dir", str(tmp_path)],
        cwd=str(REPO_ROOT),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    frames: queue.Queue[str | None] = queue.Queue()

    def _reader() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            frames.put(line)
        frames.put(None)

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    try:
        assert proc.stdin is not None
        # Build many items so cancellation reliably hits mid-flight
        items = [
            {"name": f"c_{k}.csv", "content_text": valid_csv}
            for k in range(30)
        ]
        req = {
            "jsonrpc": "2.0",
            "id": "batch-cancel",
            "method": "plugin.iv_dc.batch_process",
            "params": {
                "mode": "both",
                "export_dir": str(export_dir),
                "format": "PNG",
                "dpi": 150,
                "overwrite": True,
                "items": items,
            },
        }
        proc.stdin.write(json.dumps(req, separators=(",", ":")) + "\n")
        proc.stdin.flush()

        # Wait for first progress frame confirming worker is running
        deadline = time.monotonic() + 18
        saw_progress = False
        while time.monotonic() < deadline:
            raw = frames.get(timeout=max(0.1, deadline - time.monotonic()))
            assert raw is not None
            frame = json.loads(raw)
            if frame.get("method") == "progress" and frame["params"]["request_id"] == "batch-cancel":
                saw_progress = True
                break
        assert saw_progress

        cancel_req = {
            "jsonrpc": "2.0",
            "id": "cancel-batch-cmd",
            "method": "system.cancel",
            "params": {"request_id": "batch-cancel"},
        }
        proc.stdin.write(json.dumps(cancel_req, separators=(",", ":")) + "\n")
        proc.stdin.flush()

        responses: dict[str, dict[str, Any]] = {}
        while time.monotonic() < deadline and (
            "cancel-batch-cmd" not in responses or "batch-cancel" not in responses
        ):
            raw = frames.get(timeout=max(0.1, deadline - time.monotonic()))
            assert raw is not None
            frame = json.loads(raw)
            if "id" in frame:
                responses[str(frame["id"])] = frame

        assert responses["cancel-batch-cmd"]["result"] == {
            "request_id": "batch-cancel",
            "cancelled": True,
        }
        assert responses["batch-cancel"]["error"]["code"] == -32001

        proc.stdin.close()
        assert proc.wait(timeout=5) == 0
    finally:
        if proc.stdin is not None and not proc.stdin.closed:
            proc.stdin.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        t.join(timeout=2)


def test_rpc_server_end_to_end_iv_dc_no_nan(tmp_path: Path) -> None:
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen(
        [sys.executable, "-u", "-m", "engine.rpc_server", "--data-dir", str(tmp_path)],
        cwd=str(REPO_ROOT),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    stdout_lines: list[str] = []
    stderr_chunks: list[str] = []
    frames: queue.Queue[str | None] = queue.Queue()

    def read_stdout() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            stdout_lines.append(line)
            frames.put(line)
        frames.put(None)

    def read_stderr() -> None:
        assert proc.stderr is not None
        stderr_chunks.append(proc.stderr.read())

    stdout_reader = threading.Thread(target=read_stdout, daemon=True)
    stderr_reader = threading.Thread(target=read_stderr, daemon=True)
    stdout_reader.start()
    stderr_reader.start()

    def send(obj: dict[str, Any]) -> None:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(obj, separators=(",", ":")) + "\n")
        proc.stdin.flush()

    def recv_result(req_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + 18
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(
                    f"Timed out waiting for {req_id}; returncode={proc.poll()}; "
                    f"stdout={''.join(stdout_lines)!r}; stderr={''.join(stderr_chunks)!r}"
                )
            try:
                raw = frames.get(timeout=remaining)
            except queue.Empty as exc:
                raise AssertionError(
                    f"Timed out waiting for {req_id}; returncode={proc.poll()}; "
                    f"stdout={''.join(stdout_lines)!r}; stderr={''.join(stderr_chunks)!r}"
                ) from exc
            if raw is None:
                raise AssertionError(
                    f"Unexpected EOF waiting for {req_id}; returncode={proc.poll()}; "
                    f"stdout={''.join(stdout_lines)!r}; stderr={''.join(stderr_chunks)!r}"
                )
            assert "NaN" not in raw and "Infinity" not in raw, f"Non-finite token in frame: {raw}"
            frame = json.loads(raw)
            RPC_VALIDATOR.validate(frame)
            if frame.get("id") == req_id:
                assert "result" in frame, f"RPC error for {req_id}: {frame}"
                return frame["result"]

    failure: Exception | None = None
    try:
        send({"jsonrpc": "2.0", "id": "list", "method": "system.list_plugins"})
        listed = recv_result("list")
        assert listed["plugin_errors"] == []
        ids = [p["id"] for p in listed["plugins"]]
        assert "iv_dc" in ids
        iv_manifest = next(p for p in listed["plugins"] if p["id"] == "iv_dc")
        assert iv_manifest["order"] == 10

        v_arr = np.linspace(-0.2, 1.0, 41)
        i_arr = (-15.0 + 1e-5 * (np.exp(18.0 * v_arr) - 1.0)) * 1e-3 * 0.1
        csv_text = "Voltage (V),Current (A)\n" + "\n".join(
            f"{v:.6f},{i:.8e}" for v, i in zip(v_arr, i_arr, strict=True)
        )
        send(
            {
                "jsonrpc": "2.0",
                "id": "parse",
                "method": "plugin.iv_dc.parse_files",
                "params": {"files": [{"name": "opv_demo.csv", "content_text": csv_text}]},
            }
        )
        parsed = recv_result("parse")
        assert len(parsed["datasets"]) == 1
        ds = parsed["datasets"][0]
        DATASET_VALIDATOR.validate(ds)
        s = _series_map(ds)

        send(
            {
                "jsonrpc": "2.0",
                "id": "lin",
                "method": "plugin.iv_dc.analyze_linear",
                "params": {
                    "voltage": s["voltage"].tolist(),
                    "current": s["current"].tolist(),
                    "sweep_sign": s["sweep_sign"].tolist(),
                    "outlier_mask": ds["outlier_mask"],
                },
            }
        )
        lin = recv_result("lin")
        assert lin["ohmic"]["n_points"] == len(v_arr)
        assert lin["linear_residuals"]["n_points"] == len(v_arr)
        _assert_no_non_finite(lin)

        send(
            {
                "jsonrpc": "2.0",
                "id": "opv",
                "method": "plugin.iv_dc.analyze_opv",
                "params": {
                    "voltage": s["voltage"].tolist(),
                    "current": s["current"].tolist(),
                    "outlier_mask": ds["outlier_mask"],
                    "area_cm2": 0.1,
                    "irradiance": 100.0,
                },
            }
        )
        opv = recv_result("opv")
        assert opv["valid_pv"] is True
        assert opv["metrics"]["pce_pct"] > 0.0
        _assert_no_non_finite(opv)

        out_png = tmp_path / "rpc_export.png"
        send(
            {
                "jsonrpc": "2.0",
                "id": "exp",
                "method": "plugin.iv_dc.export_figure",
                "params": {
                    "mode": "opv_jv",
                    "output_path": str(out_png),
                    "options": {"area_cm2": 0.1},
                    "plot_style": {
                        "preset": "presentation",
                        "palette": "paul_tol",
                        "dpi": 300,
                        "format": "PNG",
                        "grid": True,
                        "ticks_in": True,
                    },
                    "series": [
                        {
                            "label": "OPV Demo",
                            "voltage": s["voltage"].tolist(),
                            "current": s["current"].tolist(),
                            "outlier_mask": ds["outlier_mask"],
                        }
                    ],
                },
            }
        )
        exp = recv_result("exp")
        assert exp["output_path"] == str(out_png)
        assert exp["plot_style"]["palette"] == "paul_tol"
        assert exp["plot_style"]["preset"] == "presentation"
        assert out_png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")

        for fmt, suffix, signature in (
            ("SVG", "svg", b"<svg"),
            ("PDF", "pdf", b"%PDF-"),
        ):
            target = tmp_path / f"rpc_export.{suffix}"
            send(
                {
                    "jsonrpc": "2.0",
                    "id": f"exp-{fmt.lower()}",
                    "method": "plugin.iv_dc.export_figure",
                    "params": {
                        "mode": "linear",
                        "format": fmt,
                        "dpi": 150,
                        "output_path": str(target),
                        "options": {"show_fit": False},
                        "plot_style": {
                            "preset": "presentation",
                            "palette": "paul_tol",
                            "dpi": 150,
                            "format": fmt,
                            "grid": True,
                        },
                        "series": [
                            {
                                "label": "OPV Demo",
                                "voltage": s["voltage"].tolist(),
                                "current": s["current"].tolist(),
                                "outlier_mask": ds["outlier_mask"],
                            }
                        ],
                    },
                }
            )
            exported = recv_result(f"exp-{fmt.lower()}")
            assert exported["plot_style"]["palette"] == "paul_tol"
            content = target.read_bytes()
            if fmt == "SVG":
                assert signature in content
            else:
                assert content.startswith(signature)

        assert proc.stdin is not None
        proc.stdin.close()
        assert proc.wait(timeout=5) == 0
    except Exception as exc:
        failure = exc
    finally:
        if proc.stdin is not None and not proc.stdin.closed:
            try:
                proc.stdin.close()
            except OSError:
                pass
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        stdout_reader.join(timeout=2)
        stderr_reader.join(timeout=2)

    if failure is not None:
        raise AssertionError(
            f"{failure}\nRPC stdout: {''.join(stdout_lines)!r}\n"
            f"RPC stderr: {''.join(stderr_chunks)!r}"
        ) from failure


def test_parser_uses_core_tabular_and_handles_edge_dialects() -> None:
    assert iv_parser.decode_bytes_safe is core_tabular.decode_bytes_safe
    assert iv_parser.parse_float_token is core_tabular.parse_float_token
    assert iv_parser.detect_dialect_and_block is core_tabular.detect_dialect_and_block
    assert iv_parser.split_line is core_tabular.split_line
    assert iv_parser.dedupe_headers is core_tabular.dedupe_headers
    assert iv_parser.merge_header_unit_tokens is core_tabular.merge_header_unit_tokens
    assert iv_parser.is_overflow_token is core_tabular.is_overflow_token
    assert iv_parser.split_stem_and_ext is core_tabular.split_stem_and_ext

    # Pipe-delimited + Fortran D exponent + OFLO overflow marker
    pipe_bytes = (
        "Voltage (V)|Current (A)\n"
        "-1.0|-1.5D-3\n"
        "0.0|0.0D+0\n"
        "0.5|OFLO\n"
        "1.0|1.5D-3\n"
    ).encode("utf-8")
    ds_pipe = parse_iv_bytes(pipe_bytes, "pipe_fortran.dat")
    DATASET_VALIDATOR.validate(ds_pipe)
    s_pipe = _series_map(ds_pipe)
    assert ds_pipe["metadata"]["sep_used"] == "|"
    assert ds_pipe["metadata"]["n_overflow_discarded"] == 1
    assert np.allclose(s_pipe["voltage"], [-1.0, 0.0, 1.0])
    assert np.allclose(s_pipe["current"], [-1.5e-3, 0.0, 1.5e-3])

    # CP1252 encoded Portuguese header with decimal comma
    cp1252_bytes = (
        "Tensão (mV);Corrente (µA)\n"
        "-500;-5,0\n"
        "0;0,0\n"
        "500;5,0\n"
    ).encode("cp1252")
    ds_cp = parse_iv_bytes(cp1252_bytes, "amostra_cp1252.csv")
    DATASET_VALIDATOR.validate(ds_cp)
    assert ds_cp["metadata"]["encoding_used"] == "cp1252"
    assert np.allclose(_series_map(ds_cp)["voltage"], [-0.5, 0.0, 0.5])

    # UTF-16 LE with BOM
    utf16_bytes = (
        "Voltage (V)\tCurrent (mA)\n"
        "-1.0\t-2.0\n"
        "0.0\t0.0\n"
        "1.0\t2.0\n"
    ).encode("utf-16")
    ds_u16 = parse_iv_bytes(utf16_bytes, "amostra_utf16.tsv")
    DATASET_VALIDATOR.validate(ds_u16)
    assert ds_u16["metadata"]["encoding_used"] == "utf-16"
    assert np.allclose(_series_map(ds_u16)["current"], [-2e-3, 0.0, 2e-3])


def test_compute_linear_residuals_behavior_and_json_safety() -> None:
    v = np.linspace(-2.0, 2.0, 41)
    i_lin = 1e-3 * v + 2e-4
    res_exact = compute_linear_residuals(v, i_lin, include_intercept=True)
    assert res_exact["n_points"] == len(v)
    assert res_exact["rmse_a"] == pytest.approx(0.0, abs=1e-15)
    assert res_exact["non_linearity_pct"] == pytest.approx(0.0, abs=1e-12)
    assert res_exact["max_abs_residual_a"] == pytest.approx(0.0, abs=1e-15)
    assert res_exact["mean_residual_a"] == pytest.approx(0.0, abs=1e-15)
    assert res_exact["std_residual_a"] == pytest.approx(0.0, abs=1e-15)

    # Window + outlier mask excludes spike and nonlinear region
    i_nl = np.where(v >= 0.0, 1e-3 * v, 1e-4 * v)
    mask = [False] * len(v)
    i_nl[30] = 0.25
    mask[30] = True
    res_win = compute_linear_residuals(
        v, i_nl, outlier_mask=mask, v_min=0.0, v_max=2.0, include_intercept=False
    )
    assert res_win["n_masked_excluded"] == 1
    assert res_win["include_intercept"] is False
    assert res_win["fit"]["intercept_a"] == 0.0
    assert res_win["fit"]["r_ohms"] == pytest.approx(1000.0, rel=1e-9)
    assert res_win["rmse_a"] == pytest.approx(0.0, abs=1e-15)

    # Nonlinear curve with intercept yields positive residuals and valid JSON
    i_cubic = 1e-3 * v + 2e-4 * (v**3)
    res_nl = compute_linear_residuals(v, i_cubic, include_intercept=True)
    assert res_nl["rmse_a"] > 0.0
    assert res_nl["non_linearity_pct"] > 0.0
    assert len(res_nl["residuals_a"]) == len(v)
    assert len(res_nl["residuals_rel_pct"]) == len(v)
    _assert_no_non_finite(res_nl)
    json.dumps(res_nl, allow_nan=False)

    with pytest.raises(ValueError):
        compute_linear_residuals([1.0, 1.0], [2.0, 3.0])


def test_batch_process_opv_comparison_and_linear_residuals() -> None:
    from engine.plugins.iv_dc.plugin import handle_action

    v = np.linspace(-0.2, 1.0, 61)
    area_cm2 = 0.1
    i_cell_a = (-12.0 + 1e-5 * (np.exp(16.0 * v) - 1.0)) * 1e-3 * area_cm2
    i_cell_b = (-18.0 + 1e-5 * (np.exp(18.0 * v) - 1.0)) * 1e-3 * area_cm2
    i_dark = 1e-6 * (np.exp(10.0 * v) - 1.0)

    def _to_csv(currs: np.ndarray) -> str:
        return "Voltage (V),Current (A)\n" + "\n".join(
            f"{vx:.6f},{ix:.8e}" for vx, ix in zip(v, currs, strict=True)
        )

    res_both = handle_action(
        "batch_process",
        {
            "mode": "both",
            "analysis_options": {"area_cm2": area_cm2, "irradiance": 100.0},
            "items": [
                {"name": "cell_a.csv", "content_text": _to_csv(i_cell_a)},
                {"name": "cell_b.csv", "content_text": _to_csv(i_cell_b)},
                {"name": "dark.csv", "content_text": _to_csv(i_dark)},
                {"name": "broken.csv", "content_text": "foo,bar\nbaz,qux\n"},
            ],
        },
        lambda *_args: None,
        threading.Event(),
    )
    assert res_both["summary"]["total"] == 4
    assert res_both["summary"]["succeeded"] == 3
    assert res_both["summary"]["failed"] == 1
    assert "linear_residuals" in res_both["results"][0]["result"]["linear"]

    comp = res_both["opv_comparison"]
    assert comp["available"] is True
    assert comp["n_total"] == 4
    assert comp["n_valid_pv"] == 2
    assert comp["n_dark"] == 1
    assert comp["n_partial"] == 0
    assert comp["n_failed"] == 1
    assert comp["champion"]["name"] == "cell_b"
    assert [r["name"] for r in comp["ranking_by_pce"]] == ["cell_b", "cell_a"]
    assert comp["statistics"]["pce_pct"]["n"] == 2
    assert comp["statistics"]["pce_pct"]["max"] == pytest.approx(
        comp["champion"]["pce_pct"], rel=1e-12
    )
    assert comp["statistics"]["pce_pct"]["std"] > 0.0
    _assert_no_non_finite(res_both)
    json.dumps(res_both, allow_nan=False)

    # All-dark / all-failed edge case produces zero NaNs and champion=None
    empty_comp = summarize_opv_comparison(
        [
            {"index": 0, "name": "failed", "opv": None, "error": "bad file"},
            {
                "index": 1,
                "name": "dark",
                "opv": extract_opv_parameters(v, i_dark, area_cm2=area_cm2, irradiance=100.0),
            },
        ]
    )
    assert empty_comp["available"] is False
    assert empty_comp["champion"] is None
    assert empty_comp["ranking_by_pce"] == []
    assert empty_comp["n_dark"] == 1
    assert empty_comp["n_failed"] == 1
    assert empty_comp["statistics"]["pce_pct"]["n"] == 0
    assert empty_comp["statistics"]["pce_pct"]["mean"] is None
    _assert_no_non_finite(empty_comp)
    json.dumps(empty_comp, allow_nan=False)

    # Mode='opv' with per-item irradiance override works additively
    res_opv = handle_action(
        "batch_process",
        {
            "mode": "opv",
            "analysis_options": {"area_cm2": area_cm2, "irradiance": 100.0},
            "items": [
                {
                    "name": "half_sun",
                    "voltage": v.tolist(),
                    "current": i_cell_a.tolist(),
                    "irradiance": 50.0,
                }
            ],
        },
        lambda *_args: None,
        threading.Event(),
    )
    assert res_opv["opv_comparison"]["champion"]["irradiance_mw_cm2"] == pytest.approx(50.0)
    json.dumps(res_opv, allow_nan=False)

