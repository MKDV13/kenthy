"""Dynamic, fault-isolated discovery and dispatch for lone-wolf plugins."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import logging
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

from jsonschema import Draft202012Validator

from engine.protocol import ErrorCode, RpcError

logger = logging.getLogger("kenthy.registry")

ProgressEmitter = Callable[[float, str, str | None], None]
ActionHandler = Callable[[str, dict[str, Any], ProgressEmitter, threading.Event], dict[str, Any]]

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _resolve_runtime_resource(relative_path: Path, dev_path: Path) -> Path:
    """Resolve bundled data first, then fall back to the repository in development."""
    roots: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass))
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent)
    roots.append(_REPO_ROOT)

    for root in roots:
        candidate = root / relative_path
        if candidate.exists():
            return candidate
    return dev_path


DEFAULT_PLUGINS_DIR = _resolve_runtime_resource(
    Path("engine") / "plugins",
    _REPO_ROOT / "engine" / "plugins",
)
DEFAULT_PLUGIN_SCHEMA_PATH = _resolve_runtime_resource(
    Path("schemas") / "plugin.schema.json",
    _REPO_ROOT / "schemas" / "plugin.schema.json",
)


@dataclass(frozen=True)
class PluginErrorRecord:
    """Recorded failure for a plugin that could not be loaded."""

    plugin_dir: str
    error: str

    def to_dict(self) -> dict[str, str]:
        return {"plugin_dir": self.plugin_dir, "error": self.error}


@dataclass(frozen=True)
class LoadedPlugin:
    """Validated and imported plugin ready to handle RPC actions."""

    manifest: dict[str, Any]
    module: ModuleType
    handler: ActionHandler
    directory: Path


def _evict_plugin_modules(package_name: str) -> None:
    prefix = f"{package_name}."
    for key in list(sys.modules):
        if key == package_name or key.startswith(prefix):
            sys.modules.pop(key, None)


def _load_manifest_validator(schema_path: Path) -> Draft202012Validator:
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


class PluginRegistry:
    """Loads isolated plugins from ``engine/plugins/<slug>/``.

    Directories beginning with ``_`` or ``.`` are ignored. Any failure while
    validating or importing one plugin is captured in ``plugin_errors`` without
    preventing other plugins or the RPC server from running.
    """

    def __init__(
        self,
        plugins_dir: Path | None = None,
        schema_path: Path | None = None,
    ) -> None:
        self.plugins_dir = (
            Path(plugins_dir)
            if plugins_dir is not None
            else _resolve_runtime_resource(
                Path("engine") / "plugins",
                _REPO_ROOT / "engine" / "plugins",
            )
        )
        self.schema_path = (
            Path(schema_path)
            if schema_path is not None
            else _resolve_runtime_resource(
                Path("schemas") / "plugin.schema.json",
                _REPO_ROOT / "schemas" / "plugin.schema.json",
            )
        )
        self._validator = _load_manifest_validator(self.schema_path)
        self._plugins: dict[str, LoadedPlugin] = {}
        self._errors: list[PluginErrorRecord] = []

    def discover(self) -> None:
        """Scan ``plugins_dir`` and populate loaded plugins and errors."""
        loaded: dict[str, LoadedPlugin] = {}
        errors: list[PluginErrorRecord] = []

        if not self.plugins_dir.exists():
            logger.info("Plugins directory does not exist yet: %s", self.plugins_dir)
            self._plugins = {}
            self._errors = []
            return

        for entry in sorted(self.plugins_dir.iterdir(), key=lambda p: p.name):
            if not entry.is_dir():
                continue
            if entry.name.startswith("_") or entry.name.startswith("."):
                continue

            try:
                plugin = self._load_single_plugin(entry, loaded)
                loaded[plugin.manifest["id"]] = plugin
                logger.info(
                    "Loaded plugin '%s' v%s from %s",
                    plugin.manifest["id"],
                    plugin.manifest["version"],
                    entry.name,
                )
            except Exception as exc:
                logger.exception("Failed to load plugin from '%s'", entry.name)
                errors.append(PluginErrorRecord(plugin_dir=entry.name, error=str(exc)))

        self._plugins = dict(
            sorted(
                loaded.items(),
                key=lambda item: (item[1].manifest["order"], item[1].manifest["id"]),
            )
        )
        self._errors = errors

    def _load_single_plugin(
        self,
        entry: Path,
        already_loaded: dict[str, LoadedPlugin],
    ) -> LoadedPlugin:
        manifest_path = entry / "manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Missing manifest.json in plugin '{entry.name}'")

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        validation_errors = sorted(
            self._validator.iter_errors(manifest),
            key=lambda e: list(e.path),
        )
        if validation_errors:
            first = validation_errors[0]
            location = ".".join(str(part) for part in first.path) or "<root>"
            raise ValueError(f"Invalid manifest at '{location}': {first.message}")

        plugin_id = manifest["id"]
        if plugin_id != entry.name:
            raise ValueError(
                f"Manifest id '{plugin_id}' does not match directory name '{entry.name}'"
            )
        if plugin_id in already_loaded:
            raise ValueError(f"Duplicate plugin id '{plugin_id}'")

        plugin_py = entry / "plugin.py"
        if not plugin_py.is_file():
            raise FileNotFoundError(f"Missing plugin.py in plugin '{entry.name}'")

        package_name = f"kenthy_plugin_{plugin_id}"
        module_name = f"{package_name}.plugin"
        _evict_plugin_modules(package_name)
        try:
            init_py = entry / "__init__.py"
            if init_py.is_file():
                pkg_spec = importlib.util.spec_from_file_location(
                    package_name,
                    init_py,
                    submodule_search_locations=[str(entry)],
                )
                if pkg_spec is None or pkg_spec.loader is None:
                    raise ImportError(f"Cannot create package spec for '{init_py}'")
                pkg_module = importlib.util.module_from_spec(pkg_spec)
                sys.modules[package_name] = pkg_module
                pkg_spec.loader.exec_module(pkg_module)
            else:
                pkg_spec = importlib.machinery.ModuleSpec(
                    package_name,
                    loader=None,
                    is_package=True,
                )
                pkg_spec.submodule_search_locations = [str(entry)]
                pkg_module = importlib.util.module_from_spec(pkg_spec)
                sys.modules[package_name] = pkg_module

            spec = importlib.util.spec_from_file_location(module_name, plugin_py)
            if spec is None or spec.loader is None:
                raise ImportError(f"Cannot create module spec for '{plugin_py}'")

            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            spec.loader.exec_module(module)

            handler = getattr(module, "handle_action", None)
            if not callable(handler):
                raise TypeError(f"Plugin '{plugin_id}' must expose a callable 'handle_action'")
        except Exception:
            _evict_plugin_modules(package_name)
            raise

        return LoadedPlugin(
            manifest=manifest,
            module=module,
            handler=handler,
            directory=entry,
        )

    def list_manifests(self) -> list[dict[str, Any]]:
        """Return loaded plugin manifests sorted by ``(order, id)``."""
        return [dict(plugin.manifest) for plugin in self._plugins.values()]

    def list_errors(self) -> list[dict[str, str]]:
        """Return plugin load errors recorded during discovery."""
        return [record.to_dict() for record in self._errors]

    def get(self, plugin_id: str) -> LoadedPlugin | None:
        return self._plugins.get(plugin_id)

    def dispatch(
        self,
        plugin_id: str,
        action: str,
        params: dict[str, Any],
        emit_progress: ProgressEmitter,
        cancel_event: threading.Event,
    ) -> dict[str, Any]:
        """Dispatch an RPC action to an isolated plugin handler."""
        plugin = self._plugins.get(plugin_id)
        if plugin is None:
            raise RpcError(
                ErrorCode.PLUGIN_NOT_FOUND,
                f"Plugin '{plugin_id}' is not loaded",
            )

        declared_actions = {item["name"] for item in plugin.manifest["actions"]}
        if action not in declared_actions:
            raise RpcError(
                ErrorCode.METHOD_NOT_FOUND,
                f"Plugin '{plugin_id}' does not declare action '{action}'",
            )

        result = plugin.handler(action, params, emit_progress, cancel_event)
        if not isinstance(result, dict):
            raise RpcError(
                ErrorCode.PLUGIN_ERROR,
                f"Plugin '{plugin_id}.{action}' must return a JSON object (dict)",
            )
        return result

    def prepare_dispatch(self, plugin_id: str, action: str) -> None:
        """Run an optional plugin preparation hook before worker-thread dispatch."""
        plugin = self._plugins.get(plugin_id)
        if plugin is None:
            raise RpcError(
                ErrorCode.PLUGIN_NOT_FOUND,
                f"Plugin '{plugin_id}' is not loaded",
            )

        declared_actions = {item["name"] for item in plugin.manifest["actions"]}
        if action not in declared_actions:
            raise RpcError(
                ErrorCode.METHOD_NOT_FOUND,
                f"Plugin '{plugin_id}' does not declare action '{action}'",
            )

        prepare_action = getattr(plugin.module, "prepare_action", None)
        if callable(prepare_action):
            prepare_action(action)
