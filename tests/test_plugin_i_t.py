"""Focused tests for i(t) parsing, analysis, RPC behavior, laziness, and export."""

from __future__ import annotations

import json
import math
import subprocess
import sys
import threading
import types
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from jsonschema import Draft202012Validator

from engine.protocol import CancelledError, RpcError
from engine.plugins.i_t.analysis import (
    analyze_photoresponse,
    analyze_sensor_cycles,
    analyze_time_series,
)
from engine.plugins.i_t.parser import parse_time_current_bytes
from engine.plugins.i_t.plugin import handle_action

REPO_ROOT = Path(__file__).resolve().parent.parent
DATASET_SCHEMA = json.loads((REPO_ROOT / "schemas" / "dataset.schema.json").read_text(encoding="utf-8"))
PLUGIN_SCHEMA = json.loads((REPO_ROOT / "schemas" / "plugin.schema.json").read_text(encoding="utf-8"))


def _emit(_percent: float, _message: str, _stage: str | None = None) -> None:
    return None


def _decay_series() -> tuple[list[float], list[float]]:
    time_s = np.linspace(0, 10, 61)
    current_a = 2e-3 + 8e-3 * np.exp(-time_s / 2)
    return time_s.tolist(), current_a.tolist()


def test_parser_converts_time_and_current_units_and_matches_dataset_schema() -> None:
    raw = (
        "Instrument: potentiostat\n"
        "Time (ms);Current (µA)\n"
        "0,0;10,0\n"
        "100,0;6,0\n"
        "200,0;4,0\n"
        "300,0;3,0\n"
    ).encode("utf-8-sig")
    dataset = parse_time_current_bytes(raw, "sample.asc")
    Draft202012Validator(DATASET_SCHEMA).validate(dataset)
    series = {item["name"]: item for item in dataset["series"]}
    assert series["time"]["values"] == pytest.approx([0, 0.1, 0.2, 0.3])
    assert series["current"]["values"] == pytest.approx([10e-6, 6e-6, 4e-6, 3e-6])
    assert dataset["metadata"]["source_time_unit"] == "ms"
    assert dataset["metadata"]["source_current_unit"] == "µA"
    assert dataset["metadata"]["normalized_current_unit"] == "A"
    assert dataset["metadata"]["t0_bruto"] == pytest.approx(0.0)
    assert dataset["metadata"]["n_oflo_discarded"] == 0
    assert dataset["metadata"]["n_non_finite_discarded"] == 0


@pytest.mark.parametrize(
    ("header_unit", "expected_unit", "expected_factor"),
    [
        ("mA", "mA", 1e-3),
        ("µA", "µA", 1e-6),
        ("uA", "µA", 1e-6),
        ("nA", "nA", 1e-9),
        ("pA", "pA", 1e-12),
        ("A", "A", 1.0),
    ],
)
def test_parser_preserves_current_unit_capitalization(
    header_unit: str, expected_unit: str, expected_factor: float
) -> None:
    raw = (
        f"Time (s),Current ({header_unit})\n"
        "0.0,2.0\n"
        "1.0,4.0\n"
        "2.0,6.0\n"
    ).encode("utf-8")
    ds = parse_time_current_bytes(raw, f"unit_{expected_unit}.csv")
    Draft202012Validator(DATASET_SCHEMA).validate(ds)
    assert ds["metadata"]["source_current_unit"] == expected_unit
    current = next(s["values"] for s in ds["series"] if s["name"] == "current")
    assert current == pytest.approx([2.0 * expected_factor, 4.0 * expected_factor, 6.0 * expected_factor])


