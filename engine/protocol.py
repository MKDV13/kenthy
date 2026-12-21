"""Strict NDJSON (JSON-RPC 2.0) protocol framing for Kenthy."""

from __future__ import annotations

import json
import math
import threading
from enum import IntEnum
from typing import Any, TextIO

RequestId = str | int


class ErrorCode(IntEnum):
    """Standard JSON-RPC 2.0 error codes plus Kenthy extensions."""

    PARSE_ERROR = -32700
    INVALID_REQUEST = -32600
    METHOD_NOT_FOUND = -32601
    INVALID_PARAMS = -32602
    INTERNAL_ERROR = -32603
    PLUGIN_ERROR = -32000
    REQUEST_CANCELLED = -32001
    REQUEST_TIMEOUT = -32002
    PLUGIN_NOT_FOUND = -32003
    SERIALIZATION_ERROR = -32004


class RpcError(Exception):
    """Structured JSON-RPC error carrying code, message, and optional data."""

    def __init__(
        self,
        code: ErrorCode | int,
        message: str,
        data: Any = None,
        request_id: RequestId | None = None,
    ) -> None:
        super().__init__(message)
        self.code = int(code)
        self.message = message
        self.data = data
        self.request_id = request_id


class CancelledError(RpcError):
    """Raised when an in-flight request is cooperatively cancelled."""

    def __init__(self, message: str = "Request cancelled by client") -> None:
        super().__init__(ErrorCode.REQUEST_CANCELLED, message)


def _reject_non_finite(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant is not allowed: {token}")


def _is_valid_request_id(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, str) and len(value) > 0:
        return True
    return False


def parse_request_line(line: str) -> dict[str, Any]:
    """Parse and validate a single JSON-RPC 2.0 request line.

    Rejects ``NaN``, ``Infinity``, and ``-Infinity`` on input as parse errors.
    """
    try:
        raw = json.loads(line, parse_constant=_reject_non_finite)
    except (json.JSONDecodeError, ValueError) as exc:
        raise RpcError(ErrorCode.PARSE_ERROR, f"Invalid JSON: {exc}") from exc

    if not isinstance(raw, dict):
        raise RpcError(ErrorCode.INVALID_REQUEST, "JSON-RPC request must be an object")

    raw_id = raw.get("id")
    extracted_id: RequestId | None = raw_id if _is_valid_request_id(raw_id) else None

    if raw.get("jsonrpc") != "2.0":
        raise RpcError(
            ErrorCode.INVALID_REQUEST,
            "Field 'jsonrpc' must equal '2.0'",
            request_id=extracted_id,
        )

    if extracted_id is None:
        raise RpcError(
            ErrorCode.INVALID_REQUEST,
            "Field 'id' must be a non-empty string or integer",
        )

    method = raw.get("method")
    if not isinstance(method, str) or not method:
        raise RpcError(
            ErrorCode.INVALID_REQUEST,
            "Field 'method' must be a non-empty string",
            request_id=extracted_id,
        )

    params = raw.get("params", {})
    if not isinstance(params, dict):
        raise RpcError(
            ErrorCode.INVALID_PARAMS,
            "Field 'params' must be an object",
            request_id=extracted_id,
        )

    allowed_keys = {"jsonrpc", "id", "method", "params"}
    extra_keys = set(raw.keys()) - allowed_keys
    if extra_keys:
        raise RpcError(
            ErrorCode.INVALID_REQUEST,
            f"Unexpected request fields: {sorted(extra_keys)}",
            request_id=extracted_id,
        )

    return {
        "jsonrpc": "2.0",
        "id": extracted_id,
        "method": method,
        "params": params,
    }


def serialize_message(payload: dict[str, Any]) -> str:
    """Serialize a JSON-RPC frame strictly without NaN/Infinity."""
    try:
        return json.dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )
    except (ValueError, TypeError) as exc:
        raise RpcError(
            ErrorCode.SERIALIZATION_ERROR,
            f"Failed to serialize JSON-RPC frame: {exc}",
        ) from exc


def make_response(request_id: RequestId, result: dict[str, Any]) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 success response frame."""
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "result": result,
    }


def make_error_response(
    request_id: RequestId | None,
    code: ErrorCode | int,
    message: str,
    data: Any = None,
) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 error response frame."""
    error_obj: dict[str, Any] = {
        "code": int(code),
        "message": message,
    }
    if data is not None:
        error_obj["data"] = data
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": error_obj,
    }


def make_progress_notification(
    request_id: RequestId,
    percent: float,
    message: str,
    stage: str | None = None,
) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 progress notification frame."""
    if not isinstance(percent, (int, float)) or isinstance(percent, bool):
        raise RpcError(ErrorCode.SERIALIZATION_ERROR, "Progress percent must be a number")
    if not math.isfinite(percent) or percent < 0.0 or percent > 100.0:
        raise RpcError(
            ErrorCode.SERIALIZATION_ERROR,
            f"Progress percent must be finite and in [0, 100], got {percent!r}",
        )
    params: dict[str, Any] = {
        "request_id": request_id,
        "percent": float(percent),
        "message": str(message),
    }
    if stage is not None:
        params["stage"] = str(stage)
    return {
        "jsonrpc": "2.0",
        "method": "progress",
        "params": params,
    }


class StdoutWriter:
    """Thread-safe NDJSON writer dedicated exclusively to RPC stdout."""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream
        self._lock = threading.Lock()

    def write_frame(self, payload: dict[str, Any]) -> None:
        line = serialize_message(payload)
        with self._lock:
            self._stream.write(line + "\n")
            self._stream.flush()

    def write_response(self, request_id: RequestId, result: dict[str, Any]) -> None:
        try:
            self.write_frame(make_response(request_id, result))
        except RpcError as exc:
            self.write_error(
                request_id,
                ErrorCode.SERIALIZATION_ERROR,
                exc.message,
            )

    def write_error(
        self,
        request_id: RequestId | None,
        code: ErrorCode | int,
        message: str,
        data: Any = None,
    ) -> None:
        frame = make_error_response(request_id, code, message, data=data)
        try:
            self.write_frame(frame)
        except RpcError:
            # Drop unserializable auxiliary data so stdout always receives valid JSON.
            fallback = make_error_response(
                request_id,
                ErrorCode.SERIALIZATION_ERROR,
                message,
            )
            self.write_frame(fallback)

    def write_progress(
        self,
        request_id: RequestId,
        percent: float,
        message: str,
        stage: str | None = None,
    ) -> None:
        self.write_frame(make_progress_notification(request_id, percent, message, stage=stage))
