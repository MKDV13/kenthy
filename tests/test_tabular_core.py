"""Isolated unit tests for the pure Layer-1 tabular core (engine.core.tabular)."""

from __future__ import annotations

import math
import subprocess
import sys
from pathlib import Path

import pytest

from engine.core import (
    decode_bytes_safe,
    dedupe_headers,
    detect_dialect_and_block,
    is_binary_bytes,
    is_ole2_bytes,
    is_overflow_token,
    merge_header_unit_tokens,
    parse_float_token,
    split_line,
    split_stem_and_ext,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_import_tabular_module_does_not_load_heavy_libraries() -> None:
    code = (
        "import sys; "
        "import engine.core; "
        "import engine.core.tabular; "
        "forbidden = ('numpy', 'pandas', 'scipy', 'matplotlib', 'matplotlib.pyplot', 'xlrd'); "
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


def test_decode_bytes_safe_encodings_and_newline_normalization(tmp_path: Path) -> None:
    assert decode_bytes_safe(b"") == ("", "utf-8")

    sample = "Tensão (V);Corrente (µA)\r\n0,0;1,5\r1,0;3,0\n"
    expected = "Tensão (V);Corrente (µA)\n0,0;1,5\n1,0;3,0\n"

    cases = [
        ("utf8.csv", sample.encode("utf-8"), "utf-8"),
        ("utf8_bom.csv", sample.encode("utf-8-sig"), "utf-8-sig"),
        ("utf16_le_bom.txt", sample.encode("utf-16"), "utf-16"),
        ("utf16_be_bom.txt", b"\xfe\xff" + sample.encode("utf-16-be"), "utf-16"),
        ("utf16_le_nobom.txt", sample.encode("utf-16-le"), "utf-16-le"),
        ("utf16_be_nobom.txt", sample.encode("utf-16-be"), "utf-16-be"),
    ]
    for filename, payload, expected_enc in cases:
        path = tmp_path / filename
        path.write_bytes(payload)
        decoded, enc = decode_bytes_safe(path.read_bytes())
        assert enc == expected_enc, filename
        assert decoded == expected, filename

    cp1252_sample = "Amostra: célula € — µA;Tensão (V)\r\n0,0;1,2\n"
    cp1252_path = tmp_path / "cp1252.csv"
    cp1252_path.write_bytes(cp1252_sample.encode("cp1252"))
    decoded_cp, enc_cp = decode_bytes_safe(cp1252_path.read_bytes())
    assert enc_cp == "cp1252"
    assert decoded_cp == "Amostra: célula € — µA;Tensão (V)\n0,0;1,2\n"

    # Invalid UTF-8 and undefined CP1252 byte (0x81) falls back to latin-1.
    latin1_path = tmp_path / "latin1.csv"
    latin1_path.write_bytes(b"hdr\x81col\n1,2\n")
    decoded_l1, enc_l1 = decode_bytes_safe(latin1_path.read_bytes())
    assert enc_l1 == "latin-1"
    assert decoded_l1 == "hdr\x81col\n1,2\n"

    # Forced encoding overrides auto-detection and validates lookup errors.
    forced_text, forced_enc = decode_bytes_safe(cp1252_sample.encode("cp1252"), "cp1252")
    assert forced_enc == "cp1252"
    assert "célula €" in forced_text

    with pytest.raises(ValueError, match="Codificação"):
        decode_bytes_safe(b"abc", forced_encoding="not-a-real-encoding")


@pytest.mark.parametrize(
    ("name", "magic"),
    [
        ("image.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"),
        ("report.pdf", b"%PDF-1.7\n"),
        ("archive.zip", b"PK\x03\x04\x14\x00\x00\x00"),
        ("legacy.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"),
    ],
)
def test_decode_bytes_safe_rejects_binary_magic(tmp_path: Path, name: str, magic: bytes) -> None:
    path = tmp_path / name
    path.write_bytes(magic)
    data = path.read_bytes()
    assert is_binary_bytes(data) is True
    assert is_ole2_bytes(data) is name.endswith(".xls")
    with pytest.raises(ValueError, match="Arquivo binário"):
        decode_bytes_safe(data)


@pytest.mark.parametrize(
    ("raw", "decimal", "expected"),
    [
        ("1.234,56", ",", 1234.56),
        ("1.234.567,89", ",", 1234567.89),
        ("1.234.567", ",", 1234567.0),
        ("1.234.567", "auto", 1234567.0),
        ("1.234,56", "auto", 1234.56),
        ("1,234.56", ".", 1234.56),
        ("1,234,567.89", ".", 1234567.89),
        ("1,234,567", ".", 1234567.0),
        ("1,234,567", "auto", 1234567.0),
        ("1,234.56", "auto", 1234.56),
        ("1,000", ".", 1000.0),
        ("-12,500", ".", -12500.0),
        ("1.000", ",", 1000.0),
        ("-12.500", ",", -12500.0),
        ("0,500", ".", 0.5),
        ("0.500", ",", 0.5),
        ("1.000", "auto", 1.0),
        ("1,000", "auto", 1.0),
        ("1.25D-03", ".", 1.25e-3),
        ("1.25d+04", "auto", 1.25e4),
        ("2,5D-06", ",", 2.5e-6),
        ("2,5d+02", "auto", 2.5e2),
        ("1.0D02", ".", 100.0),
        ("\u22123,75", ",", -3.75),
        (' "42.5" ', ".", 42.5),
        ("1,5", ".", 1.5),
        ("1.5", ",", 1.5),
        (7, "auto", 7.0),
        (-3.25, ".", -3.25),
    ],
)
def test_parse_float_token_valid_cases(raw: object, decimal: str, expected: float) -> None:
    assert parse_float_token(raw, decimal) == pytest.approx(expected, rel=1e-12)


@pytest.mark.parametrize(
    "raw",
    [
        None,
        True,
        False,
        "",
        "   ",
        "---",
        "N/A",
        "OFLO",
        "+OFLO",
        "-OFLO",
        "OVLD",
        "overload",
        "overflow",
        "NaN",
        "inf",
        "-Infinity",
        float("nan"),
        float("inf"),
        "abc",
        "1.2.3.4",
    ],
)
def test_parse_float_token_returns_nan_for_invalid_or_overflow(raw: object) -> None:
    assert math.isnan(parse_float_token(raw, "auto"))


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("OFLO", True),
        ("oflo", True),
        ("+OFLO", True),
        ("-OFLO", True),
        ("\u2212oflo", True),
        ("OVLD", True),
        ("+ovld", True),
        ("-OVLD", True),
        (' "OVERLOAD" ', True),
        ("overflow", True),
        ("NaN", False),
        ("inf", False),
        ("1.23e-4", False),
        ("", False),
        (None, False),
        (True, False),
    ],
)
def test_is_overflow_token(token: object, expected: bool) -> None:
    assert is_overflow_token(token) is expected