def test_parser_preserves_t0_bruto_and_counts_oflo_and_non_finite_without_shifting() -> None:
    raw = (
        "Time (s)\tCurrent (A)\n"
        "0.0\tOFLO\n"
        "0.5\tOVLD\n"
        "1.0\t1.0e-3\n"
        "1.5\tNaN\n"
        "2.0\t2.0e-3\n"
        "2.5\t3.0e-3\n"
    ).encode("utf-8")
    ds = parse_time_current_bytes(raw, "oflo.tsv")
    Draft202012Validator(DATASET_SCHEMA).validate(ds)
    series = {item["name"]: item["values"] for item in ds["series"]}
    assert series["time"] == pytest.approx([1.0, 2.0, 2.5])
    assert series["current"] == pytest.approx([1.0e-3, 2.0e-3, 3.0e-3])
    assert ds["metadata"]["t0_bruto"] == pytest.approx(0.0)
    assert ds["metadata"]["n_oflo_discarded"] == 2
    assert ds["metadata"]["n_non_finite_discarded"] == 1

    nonzero_start = (
        "Time (s);Current (mA)\n"
        "10,0;OFLO\n"
        "10,5;2,0\n"
        "11,0;2,1\n"
        "11,5;2,2\n"
    ).encode("utf-8")
    ds2 = parse_time_current_bytes(nonzero_start, "offset.csv")
    series2 = {item["name"]: item["values"] for item in ds2["series"]}
    assert series2["time"] == pytest.approx([10.5, 11.0, 11.5])
    assert ds2["metadata"]["t0_bruto"] == pytest.approx(10.0)
    assert ds2["metadata"]["n_oflo_discarded"] == 1
    assert ds2["metadata"]["n_non_finite_discarded"] == 0


def test_parser_tabular_dialects_encodings_fortran_and_voltage_column(tmp_path: Path) -> None:
    lab_txt = (
        "Instrument Log\n"
        "[Data]\n"
        "Time (s)\tVoltage (mV)\tCurrent (nA)\n"
        "0.0D+00\t500.0\t1.0D+01\n"
        "1.0D+00\t500.0\t2.0D+01\n"
        "2.0D+00\t500.0\t3.0D+01\n"
        "3.0D+00\t0.0\t0.1D+00\n"
        "[Summary]\n"
        "Status=OK\n"
    )
    p16 = tmp_path / "run_utf16.tsv"
    p16.write_bytes(lab_txt.encode("utf-16"))
    ds16 = parse_time_current_bytes(p16.read_bytes(), p16.name)
    Draft202012Validator(DATASET_SCHEMA).validate(ds16)
    assert ds16["metadata"]["encoding"] == "utf-16"
    assert ds16["metadata"]["source_voltage_unit"] == "mV"
    assert ds16["metadata"]["normalized_voltage_unit"] == "V"
    s16 = {item["name"]: item["values"] for item in ds16["series"]}
    assert s16["voltage"] == pytest.approx([0.5, 0.5, 0.5, 0.0])
    assert s16["current"] == pytest.approx([10e-9, 20e-9, 30e-9, 0.1e-9])

    cp_txt = "Tempo (s);Tensão (V);Corrente (µA)\n0,0;1,0;5,0\n1,0;1,0;4,5\n2,0;1,0;4,0\n"
    p_cp = tmp_path / "run_cp1252.csv"
    p_cp.write_bytes(cp_txt.encode("cp1252"))
    ds_cp = parse_time_current_bytes(p_cp.read_bytes(), p_cp.name)
    Draft202012Validator(DATASET_SCHEMA).validate(ds_cp)
    assert ds_cp["metadata"]["encoding"] == "cp1252"
    assert ds_cp["metadata"]["source_current_unit"] == "µA"
    s_cp = {item["name"]: item["values"] for item in ds_cp["series"]}
    assert s_cp["voltage"] == pytest.approx([1.0, 1.0, 1.0])


def test_parser_handles_text_xls_and_binary_xls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text_xls = tmp_path / "disguised.xls"
    text_xls.write_text(
        "Time (s)\tCurrent (mA)\n0\t1.0\n1\t0.8\n2\t0.6\n",
        encoding="utf-8",
    )
    parsed_text = handle_action(
        "parse_files",
        {"files": [{"name": text_xls.name, "path": str(text_xls)}]},
        _emit,
        threading.Event(),
    )
    assert parsed_text["datasets"][0]["source_file"] == "disguised.xls"

    class _FakeSheet:
        nrows = 5

        def row_values(self, row_idx: int) -> list[Any]:
            return [
                ["Time (s)", "Voltage (V)", "Current (uA)"],
                [0.0, 1.0, "OFLO"],
                [1.0, 1.0, 12.0],
                [2.0, 1.0, 10.0],
                [3.0, 0.0, 0.0],
            ][row_idx]

    class _FakeBook:
        def sheet_names(self) -> list[str]:
            return ["Settings", "Data"]

        def sheet_by_name(self, name: str) -> _FakeSheet:
            assert name == "Data"
            return _FakeSheet()

    fake_xlrd = types.SimpleNamespace(
        XLRDError=RuntimeError,
        open_workbook=lambda file_contents, logfile: _FakeBook(),
    )
    monkeypatch.setitem(sys.modules, "xlrd", fake_xlrd)
    ole_payload = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64
    ds_bin = parse_time_current_bytes(ole_payload, "keithley.xls")
    Draft202012Validator(DATASET_SCHEMA).validate(ds_bin)
    assert ds_bin["metadata"]["delimiter"] == "xls"
    assert ds_bin["metadata"]["source_current_unit"] == "µA"
    assert ds_bin["metadata"]["t0_bruto"] == pytest.approx(0.0)
    assert ds_bin["metadata"]["n_oflo_discarded"] == 1
    series = {item["name"]: item["values"] for item in ds_bin["series"]}
    assert series["time"] == pytest.approx([1.0, 2.0, 3.0])
    assert series["voltage"] == pytest.approx([1.0, 1.0, 0.0])


