"""Isolated unit tests for scripts/oracle_compare.py."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from scripts.oracle_compare import compare_numeric_payloads

REPO_ROOT = Path(__file__).resolve().parent.parent
ORACLE_SCRIPT = REPO_ROOT / "scripts" / "oracle_compare.py"


def test_matching_payloads_within_tolerance() -> None:
    expected = {
        "metrics": {"voc": 0.62, "jsc": 24.5, "count": 3},
        "series": [{"values": [1.0, 2.0, 3.0], "unit": "nm"}],
        "flag": True,
        "note": None,
    }
    actual = {
        "metrics": {"voc": 0.62 + 1e-13, "jsc": 24.5 + 1e-11, "count": 3.0},
        "series": [{"values": [1.0, 2.0 + 1e-12, 3.0], "unit": "nm"}],
        "flag": True,
        "note": None,
    }
    assert compare_numeric_payloads(actual, expected, rtol=1e-9, atol=1e-12) == []


def test_numeric_divergence_reports_path() -> None:
    diffs = compare_numeric_payloads(
        {"metrics": {"voc": 0.61}},
        {"metrics": {"voc": 0.62}},
    )
    assert len(diffs) == 1
    assert "metrics.voc:" in diffs[0]
    assert "actual=0.61" in diffs[0]
    assert "expected=0.62" in diffs[0]


def test_missing_and_extra_keys() -> None:
    diffs = compare_numeric_payloads(
        {"keep": 1, "extra": 2},
        {"keep": 1, "missing": 3},
    )
    assert any("missing: missing key in actual" in d for d in diffs)
    assert any("extra: extra key in actual" in d for d in diffs)


def test_bool_vs_int_are_distinct() -> None:
    diffs = compare_numeric_payloads(
        {"flag": True, "zero": 0},
        {"flag": 1, "zero": False},
    )
    assert len(diffs) == 2
    assert any("flag: actual=True != expected=1" in d for d in diffs)
    assert any("zero: actual=0 != expected=False" in d for d in diffs)


def test_nan_handling_is_explicit() -> None:
    diffs_num = compare_numeric_payloads(
        {"x": float("nan")},
        {"x": 1.0},
    )
    assert len(diffs_num) == 1
    assert "NaN" in diffs_num[0]

    diffs_both_nan = compare_numeric_payloads(
        {"x": float("nan")},
        {"x": float("nan")},
    )
    assert len(diffs_both_nan) == 1
    assert "NaN" in diffs_both_nan[0]


def test_none_and_list_length_mismatch() -> None:
    diffs = compare_numeric_payloads(
        {"a": None, "arr": [1.0]},
        {"a": 0.0, "arr": [1.0, 2.0]},
    )
    assert any("a: actual=None != expected=0.0" in d for d in diffs)
    assert any("arr: length actual=1 != expected=2" in d for d in diffs)


def test_cli_execution_pass_and_fail(tmp_path: Path) -> None:
    actual_path = tmp_path / "actual.json"
    expected_path = tmp_path / "expected.json"

    expected_path.write_text(json.dumps({"metrics": {"voc": 0.62}}), encoding="utf-8")
    actual_path.write_text(json.dumps({"metrics": {"voc": 0.620000000001}}), encoding="utf-8")

    ok_proc = subprocess.run(
        [
            sys.executable,
            str(ORACLE_SCRIPT),
            str(actual_path),
            str(expected_path),
            "--rtol",
            "1e-9",
            "--atol",
            "1e-12",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok_proc.returncode == 0
    assert "OK:" in ok_proc.stdout

    actual_path.write_text(json.dumps({"metrics": {"voc": 0.61}}), encoding="utf-8")
    fail_proc = subprocess.run(
        [sys.executable, str(ORACLE_SCRIPT), str(actual_path), str(expected_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert fail_proc.returncode == 1
    assert "metrics.voc:" in fail_proc.stdout
