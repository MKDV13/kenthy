"""Kenthy JSON-RPC 2.0 NDJSON server running over stdin/stdout."""

from __future__ import annotations

import argparse
import logging
import os
import platform
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, TextIO

from engine import __version__
from engine.logging_setup import setup_logging
from engine.protocol import (
    CancelledError,
    ErrorCode,
    RequestId,
    RpcError,
    StdoutWriter,
    parse_request_line,
)
from engine.registry import PluginRegistry

logger = logging.getLogger("kenthy.rpc")

DEFAULT_MAX_WORKERS = 4
_DEFAULT_DEMO_STEPS = 20
_DEFAULT_DEMO_DELAY_MS = 100


class RpcServer:
    """Line-delimited JSON-RPC 2.0 server communicating strictly via stdin/stdout."""

    def __init__(
        self,
        stdin: TextIO,
        stdout: TextIO,
        registry: PluginRegistry,
        max_workers: int = DEFAULT_MAX_WORKERS,
    ) -> None:
        self._stdin = stdin
        self._writer = StdoutWriter(stdout)
        self._registry = registry
        self._max_workers = max(1, max_workers)
        self._start_time = time.monotonic()
        self._active_lock = threading.Lock()
        self._active_cancels: dict[RequestId, threading.Event] = {}

    def serve_forever(self) -> None:
        """Read NDJSON requests until EOF, then cancel active tasks and exit cleanly."""
        logger.info(
            "RPC server started (version=%s, pid=%d, plugins=%d, errors=%d)",
            __version__,
            os.getpid(),
            len(self._registry.list_manifests()),
            len(self._registry.list_errors()),
        )
        executor = ThreadPoolExecutor(
            max_workers=self._max_workers,
            thread_name_prefix="kenthy-rpc",
        )
        try:
            for raw_line in self._stdin:
                line = raw_line.strip()
                if not line:
                    continue

                try:
                    request = parse_request_line(line)
                except RpcError as exc:
                    logger.warning("Malformed RPC request: %s", exc.message)
                    self._writer.write_error(exc.request_id, exc.code, exc.message, data=exc.data)
                    continue

                request_id: RequestId = request["id"]
                method: str = request["method"]
                params: dict[str, Any] = request["params"]

                # Handle cancellation immediately on the reader loop so it never
                # deadlocks behind a saturated worker pool.
                if method == "system.cancel":
                    self._handle_cancel_sync(request_id, params)
                    continue

                parts = method.split(".")
                if method.startswith("plugin.") and len(parts) == 3 and parts[1] and parts[2]:
                    try:
                        self._registry.prepare_dispatch(parts[1], parts[2])
                    except RpcError as exc:
                        self._writer.write_error(
                            request_id, exc.code, exc.message, data=exc.data
                        )
                        continue
                    except Exception as exc:
                        logger.exception(
                            "Failed to prepare plugin action '%s' (id=%r)",
                            method,
                            request_id,
                        )
                        self._writer.write_error(
                            request_id, ErrorCode.PLUGIN_ERROR, str(exc)
                        )
                        continue

                cancel_event = threading.Event()
                with self._active_lock:
                    self._active_cancels[request_id] = cancel_event

                executor.submit(
                    self._execute_request,
                    request_id,
                    method,
                    params,
                    cancel_event,
                )
        finally:
            self._cancel_all_active()
            executor.shutdown(wait=True, cancel_futures=True)
            logger.info("RPC server shutting down cleanly after stdin EOF")

    def _cancel_all_active(self) -> None:
        with self._active_lock:
            for event in self._active_cancels.values():
                event.set()

    def _handle_cancel_sync(self, request_id: RequestId, params: dict[str, Any]) -> None:
        target_id = params.get("request_id")
        if isinstance(target_id, bool) or not (
            isinstance(target_id, int) or (isinstance(target_id, str) and len(target_id) > 0)
        ):
            self._writer.write_error(
                request_id,
                ErrorCode.INVALID_PARAMS,
                "Field 'params.request_id' must be a non-empty string or integer",
            )
            return

        with self._active_lock:
            event = self._active_cancels.get(target_id)
            if event is not None:
                event.set()
                cancelled = True
            else:
                cancelled = False

        logger.info("system.cancel target=%r matched=%s", target_id, cancelled)
        self._writer.write_response(
            request_id,
            {"request_id": target_id, "cancelled": cancelled},
        )

    def _execute_request(
        self,
        request_id: RequestId,
        method: str,
        params: dict[str, Any],
        cancel_event: threading.Event,
    ) -> None:
        def emit_progress(percent: float, message: str, stage: str | None = None) -> None:
            self._writer.write_progress(request_id, percent, message, stage=stage)

        try:
            if method == "system.health":
                result = self._handle_health()
            elif method == "system.list_plugins":
                result = self._handle_list_plugins()
            elif method == "system.demo_progress":
                result = self._handle_demo_progress(params, emit_progress, cancel_event)
            elif method.startswith("plugin."):
                result = self._handle_plugin_call(method, params, emit_progress, cancel_event)
            else:
                raise RpcError(
                    ErrorCode.METHOD_NOT_FOUND,
                    f"Unknown method '{method}'",
                )

            self._writer.write_response(request_id, result)
        except CancelledError as exc:
            logger.info("Request %r cancelled: %s", request_id, exc.message)
            self._writer.write_error(request_id, ErrorCode.REQUEST_CANCELLED, exc.message)
        except RpcError as exc:
            logger.warning("Request %r failed with code %d: %s", request_id, exc.code, exc.message)
            self._writer.write_error(request_id, exc.code, exc.message, data=exc.data)
        except Exception as exc:
            logger.exception("Unhandled error while executing '%s' (id=%r)", method, request_id)
            code = ErrorCode.PLUGIN_ERROR if method.startswith("plugin.") else ErrorCode.INTERNAL_ERROR
            self._writer.write_error(request_id, code, str(exc))
        finally:
            with self._active_lock:
                self._active_cancels.pop(request_id, None)

    def _handle_health(self) -> dict[str, Any]:
        uptime_ms = int((time.monotonic() - self._start_time) * 1000)
        return {
            "status": "ok",
            "engine_version": __version__,
            "python_version": platform.python_version(),
            "pid": os.getpid(),
            "uptime_ms": uptime_ms,
            "plugins_loaded": len(self._registry.list_manifests()),
            "plugin_errors": self._registry.list_errors(),
        }

    def _handle_list_plugins(self) -> dict[str, Any]:
        return {
            "plugins": self._registry.list_manifests(),
            "plugin_errors": self._registry.list_errors(),
        }

    def _handle_demo_progress(
        self,
        params: dict[str, Any],
        emit_progress: Any,
        cancel_event: threading.Event,
    ) -> dict[str, Any]:
        steps = params.get("steps", _DEFAULT_DEMO_STEPS)
        step_delay_ms = params.get("step_delay_ms", _DEFAULT_DEMO_DELAY_MS)

        if isinstance(steps, bool) or not isinstance(steps, int) or not (1 <= steps <= 200):
            raise RpcError(
                ErrorCode.INVALID_PARAMS,
                "Field 'steps' must be an integer between 1 and 200",
            )
        if (
            isinstance(step_delay_ms, bool)
            or not isinstance(step_delay_ms, int)
            or not (0 <= step_delay_ms <= 2000)
        ):
            raise RpcError(
                ErrorCode.INVALID_PARAMS,
                "Field 'step_delay_ms' must be an integer between 0 and 2000",
            )

        started = time.monotonic()
        delay_seconds = step_delay_ms / 1000.0
        emit_progress(0.0, "Starting diagnostic progress stream...", "init")

        for step in range(1, steps + 1):
            if cancel_event.wait(timeout=delay_seconds):
                raise CancelledError(f"Diagnostic stream cancelled at step {step}/{steps}")
            percent = round((step / steps) * 100.0, 2)
            emit_progress(percent, f"Step {step}/{steps} completed", "running")

        elapsed_ms = int((time.monotonic() - started) * 1000)
        logger.info("system.demo_progress completed (%d steps, %d ms)", steps, elapsed_ms)
        return {
            "completed": True,
            "steps": steps,
            "elapsed_ms": elapsed_ms,
        }

    def _handle_plugin_call(
        self,
        method: str,
        params: dict[str, Any],
        emit_progress: Any,
        cancel_event: threading.Event,
    ) -> dict[str, Any]:
        parts = method.split(".")
        if len(parts) != 3 or not parts[1] or not parts[2]:
            raise RpcError(
                ErrorCode.METHOD_NOT_FOUND,
                f"Plugin method must match 'plugin.<id>.<action>', got '{method}'",
            )
        plugin_id, action = parts[1], parts[2]
        return self._registry.dispatch(plugin_id, action, params, emit_progress, cancel_event)