def test_analysis_detects_step_and_recovers_exponential_decay() -> None:
    before = np.full(10, 0.01)
    time_after = np.linspace(0.1, 5, 40)
    after = 0.002 + 0.008 * np.exp(-time_after / 1.2)
    current = np.concatenate([before, after]).tolist()
    time_s = np.concatenate([np.linspace(0, 0.09, 10), time_after + 0.1]).tolist()
    result = analyze_time_series(time_s, current)
    assert result["units"] == {"time": "s", "current": "A", "charge": "C"}
    assert result["steps"]
    assert result["metrics"]["step_count"] >= 1
    assert result["transients"]
    exponential = next(fit for fit in result["transients"][0]["fits"] if fit["model"] == "exponential")
    assert exponential["parameters"]["tau_s"] == pytest.approx(1.2, rel=0.08)
    assert result["metrics"]["charge_c"] > 0
    json.dumps(result, allow_nan=False)


def test_analysis_fits_cottrell_decay_when_present() -> None:
    time_s = np.linspace(0.01, 8, 80)
    current_a = 0.001 + 0.01 / np.sqrt(time_s + 0.05)
    result = analyze_time_series(time_s.tolist(), current_a.tolist())
    cottrell = [
        fit
        for transient in result["transients"]
        for fit in transient["fits"]
        if fit["model"] == "cottrell"
    ]
    assert cottrell
    assert max(fit["r_squared"] for fit in cottrell) > 0.99


def test_analysis_outlier_mask_plateau_protection_spike_stability_and_didt() -> None:
    # Linear drift oracle: I(t) = 1.0e-3 - 1.0e-6 * t (=> -6.0 %/min), plus switching spike and trailing 0 V point.
    t = np.linspace(0.0, 20.0, 21)
    v = np.full(21, 1.0)
    i = 1.0e-3 - 1.0e-6 * t
    i[0] = 5.0e-3  # initial switching spike
    i[1] = 3.0e-3  # second spike point
    v[-1] = 0.0
    i[-1] = 0.0

    result = analyze_time_series(t.tolist(), i.tolist(), voltage_v=v.tolist())
    assert result["active_plateau"]["detected"] is True
    assert result["active_plateau"]["method"] == "voltage"
    assert result["active_plateau"]["trailing_zero_v_protected"] is True
    assert result["active_plateau"]["end_index"] == 19
    assert result["initial_spike"]["detected"] is True
    assert result["initial_spike"]["indices"] == [0, 1]
    assert result["initial_spike"]["excluded_from_stability"] is True

    stab = result["stability"]
    assert stab["start_index"] == 2
    assert stab["end_index"] == 19
    assert stab["drift_a_per_s"] == pytest.approx(-1.0e-6, rel=1e-6)
    expected_i0 = 1.0e-3 - 2.0e-6
    expected_drift_pct_min = (-1.0e-6 * 60.0 / expected_i0) * 100.0
    assert stab["drift_pct_per_min"] == pytest.approx(expected_drift_pct_min, rel=1e-6)
    assert stab["final_i_over_i0"] == pytest.approx((1.0e-3 - 19.0e-6) / expected_i0, rel=1e-6)
    assert stab["cumulative_variation_a"] == pytest.approx(-17.0e-6, rel=1e-6)
    # Interior dI/dt on linear ramp equals exact slope.
    assert result["di_dt_a_per_s"][10] == pytest.approx(-1.0e-6, rel=1e-6)
    json.dumps(result, allow_nan=False)

    # Genuine all-0 V measurement must NOT be trimmed.
    zero_v = np.zeros(10)
    t_zero = np.linspace(0.0, 9.0, 10)
    i_zero = np.full(10, 5.0e-6)
    res_zero = analyze_time_series(t_zero.tolist(), i_zero.tolist(), voltage_v=zero_v.tolist())
    assert res_zero["active_plateau"]["detected"] is False
    assert res_zero["active_plateau"]["method"] == "full_series"
    assert res_zero["active_plateau"]["point_count"] == 10
    assert res_zero["initial_spike"]["detected"] is False

    # outlier_mask excludes masked points and rejects < 4 active points.
    mask = [False] * 10
    mask[3] = True
    masked_res = analyze_time_series(t_zero.tolist(), i_zero.tolist(), outlier_mask=mask)
    assert masked_res["metrics"]["point_count"] == 9
    assert masked_res["metrics"]["n_masked_excluded"] == 1
    assert len(masked_res["outlier_mask"]) == 9
    with pytest.raises(ValueError, match="outlier_mask"):
        analyze_time_series(t_zero[:5].tolist(), i_zero[:5].tolist(), outlier_mask=[True, True, False, False, False])