def test_detect_dialect_and_block_variants(tmp_path: Path) -> None:
    # 1) US comma/dot
    us_lines = [
        "Voltage (V),Current (A)",
        "0.0,1.0e-6",
        "0.5,2.0e-6",
        "1.0,3.0e-6",
    ]
    assert detect_dialect_and_block(us_lines) == (",", ".", 0, True, None)

    # 2) BR semicolon/comma
    br_lines = [
        "Tensão (V);Corrente (µA)",
        "0,0;1,5",
        "0,5;2,5",
        "1,0;3,5",
    ]
    assert detect_dialect_and_block(br_lines) == (";", ",", 0, True, None)

    # 3) TSV BR with thousands separator
    tsv_br = [
        "Freq (Hz)\tZ' (Ohm)\tZ'' (Ohm)",
        "1,0\t1.000,5\t-250,25",
        "10,0\t500,5\t-100,0",
        "100,0\t200,0\t-25,5",
    ]
    assert detect_dialect_and_block(tsv_br) == ("\t", ",", 0, True, None)

    # 4) Whitespace with Fortran D/d exponents
    ws_fortran = [
        "Time (s)  Current (A)",
        "0.0D+00  1.5d-06",
        "1.0D+00  2.5d-06",
        "2.0D+00  3.5d-06",
    ]
    assert detect_dialect_and_block(ws_fortran) == (r"\s+", ".", 0, True, None)

    # 5) Pipe-delimited table
    pipe_lines = [
        "x|y",
        "1.0|2.5",
        "2.0|5.0",
        "3.0|7.5",
    ]
    assert detect_dialect_and_block(pipe_lines) == ("|", ".", 0, True, None)

    # 6) Rows containing OFLO / OVLD
    oflo_lines = [
        "Voltage (V),Current (A)",
        "0.0,OFLO",
        "0.5,1.2e-5",
        "1.0,OVLD",
        "1.5,3.4e-5",
    ]
    assert detect_dialect_and_block(oflo_lines) == (",", ".", 0, True, None)

    # 7) Partially empty first data rows (trailing blanks and leading blank)
    partial_trailing_br = [
        "Tempo (s);Tensão (V);Corrente (A)",
        "0,0;;",
        "1,0;0,5;1,0e-5",
        "2,0;1,0;2,0e-5",
        "3,0;1,5;3,0e-5",
    ]
    assert detect_dialect_and_block(partial_trailing_br) == (";", ",", 0, True, None)

    partial_trailing_us = [
        "Voltage (V),Current (A)",
        "0.0,",
        "0.5,1.0e-5",
        "1.0,2.0e-5",
        "1.5,3.0e-5",
    ]
    assert detect_dialect_and_block(partial_trailing_us) == (",", ".", 0, True, None)

    partial_leading_us = [
        "Voltage (V),Current (A)",
        ",1.0e-5",
        "0.5,2.0e-5",
        "1.0,3.0e-5",
        "1.5,4.0e-5",
    ]
    assert detect_dialect_and_block(partial_leading_us) == (",", ".", 0, True, None)

    # 8) Headerless block
    headerless = [
        "0.0,1.0",
        "1.0,2.0",
        "2.0,3.0",
    ]
    assert detect_dialect_and_block(headerless) == (",", ".", 0, False, None)

    # 9) [Data] preamble + trailing [Summary] footer read from tmp_path
    lab_file = tmp_path / "run.txt"
    lab_file.write_text(
        "Instrument Log\n"
        "[Data]\n"
        "Voltage (V);Current (A)\n"
        "0,0;1,0e-6\n"
        "0,5;2,0e-6\n"
        "1,0;3,0e-6\n"
        "[Summary]\n"
        "Status=OK\n",
        encoding="utf-8",
    )
    decoded, _ = decode_bytes_safe(lab_file.read_bytes())
    assert detect_dialect_and_block(decoded.splitlines()) == (";", ",", 2, True, 6)

    # 10) Explicit overrides & empty input
    assert detect_dialect_and_block(br_lines, sep_override=";", dec_override=",") == (
        ";",
        ",",
        0,
        True,
        None,
    )
    assert detect_dialect_and_block([]) == (",", ".", 0, False, None)


