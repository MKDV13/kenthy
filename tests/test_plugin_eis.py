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
    assert result["plugin_id"] == "eis"
    assert result["format"] == "PNG"
    assert result["dpi"] == 300
    assert result["mime_type"] == "image/png"
    assert result["byte_size"] == output.stat().st_size
    assert result["output_path"] == str(output)
    assert isinstance(result["plot_style"], dict)
    assert "image_base64" not in result
    assert "base64" not in result
    assert output.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert set(tmp_path.iterdir()) == {source, output}

    mem_res = handle_action(
        "export_figure",
        {
            "series": [_spectrum()],
            "plot_style": {
                "preset": "abnt_thesis",
                "palette": "grayscale_pub",
                "legend_loc": "outside_bottom",
                "decimal_comma": True,
            },
        },
        _emit,
        threading.Event(),
    )
    assert mem_res["plugin_id"] == "eis"
    assert mem_res["output_path"] is None
    assert mem_res["image_base64"] == mem_res["base64"]
    assert mem_res["byte_size"] > 0
    assert mem_res["plot_style"]["decimal_comma"] is True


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


def test_parser_handles_long_preamble_and_whitespace_headers(tmp_path: Path) -> None:
    preamble = "".join(f"# meta_{i}: sample, note, calibration\n" for i in range(180))
    assert len(preamble) > 5000
    body = (
        "Freq (Hz)   Z' (Ohm)   \u2212Z'' (Ohm)\n"
        "1.0   12.0   3.0\n"
        "10.0   7.0   2.0\n"
        "100.0   4.0   1.0\n"
    )
    path = tmp_path / "long_header.asc"
    path.write_text(preamble + body, encoding="utf-8")
    parsed = handle_action(
        "parse_files",
        {"files": [{"name": path.name, "path": str(path)}]},
        _emit,
        threading.Event(),
    )
    series = {item["name"]: item["values"] for item in parsed["datasets"][0]["series"]}
    assert series["frequency"] == pytest.approx([1.0, 10.0, 100.0])
    assert series["z_real"] == pytest.approx([12.0, 7.0, 4.0])
    assert series["z_imag"] == pytest.approx([-3.0, -2.0, -1.0])


def test_parser_handles_ch_instruments_and_two_row_gamry_headers() -> None:
    chi = (
        'Freq/Hz, Z\'/ohm, Z"/ohm, Z/ohm, Phase/deg\n'
        "1.0, 12.0, -3.0, 12.369, -14.036\n"
        "10.0, 7.0, -2.0, 7.280, -15.945\n"
        "100.0, 4.0, -1.0, 4.123, -14.036\n"
    ).encode("utf-8")
    ds_chi = parse_eis_bytes(chi, "chi.txt")
    chi_series = {item["name"]: item["values"] for item in ds_chi["series"]}
    assert chi_series["z_imag"] == pytest.approx([-3.0, -2.0, -1.0])

    gamry = (
        "# Z_re\t-Im(Z)\tFreq\tPhase\n"
        "kOhm\tkOhm\tkHz\tdeg\n"
        "1,0\t0,5\t0,1\t-26,565\n"
        "0,8\t0,2\t1,0\t-14,036\n"
        "0,5\t0,1\t10,0\t-11,310\n"
    ).encode("utf-8")
    ds_gamry = parse_eis_bytes(gamry, "gamry.dat")
    gamry_series = {item["name"]: item["values"] for item in ds_gamry["series"]}
    assert gamry_series["frequency"] == pytest.approx([100.0, 1000.0, 10000.0])
    assert gamry_series["z_real"] == pytest.approx([1000.0, 800.0, 500.0])
    assert gamry_series["z_imag"] == pytest.approx([-500.0, -200.0, -100.0])