def test_analyze_photoresponse_metrics_edge_cases_and_rpc() -> None:
    tau = 0.5
    t = np.linspace(0.0, 12.0, 1201)
    i_dark = 1.0e-6
    delta = 9.0e-6
    i = np.full_like(t, i_dark)
    rise = (t >= 3.0) & (t < 8.0)
    fall = t >= 8.0
    i[rise] = i_dark + delta * (1.0 - np.exp(-(t[rise] - 3.0) / tau))
    i[fall] = i_dark + delta * np.exp(-(t[fall] - 8.0) / tau)

    direct = analyze_photoresponse(
        t.tolist(),
        i.tolist(),
        dark_window_s=[0.0, 2.5],
        light_window_s=[6.5, 7.8],
        irradiance_w_cm2=1.0e-3,
        active_area_cm2=0.1,
        wavelength_nm=500.0,
    )
    assert direct["i_dark_a"] == pytest.approx(i_dark, rel=1e-4)
    assert direct["photocurrent_a"] == pytest.approx(delta, rel=1e-2)
    assert direct["on_off_ratio"] == pytest.approx(10.0, rel=1e-2)
    expected_edge = tau * math.log(9.0)
    assert direct["rise_time_s"] == pytest.approx(expected_edge, rel=0.05)
    assert direct["fall_time_s"] == pytest.approx(expected_edge, rel=0.05)
    assert direct["effective_optical_power_w"] == pytest.approx(1.0e-4, rel=1e-9)
    assert direct["responsivity_a_per_w"] == pytest.approx(delta / 1.0e-4, rel=1e-2)
    assert direct["eqe_pct"] is not None and direct["eqe_pct"] > 0.0
    assert direct["specific_detectivity_jones"] is not None and direct["specific_detectivity_jones"] > 0.0
    json.dumps(direct, allow_nan=False)

    # Zero dark current yields None instead of inf/NaN.
    i_zero_dark = i - i_dark
    zero_res = handle_action(
        "analyze_photoresponse",
        {"time_s": t.tolist(), "current_a": i_zero_dark.tolist(), "dark_window_s": [0.0, 2.5], "light_window_s": [6.5, 7.8]},
        _emit,
        threading.Event(),
    )
    assert zero_res["on_off_ratio"] is None
    assert zero_res["photosensitivity_pct"] is None
    assert zero_res["specific_detectivity_jones"] is None
    json.dumps(zero_res, allow_nan=False)


def test_analyze_sensor_cycles_repeatability_and_cancel() -> None:
    t = np.linspace(0.0, 60.0, 601)
    i = np.full_like(t, 1.0e-5)
    tau = 0.4
    on_windows = [(5.0, 13.0), (25.0, 33.0), (45.0, 53.0)]
    for t_on, t_off in on_windows:
        rising = (t >= t_on) & (t < t_off)
        falling = t >= t_off
        i[rising] = 1.0e-5 + 4.0e-5 * (1.0 - np.exp(-(t[rising] - t_on) / tau))
        if np.any(falling):
            end_mask = falling & (t < t_off + 10.0)
            i[end_mask] = 1.0e-5 + 4.0e-5 * np.exp(-(t[end_mask] - t_off) / tau)

    res = analyze_sensor_cycles(t.tolist(), i.tolist())
    assert res["summary"]["cycle_count"] == 3
    assert res["summary"]["polarity"] == "positive"
    assert res["summary"]["mean_delta_current_a"] == pytest.approx(4.0e-5, rel=0.05)
    assert res["summary"]["mean_response_time_s"] == pytest.approx(tau * math.log(9.0), rel=0.1)
    assert res["summary"]["mean_recovery_time_s"] == pytest.approx(tau * math.log(9.0), rel=0.1)
    assert res["summary"]["mean_recovery_pct"] == pytest.approx(100.0, abs=1.0)
    json.dumps(res, allow_nan=False)

    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(CancelledError) as exc:
        handle_action(
            "analyze_sensor_cycles",
            {"time_s": t.tolist(), "current_a": i.tolist()},
            _emit,
            cancelled,
        )
    assert exc.value.code == -32001

    with pytest.raises(RpcError):
        handle_action(
            "analyze_photoresponse",
            {"time_s": t.tolist(), "current_a": i.tolist(), "optical_power_w": -1.0},
            _emit,
            threading.Event(),
        )