def _reconfigure_utf8(stream: TextIO) -> None:
    reconfigure = getattr(stream, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _resolve_resource_override(path: Path | None, resource_name: str) -> Path | None:
    if path is None or path.exists():
        return path
    if getattr(sys, "frozen", False):
        logger.warning(
            "Packaged %s override does not exist at %s; using embedded bundle resources",
            resource_name,
            path,
        )
        return None
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Kenthy Python JSON-RPC 2.0 sidecar server")
    parser.add_argument("--data-dir", default=None, help="Directory for logs/engine.log")
    parser.add_argument("--plugins-dir", default=None, help="Override plugins directory")
    parser.add_argument("--schema-path", default=None, help="Override plugin manifest schema")
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="Logging verbosity",
    )
    args = parser.parse_args(argv)

    level = getattr(logging, args.log_level, logging.INFO)
    _reconfigure_utf8(sys.stdin)
    _reconfigure_utf8(sys.stdout)
    _reconfigure_utf8(sys.stderr)

    # Reserve the real stdout exclusively for JSON-RPC frames and redirect
    # global sys.stdout to stderr so stray print() calls cannot corrupt IPC.
    rpc_stdout = sys.stdout
    sys.stdout = sys.stderr

    setup_logging(data_dir=args.data_dir, level=level, stderr_stream=sys.stderr)

    plugins_dir = _resolve_resource_override(
        Path(args.plugins_dir) if args.plugins_dir else None,
        "plugins directory",
    )
    schema_path = _resolve_resource_override(
        Path(args.schema_path) if args.schema_path else None,
        "plugin schema",
    )
    registry = PluginRegistry(plugins_dir=plugins_dir, schema_path=schema_path)
    registry.discover()

    server = RpcServer(stdin=sys.stdin, stdout=rpc_stdout, registry=registry)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("RPC server interrupted by KeyboardInterrupt")
    finally:
        logging.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
