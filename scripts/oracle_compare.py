"""Deterministic numerical oracle comparator for Kenthy plugins.

Compares JSON-like payloads recursively (dicts, lists, ints, floats, bools,
None, and strings) with explicit handling of ``bool`` vs ``int`` and ``NaN``.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

DEFAULT_RTOL = 1e-9
DEFAULT_ATOL = 1e-12


def _join_key(prefix: str, key: str) -> str:
    return f"{prefix}.{key}" if prefix else key


def _join_index(prefix: str, index: int) -> str:
    return f"{prefix}[{index}]"


def _format_loc(path: str) -> str:
    return path if path else "<root>"


def _compare_values(
    actual: Any,
    expected: Any,
    path: str,
    rtol: float,
    atol: float,
    diffs: list[str],
) -> None:
    loc = _format_loc(path)

    if actual is None or expected is None:
        if actual is not expected:
            diffs.append(f"{loc}: actual={actual!r} != expected={expected!r}")
        return

    # bool is a subclass of int in Python — check it explicitly first.
    if isinstance(actual, bool) or isinstance(expected, bool):
        if not (isinstance(actual, bool) and isinstance(expected, bool) and actual is expected):
            diffs.append(f"{loc}: actual={actual!r} != expected={expected!r}")
        return

    if isinstance(actual, (int, float)) or isinstance(expected, (int, float)):
        if not (isinstance(actual, (int, float)) and isinstance(expected, (int, float))):
            diffs.append(f"{loc}: actual={actual!r} != expected={expected!r}")
            return
        if math.isnan(actual) or math.isnan(expected):
            diffs.append(f"{loc}: actual={actual!r} != expected={expected!r} (NaN value)")
            return
        if not math.isclose(actual, expected, rel_tol=rtol, abs_tol=atol):
            diffs.append(
                f"{loc}: actual={actual!r} != expected={expected!r} (rtol={rtol}, atol={atol})"
            )
        return

    if isinstance(actual, dict) or isinstance(expected, dict):
        if not (isinstance(actual, dict) and isinstance(expected, dict)):
            diffs.append(f"{loc}: actual={actual!r} != expected={expected!r}")
            return
        expected_keys = set(expected.keys())
        actual_keys = set(actual.keys())
        for key in sorted(expected_keys - actual_keys, key=str):
            diffs.append(
                f"{_join_key(path, str(key))}: missing key in actual (expected={expected[key]!r})"
            )
        for key in sorted(actual_keys - expected_keys, key=str):
            diffs.append(
                f"{_join_key(path, str(key))}: extra key in actual (actual={actual[key]!r})"
            )
        for key in sorted(actual_keys & expected_keys, key=str):
            _compare_values(
                actual[key],
                expected[key],
                _join_key(path, str(key)),
                rtol,
                atol,
                diffs,
            )
        return

    if isinstance(actual, list) or isinstance(expected, list):
        if not (isinstance(actual, list) and isinstance(expected, list)):
            diffs.append(f"{loc}: actual={actual!r} != expected={expected!r}")
            return
        if len(actual) != len(expected):
            diffs.append(f"{loc}: length actual={len(actual)} != expected={len(expected)}")
        for idx in range(min(len(actual), len(expected))):
            _compare_values(
                actual[idx],
                expected[idx],
                _join_index(path, idx),
                rtol,
                atol,
                diffs,
            )
        return

    if type(actual) is not type(expected) or actual != expected:
        diffs.append(f"{loc}: actual={actual!r} != expected={expected!r}")


def compare_numeric_payloads(
    actual: Any,
    expected: Any,
    *,
    rtol: float = DEFAULT_RTOL,
    atol: float = DEFAULT_ATOL,
) -> list[str]:
    """Recursively compare two payloads and return human-readable divergences."""
    diffs: list[str] = []
    _compare_values(actual, expected, "", rtol, atol, diffs)
    return diffs


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compare an actual JSON payload against an expected numerical oracle JSON."
    )
    parser.add_argument("actual", type=Path, help="Path to actual output JSON file.")
    parser.add_argument("expected", type=Path, help="Path to expected oracle JSON file.")
    parser.add_argument(
        "--rtol",
        type=float,
        default=DEFAULT_RTOL,
        help=f"Relative tolerance for numeric comparison (default: {DEFAULT_RTOL}).",
    )
    parser.add_argument(
        "--atol",
        type=float,
        default=DEFAULT_ATOL,
        help=f"Absolute tolerance for numeric comparison (default: {DEFAULT_ATOL}).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        actual_data = _load_json(args.actual)
        expected_data = _load_json(args.expected)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Error loading JSON input: {exc}", file=sys.stderr)
        return 1

    diffs = compare_numeric_payloads(actual_data, expected_data, rtol=args.rtol, atol=args.atol)
    if not diffs:
        print(f"OK: payloads match within tolerance (rtol={args.rtol}, atol={args.atol})")
        return 0

    for diff in diffs:
        print(diff)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