def test_manifest_matches_schema() -> None:
    manifest = json.loads((REPO_ROOT / "engine" / "plugins" / "i_t" / "manifest.json").read_text(encoding="utf-8"))
    Draft202012Validator(PLUGIN_SCHEMA).validate(manifest)
    assert ".tsv" in manifest["extensions"]
    assert ".xls" in manifest["extensions"]
    action_names = {item["name"] for item in manifest["actions"]}
    assert {"analyze_photoresponse", "analyze_sensor_cycles"}.issubset(action_names)


def test_batch_progress_and_cancel_code_32001() -> None:
    time_s, current_a = _decay_series()
    params = {"items": [{"name": "one", "time_s": time_s, "current_a": current_a}]}
    progress: list[float] = []
    result = handle_action("batch_process", params, lambda pct, *_: progress.append(pct), threading.Event())
    assert result["summary"]["succeeded"] == 1
    assert progress[0] == 0
    assert progress[-1] == 100
    json.dumps(result, allow_nan=False)

    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(CancelledError) as exc:
        handle_action("batch_process", params, _emit, cancelled)
    assert exc.value.code == -32001


def test_plugin_imports_stay_lazy_and_prepare_action_is_thread_safe() -> None:
    lazy_code = (
        "import sys; "
        "import engine.plugins.i_t.plugin; "
        "import engine.plugins.i_t.parser; "
        "import engine.plugins.i_t.analysis; "
        "import engine.plugins.i_t.plotting; "
        "blocked=('matplotlib','numpy','scipy','pandas','xlrd'); "
        "assert not [name for name in blocked if name in sys.modules]"
    )
    lazy = subprocess.run([sys.executable, "-c", lazy_code], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    assert lazy.returncode == 0, lazy.stdout + lazy.stderr

    prepare_code = (
        "from concurrent.futures import ThreadPoolExecutor; "
        "from engine.plugins.i_t.plugin import prepare_action; "
        "actions=['parse_files','analyze_time_series','analyze_photoresponse','analyze_sensor_cycles','export_figure','batch_process']*3; "
        "pool=ThreadPoolExecutor(max_workers=8); "
        "list(pool.map(prepare_action, actions)); pool.shutdown();"
    )
    prepared = subprocess.run([sys.executable, "-c", prepare_code], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    assert prepared.returncode == 0, prepared.stdout + prepared.stderr


def test_unit_export_overwrites_atomically_and_cleans_temporary_file(tmp_path: Path) -> None:
    time_s, current_a = _decay_series()
    target = tmp_path / "it.png"
    target.write_bytes(b"old")
    result: dict[str, Any] = handle_action(
        "export_figure",
        {
            "output_path": str(target),
            "series": [{"label": "sample", "time_s": time_s, "current_a": current_a}],
        },
        _emit,
        threading.Event(),
    )
    assert result["plugin_id"] == "i_t"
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
    assert not list(tmp_path.glob(".*.tmp"))

    mem_res = handle_action(
        "export_figure",
        {
            "series": [{"label": "sample", "time_s": time_s, "current_a": current_a}],
            "plot_style": {"preset": "acs_single", "palette": "grayscale_pub", "legend_loc": "hidden"},
        },
        _emit,
        threading.Event(),
    )
    assert mem_res["plugin_id"] == "i_t"
    assert mem_res["output_path"] is None
    assert mem_res["format"] == "SVG"
    assert mem_res["dpi"] == 600
    assert mem_res["image_base64"] == mem_res["base64"]
    assert mem_res["byte_size"] > 0
