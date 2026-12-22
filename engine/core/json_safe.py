"""Pure Layer-1 JSON sanitization helpers with zero heavy scientific imports.

Converts NumPy scalars and arrays (via ``.tolist()`` without importing ``numpy``),
tuples, sequences, mappings, and non-finite floats (``NaN``, ``Infinity``,
``-Infinity`` -> ``None``) into strictly JSON-safe Python values.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

__all__ = ["sanitize_json_value"]


def _is_numpy_object(value: Any) -> bool:
    module = type(value).__module__
    return module == "numpy" or module.startswith("numpy.")


def sanitize_json_value(value: Any, *, fallback_to_str: bool = False) -> Any:
    """Recursively normalize ``value`` into strictly finite JSON-safe Python types."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return 0.0 if value == 0.0 else float(value)

    if _is_numpy_object(value):
        tolist = getattr(value, "tolist", None)
        if callable(tolist):
            converted = tolist()
            if converted is not value:
                return sanitize_json_value(converted, fallback_to_str=fallback_to_str)

    if isinstance(value, Mapping):
        return {
            str(key): sanitize_json_value(item, fallback_to_str=fallback_to_str)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)) or (
        isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray, memoryview))
    ):
        return [sanitize_json_value(item, fallback_to_str=fallback_to_str) for item in value]

    return str(value) if fallback_to_str else value