def test_split_line_merge_units_dedupe_and_stem_ext() -> None:
    assert split_line('a, "b, c", d', ",") == ["a", "b, c", "d"]
    assert split_line("1; 2; 3", ";") == ["1", "2", "3"]
    assert split_line("1\t2\t3", "\t") == ["1", "2", "3"]
    assert split_line("1 | 2 | 3", "|") == ["1", "2", "3"]
    assert split_line("  a   b\tc  ", r"\s+") == ["a", "b", "c"]
    assert split_line("  a   b\tc  ", None) == ["a", "b", "c"]
    assert split_line("Z real (Ohm)   Z imag (Ohm)", r"\s{2,}") == ["Z real (Ohm)", "Z imag (Ohm)"]

    assert merge_header_unit_tokens(["Voltage", "(V)", "Current", "[mA]"], 2) == [
        "Voltage (V)",
        "Current [mA]",
    ]
    assert merge_header_unit_tokens(["Voltage", "(V)", "Current"], 2) == [
        "Voltage (V)",
        "Current",
    ]
    assert merge_header_unit_tokens(["A", "B"], 2) is None
    assert merge_header_unit_tokens(["A", "B", "C"], 0) is None
    assert merge_header_unit_tokens(["Freq", "/Hz", "", "Z'", "(Ω)", "Phase", "[deg]"]) == [
        "Freq /Hz",
        "Z' (Ω)",
        "Phase [deg]",
    ]

    assert dedupe_headers(["V", "V", "V_2", "", "Unnamed: 4", '"I"']) == [
        "V",
        "V_2",
        "V_2_2",
        "Col_4",
        "Col_5",
        "I",
    ]

    assert split_stem_and_ext("data.CSV") == ("data", "csv")
    assert split_stem_and_ext(r"C:\lab\runs\curve.txt") == ("curve", "txt")
    assert split_stem_and_ext("/home/user/spectrum.dat") == ("spectrum", "dat")
    assert split_stem_and_ext("sample_0.25") == ("sample_0.25", "")
    assert split_stem_and_ext(".hidden") == (".hidden", "")
    assert split_stem_and_ext("") == ("Amostra", "")
