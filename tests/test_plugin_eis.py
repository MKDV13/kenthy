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
