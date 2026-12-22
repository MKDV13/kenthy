"""Idempotent, fail-safe logging setup for the Kenthy Python sidecar.

All logs go strictly to stderr and a UTF-8 rotating file under
``<data_dir>/logs/engine.log``. ``stdout`` is never used for logging.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TextIO

LOG_FORMAT = "%(asctime)s [%(levelname)s] [%(threadName)s] %(name)s: %(message)s"
MAX_LOG_BYTES = 1_048_576  # 1 MiB
BACKUP_COUNT = 3
_MANAGED_ATTR = "_kenthy_managed"
_DEFAULT_IDENTIFIER = "dev.kenthy.workbench"


def resolve_data_dir(data_dir: Path | str | None = None) -> Path:
    """Resolve the application data directory for sidecar logs."""
    if data_dir is not None:
        return Path(data_dir)
    env_dir = os.environ.get("KENTHY_DATA_DIR")
    if env_dir:
        return Path(env_dir)
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / _DEFAULT_IDENTIFIER
        return Path.home() / "AppData" / "Roaming" / _DEFAULT_IDENTIFIER
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg) / "kenthy"
    return Path.home() / ".local" / "share" / "kenthy"


def _remove_managed_handlers(root: logging.Logger) -> None:
    for handler in list(root.handlers):
        if getattr(handler, _MANAGED_ATTR, False):
            root.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass


def _install_exception_hooks() -> None:
    logger = logging.getLogger("kenthy.engine")

    def _sys_excepthook(
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_tb: object,
    ) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)  # type: ignore[arg-type]
            return
        logger.critical(
            "Uncaught exception in main thread",
            exc_info=(exc_type, exc_value, exc_tb),  # type: ignore[arg-type]
        )

    def _threading_excepthook(args: threading.ExceptHookArgs) -> None:
        thread_name = args.thread.name if args.thread is not None else "unknown"
        exc_value = args.exc_value
        exc_tb = args.exc_traceback
        if exc_value is None:
            logger.critical("Uncaught exception in thread %s: %s", thread_name, args.exc_type)
            return
        logger.critical(
            "Uncaught exception in thread %s",
            thread_name,
            exc_info=(args.exc_type, exc_value, exc_tb),
        )

    sys.excepthook = _sys_excepthook
    threading.excepthook = _threading_excepthook


def setup_logging(
    data_dir: Path | str | None = None,
    level: int = logging.INFO,
    stderr_stream: TextIO | None = None,
) -> Path | None:
    """Configure root logging safely and idempotently.

    Returns the path to ``engine.log`` when the rotating file handler is
    successfully attached, or ``None`` if file logging could not be initialized.
    """
    stream = stderr_stream if stderr_stream is not None else sys.stderr
    root = logging.getLogger()
    root.setLevel(level)
    _remove_managed_handlers(root)

    formatter = logging.Formatter(LOG_FORMAT)

    stderr_handler = logging.StreamHandler(stream=stream)
    stderr_handler.setLevel(level)
    stderr_handler.setFormatter(formatter)
    setattr(stderr_handler, _MANAGED_ATTR, True)
    root.addHandler(stderr_handler)

    log_file: Path | None = None
    try:
        resolved_dir = resolve_data_dir(data_dir)
        logs_dir = resolved_dir / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        candidate = logs_dir / "engine.log"
        file_handler = RotatingFileHandler(
            candidate,
            maxBytes=MAX_LOG_BYTES,
            backupCount=BACKUP_COUNT,
            encoding="utf-8",
        )
        file_handler.setLevel(level)
        file_handler.setFormatter(formatter)
        setattr(file_handler, _MANAGED_ATTR, True)
        root.addHandler(file_handler)
        log_file = candidate
    except OSError as exc:
        try:
            stream.write(f"[kenthy.logging] Failed to initialize file log: {exc}\n")
            stream.flush()
        except Exception:
            pass

    _install_exception_hooks()
    return log_file