def test_parser_handles_tab_br_decimals_semicolon_dot_and_fortran_exp() -> None:
    tab_br = (
        "Freq (Hz)\tZ' (Ohm)\tZ'' (Ohm)\n"
        "1,0\t1.000,5\t-250,25\n"
        "10,0\t500,5\t-100,0\n"
        "100,0\t200,0\t-25,5\n"
    ).encode("utf-8")
    ds_tab = parse_eis_bytes(tab_br, "br.tsv")
    tab_series = {item["name"]: item["values"] for item in ds_tab["series"]}
    assert tab_series["z_real"] == pytest.approx([1000.5, 500.5, 200.0])

    semi_dot = (
        "Frequency (Hz);Z_real (Ohm);Z_imag (Ohm)\n"
        "1.0D+00;12.0;-3.0\n"
        "1.0D+01;7.0;-2.0\n"
        "1.0D+02;4.0;-1.0\n"
    ).encode("utf-8")
    ds_semi = parse_eis_bytes(semi_dot, "fortran.csv")
    semi_series = {item["name"]: item["values"] for item in ds_semi["series"]}
    assert semi_series["frequency"] == pytest.approx([1.0, 10.0, 100.0])


def test_parser_handles_utf16_cp1252_polar_and_missing_phase() -> None:
    text = (
        "Frequency (Hz)\tZ' (Ω)\tZ'' (Ω)\tPhase (°)\n"
        "1.0\t12.0\t-3.0\t---\n"
        "10.0\t7.0\t-2.0\t-15.945\n"
        "100.0\t4.0\t-1.0\t\n"
    )
    for payload in (
        text.encode("utf-16"),
        text.encode("utf-16-le"),
        text.replace("Ω", "Ohm").encode("cp1252"),
    ):
        ds = parse_eis_bytes(payload, "encoded.txt")
        series = {item["name"]: item["values"] for item in ds["series"]}
        assert len(series["frequency"]) == 3
        assert series["z_real"] == pytest.approx([12.0, 7.0, 4.0])

    polar = (
        "Frequency (Hz),|Z| (Ohm),Phase (deg)\n"
        "1.0,10.0,-30.0\n"
        "10.0,5.0,-45.0\n"
        "100.0,2.0,-60.0\n"
    ).encode("utf-8")
    ds_polar = parse_eis_bytes(polar, "polar.csv")
    polar_series = {item["name"]: item["values"] for item in ds_polar["series"]}
    assert polar_series["z_real"][0] == pytest.approx(10.0 * 0.8660254037844386)
    assert polar_series["z_imag"][0] == pytest.approx(-5.0)
    assert ds_polar["metadata"]["mode"] == "polar"


def test_parser_handles_text_xls_and_binary_xls_and_surfaces_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text_xls = tmp_path / "disguised.xls"
    text_xls.write_text(
        "Frequency (Hz)\tZ' (Ohm)\tZ'' (Ohm)\n1\t10\t-2\n10\t6\t-1\n100\t3\t-0.5\n",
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
        nrows = 4

        def row_values(self, row_idx: int) -> list[Any]:
            return [
                ["Frequency (Hz)", "Z' (Ohm)", "Z'' (Ohm)"],
                [1.0, 12.0, -3.0],
                [10.0, 7.0, -2.0],
                [100.0, 4.0, -1.0],
            ][row_idx]

    class _FakeBook:
        def sheet_names(self) -> list[str]:
            return ["Data"]

        def sheet_by_name(self, _name: str) -> _FakeSheet:
            return _FakeSheet()

    import types

    fake_xlrd = types.SimpleNamespace(
        XLRDError=RuntimeError,
        open_workbook=lambda file_contents, logfile: _FakeBook(),
    )
    monkeypatch.setitem(sys.modules, "xlrd", fake_xlrd)
    ole_payload = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64
    ds_bin = parse_eis_bytes(ole_payload, "keithley.xls")
    assert ds_bin["metadata"]["delimiter"] == "xls"
    assert len(ds_bin["series"][0]["values"]) == 3

    from engine.protocol import RpcError

    with pytest.raises(RpcError) as exc:
        handle_action(
            "parse_files",
            {"files": [{"name": "broken.csv", "content_text": "colA,colB\n1,2\n"}]},
            _emit,
            threading.Event(),
        )
    assert exc.value.code == -32000
    assert "Nenhum espectro EIS pôde ser lido." in exc.value.message
    assert "broken.csv" in exc.value.message


def test_eis_manifest_schema_and_capabilities() -> None:
    plugin_schema = json.loads(
        (REPO_ROOT / "schemas" / "plugin.schema.json").read_text(encoding="utf-8")
    )
    manifest = json.loads(
        (REPO_ROOT / "engine" / "plugins" / "eis" / "manifest.json").read_text(encoding="utf-8")
    )
    Draft202012Validator(plugin_schema).validate(manifest)
    assert manifest["capabilities"]["fit"] is True
    assert ".z" in manifest["extensions"]
    action_names = {action["name"] for action in manifest["actions"]}
    assert {"validate_kk", "fit_eec"}.issubset(action_names)


def test_parser_teraohm_scale_and_zplot_files() -> None:
    tera_csv = (
        "Freq (Hz),Z' (TΩ),Z'' (TOhm)\n"
        "0.1,2.0,-0.5\n"
        "1.0,1.0,-0.25\n"
        "10.0,0.5,-0.1\n"
    ).encode("utf-8")
    ds_tera = parse_eis_bytes(tera_csv, "insulator.csv")
    s_tera = {item["name"]: item["values"] for item in ds_tera["series"]}
    assert s_tera["z_real"] == pytest.approx([2.0e12, 1.0e12, 0.5e12])
    assert s_tera["z_imag"] == pytest.approx([-0.5e12, -0.25e12, -0.1e12])
    assert ds_tera["metadata"]["source_z_real_unit"] == "TΩ"
    assert ds_tera["metadata"]["source_z_imag_unit"] == "TΩ"

    zplot_with_header = (
        '"ZPLOT2 ASCII"\n'
        '"Comment: cell"\n'
        '"End Comments"\n'
        "Freq(Hz), Ampl, Bias, Time(Sec), Z'(a), Z''(b), GD, Err, Range\n"
        "1000, 0.01, 0, 1.0, 10.0, -2.0, 0, 0, 1\n"
        "100, 0.01, 0, 2.0, 15.0, -5.0, 0, 0, 1\n"
        "10, 0.01, 0, 3.0, 30.0, -8.0, 0, 0, 1\n"
    ).encode("utf-8")
    ds_z_hdr = parse_eis_bytes(zplot_with_header, "cell.z")
    s_z_hdr = {item["name"]: item["values"] for item in ds_z_hdr["series"]}
    assert s_z_hdr["frequency"] == pytest.approx([10.0, 100.0, 1000.0])
    assert s_z_hdr["z_real"] == pytest.approx([30.0, 15.0, 10.0])
    assert s_z_hdr["z_imag"] == pytest.approx([-8.0, -5.0, -2.0])
    assert ds_z_hdr["metadata"]["column_detection"] == "header"

    zplot_no_header = (
        '"ZPLOT2 ASCII"\n'
        '"End Comments"\n'
        "1000, 0.01, 0, 1.0, 10.0, -2.0\n"
        "100, 0.01, 0, 2.0, 15.0, -5.0\n"
        "10, 0.01, 0, 3.0, 30.0, -8.0\n"
    ).encode("utf-8")
    ds_z_pos = parse_eis_bytes(zplot_no_header, "raw_zplot.z")
    s_z_pos = {item["name"]: item["values"] for item in ds_z_pos["series"]}
    assert s_z_pos["frequency"] == pytest.approx([10.0, 100.0, 1000.0])
    assert s_z_pos["z_real"] == pytest.approx([30.0, 15.0, 10.0])
    assert s_z_pos["z_imag"] == pytest.approx([-8.0, -5.0, -2.0])
    assert ds_z_pos["metadata"]["column_detection"] == "zplot_positional"
    assert ds_z_pos["metadata"]["warnings"]


def test_parser_capacitive_sign_heuristic_and_inductive_guard() -> None:
    import numpy as np

    freqs = np.geomspace(1.0, 1e4, 15)
    omega = 2.0 * np.pi * freqs
    z_cap = 10.0 + 100.0 / (1.0 + 1j * omega * 100.0 * 1e-4)
    cap_lines = ["Freq (Hz),Z' (Ohm),Z'' (Ohm)"]
    for f_v, z_v in zip(freqs, z_cap, strict=True):
        # Stored as -Z'' > 0 without minus sign in header
        cap_lines.append(f"{f_v:.6g},{z_v.real:.6g},{-z_v.imag:.6g}")
    cap_bytes = ("\n".join(cap_lines) + "\n").encode("utf-8")

    ds_inv = parse_eis_bytes(cap_bytes, "cap_pos.csv", auto_invert_capacitive_imag=True)
    s_inv = {item["name"]: item["values"] for item in ds_inv["series"]}
    assert all(v < 0.0 for v in s_inv["z_imag"])
    assert ds_inv["metadata"]["imag_sign_inverted"] is True
    assert ds_inv["metadata"]["imag_sign_inversion_source"] == "capacitive_heuristic"
    assert ds_inv["metadata"]["warnings"]

    ds_no_inv = parse_eis_bytes(cap_bytes, "cap_pos.csv", auto_invert_capacitive_imag=False)
    s_no_inv = {item["name"]: item["values"] for item in ds_no_inv["series"]}
    assert all(v > 0.0 for v in s_no_inv["z_imag"])
    assert ds_no_inv["metadata"]["imag_sign_inverted"] is False
    assert ds_no_inv["metadata"]["imag_sign_inversion_source"] == "none"

    # Truly inductive spectrum R + j*omega*L must NOT be inverted
    z_ind = 10.0 + 1j * omega * 1e-2
    ind_lines = ["Freq (Hz),Z' (Ohm),Z'' (Ohm)"]
    for f_v, z_v in zip(freqs, z_ind, strict=True):
        ind_lines.append(f"{f_v:.6g},{z_v.real:.6g},{z_v.imag:.6g}")
    ds_ind = parse_eis_bytes(("\n".join(ind_lines) + "\n").encode("utf-8"), "inductive.csv")
    s_ind = {item["name"]: item["values"] for item in ds_ind["series"]}
    assert all(v > 0.0 for v in s_ind["z_imag"])
    assert ds_ind["metadata"]["imag_sign_inverted"] is False


def test_parser_deduplication_partial_first_row_and_positional_fallback() -> None:
    dup_csv = (
        "Freq (Hz),Z' (Ohm),Z'' (Ohm)\n"
        "1.0,10.0,-2.0\n"
        "1.0,12.0,-4.0\n"
        "10.0,7.0,-2.0\n"
        "100.0,4.0,-1.0\n"
    ).encode("utf-8")
    with pytest.raises(ValueError, match="únicas"):
        parse_eis_bytes(dup_csv, "dup.csv", deduplicate_frequencies=False)

    ds_dedup = parse_eis_bytes(dup_csv, "dup.csv", deduplicate_frequencies=True)
    s_dedup = {item["name"]: item["values"] for item in ds_dedup["series"]}
    assert s_dedup["frequency"] == pytest.approx([1.0, 10.0, 100.0])
    assert s_dedup["z_real"][0] == pytest.approx(11.0)
    assert s_dedup["z_imag"][0] == pytest.approx(-3.0)
    assert ds_dedup["metadata"]["duplicate_frequencies_merged"] == 1
    assert any("duplicadas" in msg for msg in ds_dedup["metadata"]["warnings"])

    partial_first = (
        "Freq (Hz),Z' (Ohm),Z'' (Ohm),Phase (deg)\n"
        "1.0,12.0,,-14.0\n"
        "10.0,7.0,-2.0,\n"
        "100.0,4.0,-1.0,-14.036\n"
        "1000.0,2.0,-0.5,-14.036\n"
    ).encode("utf-8")
    ds_part = parse_eis_bytes(partial_first, "partial.csv")
    s_part = {item["name"]: item["values"] for item in ds_part["series"]}
    assert s_part["frequency"] == pytest.approx([10.0, 100.0, 1000.0])
    assert ds_part["metadata"]["n_non_finite_discarded"] == 1

    headerless = (
        "1000, 10.0, -2.0\n"
        "100, 15.0, -5.0\n"
        "10, 30.0, -8.0\n"
        "1, 60.0, -10.0\n"
    ).encode("utf-8")
    ds_pos = parse_eis_bytes(headerless, "no_header.txt")
    s_pos = {item["name"]: item["values"] for item in ds_pos["series"]}
    assert s_pos["frequency"] == pytest.approx([1.0, 10.0, 100.0, 1000.0])
    assert ds_pos["metadata"]["column_detection"] == "positional_monotonic"
    assert ds_pos["metadata"]["warnings"]


def test_analysis_outlier_mask_derived_quantities_and_phase_wrap_protection() -> None:
    import math

    # Exact parallel R || C spectrum
    r_val = 100.0
    c_val = 1e-6
    freqs = [10.0, 100.0, 1000.0, 10000.0]
    re_vals: list[float] = []
    im_vals: list[float] = []
    for f_v in freqs:
        omega = 2.0 * math.pi * f_v
        y = (1.0 / r_val) + 1j * omega * c_val
        z = 1.0 / y
        re_vals.append(z.real)
        im_vals.append(z.imag)

    # Inject one outlier point and mask it out
    res = analyze_spectrum(
        [*freqs, 500.0],
        [*re_vals, 1e6],
        [*im_vals, 0.0],
        outlier_mask=[False, False, False, False, True],
    )
    assert res["outlier_mask_applied"] is True
    assert res["n_masked_excluded"] == 1
    assert res["metrics"]["point_count"] == 4
    assert res["units"] == {"frequency": "Hz", "impedance": "Ω", "phase": "°"}
    assert res["derived"]["y_real_s"] == pytest.approx([1.0 / r_val] * 4)
    assert res["derived"]["c_real_f"] == pytest.approx([c_val] * 4)
    assert res["derived"]["tan_delta"][0] == pytest.approx(
        1.0 / (2.0 * math.pi * freqs[0] * r_val * c_val)
    )
    json.dumps(res, allow_nan=False)

    # Z'' == 0 -> tan_delta is None (never NaN/inf)
    res_zero_im = analyze_spectrum([1.0, 10.0, 100.0], [10.0, 10.0, 10.0], [0.0, -1.0, 0.0])
    assert res_zero_im["derived"]["tan_delta"][0] is None
    assert res_zero_im["derived"]["tan_delta"][2] is None
    json.dumps(res_zero_im, allow_nan=False)

    # Smooth crossing across ±180° wrap-around must NOT report phase jump discontinuities
    res_wrap = analyze_spectrum(
        [1.0, 10.0, 100.0, 1000.0],
        [-10.0, -10.0, -10.0, -10.0],
        [-0.87, 0.87, 2.68, 4.66],
        phase_deg=[-175.0, 175.0, 165.0, 155.0],
    )
    assert res_wrap["quality"]["phase_wrap_detected"] is True
    assert res_wrap["quality"]["max_phase_step_deg"] == pytest.approx(10.0)
    assert res_wrap["quality"]["phase_jump_count"] == 0


def test_validate_kk_valid_corrupted_outlier_mask_and_cancel() -> None:
    import numpy as np
    from engine.plugins.eis.plugin import prepare_action

    prepare_action("validate_kk")
    freqs = np.geomspace(1e-2, 1e5, 45)
    omega = 2.0 * np.pi * freqs
    z = 12.0 + 150.0 / (1.0 + 150.0 * 2e-5 * np.power(1j * omega, 0.86))

    progress: list[float] = []
    kk_ok = handle_action(
        "validate_kk",
        {
            "frequency_hz": freqs.tolist(),
            "z_real_ohm": z.real.tolist(),
            "z_imag_ohm": z.imag.tolist(),
        },
        lambda pct, _msg, _stage=None: progress.append(pct),
        threading.Event(),
    )
    assert kk_ok["is_valid"] is True
    assert kk_ok["residual_rms_pct"] < 0.2
    assert kk_ok["status"] == "valid"
    assert progress[0] > 0.0
    assert progress[-1] == 100.0
    json.dumps(kk_ok, allow_nan=False)

    # Corrupted non-KK drift fails validation
    z_bad = z.copy()
    z_bad = z_bad + 80.0 * np.linspace(0.0, 1.0, freqs.size) * (1.0 - 0.5j)
    kk_bad = handle_action(
        "validate_kk",
        {
            "frequency_hz": freqs.tolist(),
            "z_real_ohm": z_bad.real.tolist(),
            "z_imag_ohm": z_bad.imag.tolist(),
        },
        _emit,
        threading.Event(),
    )
    assert kk_bad["is_valid"] is False
    assert kk_bad["residual_rms_pct"] > 1.0

    # Single spike masked by outlier_mask recovers valid spectrum
    z_spike = z.copy()
    z_spike[20] += 500.0 - 500.0j
    mask = [i == 20 for i in range(freqs.size)]
    kk_masked = handle_action(
        "validate_kk",
        {
            "frequency_hz": freqs.tolist(),
            "z_real_ohm": z_spike.real.tolist(),
            "z_imag_ohm": z_spike.imag.tolist(),
            "outlier_mask": mask,
        },
        _emit,
        threading.Event(),
    )
    assert kk_masked["is_valid"] is True
    assert kk_masked["n_masked_excluded"] == 1

    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(CancelledError) as exc:
        handle_action(
            "validate_kk",
            {
                "frequency_hz": freqs.tolist(),
                "z_real_ohm": z.real.tolist(),
                "z_imag_ohm": z.imag.tolist(),
            },
            _emit,
            cancelled,
        )
    assert exc.value.code == -32001


def test_fit_eec_models_derived_params_svd_errors_and_cancel() -> None:
    import numpy as np
    from engine.plugins.eis.plugin import prepare_action

    prepare_action("fit_eec")
    freqs = np.geomspace(1e-2, 1e5, 50)
    omega = 2.0 * np.pi * freqs

    # 1. randles_c
    z_rc = 15.0 + 120.0 / (1.0 + 1j * omega * 120.0 * 3e-5)
    fit_rc = handle_action(
        "fit_eec",
        {
            "model": "randles_c",
            "frequency_hz": freqs.tolist(),
            "z_real_ohm": z_rc.real.tolist(),
            "z_imag_ohm": z_rc.imag.tolist(),
        },
        _emit,
        threading.Event(),
    )
    assert fit_rc["metrics"]["converged"] is True
    assert fit_rc["parameters"]["R_s"] == pytest.approx(15.0, rel=1e-3)
    assert fit_rc["parameters"]["R_ct"] == pytest.approx(120.0, rel=1e-3)
    assert fit_rc["parameters"]["C_dl"] == pytest.approx(3e-5, rel=1e-3)
    assert fit_rc["derived"]["c_eff_hsu_mansfeld_f"] == pytest.approx(3e-5, rel=1e-3)
    assert fit_rc["derived"]["c_eff_brug_f"] == pytest.approx(3e-5, rel=1e-3)
    json.dumps(fit_rc, allow_nan=False)

    # 2. randles_cpe + Hsu-Mansfeld / Brug C_eff + f_c + SVD errors + outlier_mask
    r_s, r_ct, q_val, n_exp = 10.0, 200.0, 5e-5, 0.85
    z_cpe = r_s + r_ct / (1.0 + r_ct * q_val * np.power(1j * omega, n_exp))
    z_cpe_noisy = z_cpe.copy()
    z_cpe_noisy[10] += 800.0
    mask = [i == 10 for i in range(freqs.size)]
    progress: list[float] = []
    fit_cpe = handle_action(
        "fit_eec",
        {
            "model": "randles_cpe",
            "frequency_hz": freqs.tolist(),
            "z_real_ohm": z_cpe_noisy.real.tolist(),
            "z_imag_ohm": z_cpe_noisy.imag.tolist(),
            "outlier_mask": mask,
        },
        lambda pct, _msg, _stage=None: progress.append(pct),
        threading.Event(),
    )
    assert fit_cpe["metrics"]["converged"] is True
    assert fit_cpe["n_masked_excluded"] == 1
    assert fit_cpe["parameters"]["R_s"] == pytest.approx(r_s, rel=1e-2)
    assert fit_cpe["parameters"]["R_ct"] == pytest.approx(r_ct, rel=1e-2)
    assert fit_cpe["parameters"]["Q"] == pytest.approx(q_val, rel=1e-2)
    assert fit_cpe["parameters"]["n"] == pytest.approx(n_exp, rel=1e-2)
    expected_hm = (q_val ** (1.0 / n_exp)) * (r_ct ** ((1.0 - n_exp) / n_exp))
    expected_brug = (q_val ** (1.0 / n_exp)) * (((r_s * r_ct) / (r_s + r_ct)) ** ((1.0 - n_exp) / n_exp))
    expected_fc = 1.0 / (2.0 * np.pi * (r_ct * q_val) ** (1.0 / n_exp))
    assert fit_cpe["derived"]["c_eff_hsu_mansfeld_f"] == pytest.approx(expected_hm, rel=1e-2)
    assert fit_cpe["derived"]["c_eff_brug_f"] == pytest.approx(expected_brug, rel=1e-2)
    assert fit_cpe["derived"]["f_c_hz"] == pytest.approx(expected_fc, rel=1e-2)
    assert fit_cpe["jacobian"]["rank"] == 4
    assert all(val is not None for val in fit_cpe["parameter_errors"].values())
    assert progress[0] > 0.0
    assert progress[-1] == 100.0
    json.dumps(fit_cpe, allow_nan=False)

    # 3. two_arcs_cpe (high-freq arc 1, low-freq arc 2)
    z_2arc = (
        8.0
        + 50.0 / (1.0 + 50.0 * 1e-6 * np.power(1j * omega, 0.92))
        + 250.0 / (1.0 + 250.0 * 2e-4 * np.power(1j * omega, 0.85))
    )
    fit_2arc = handle_action(
        "fit_eec",
        {
            "model": "two_arcs_cpe",
            "frequency_hz": freqs.tolist(),
            "z_real_ohm": z_2arc.real.tolist(),
            "z_imag_ohm": z_2arc.imag.tolist(),
        },
        _emit,
        threading.Event(),
    )
    assert fit_2arc["metrics"]["converged"] is True
    assert fit_2arc["metrics"]["residual_rms_pct"] < 0.5
    assert fit_2arc["parameters"]["R_s"] == pytest.approx(8.0, rel=5e-2)
    assert fit_2arc["parameters"]["R_1"] == pytest.approx(50.0, rel=5e-2)
    assert fit_2arc["parameters"]["R_2"] == pytest.approx(250.0, rel=5e-2)
    assert fit_2arc["derived"]["f_c_1_hz"] > fit_2arc["derived"]["f_c_2_hz"]
    assert len(fit_2arc["arcs"]) == 2
    json.dumps(fit_2arc, allow_nan=False)

    # Cancellation
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(CancelledError) as exc:
        handle_action(
            "fit_eec",
            {
                "model": "randles_cpe",
                "frequency_hz": freqs.tolist(),
                "z_real_ohm": z_cpe.real.tolist(),
                "z_imag_ohm": z_cpe.imag.tolist(),
            },
            _emit,
            cancelled,
        )
    assert exc.value.code == -32001
