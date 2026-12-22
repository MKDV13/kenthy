"""End-to-end subprocess tests for engine.rpc_server over stdin/stdout NDJSON."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from engine.rpc_server import _resolve_resource_override

REPO_ROOT = Path(__file__).resolve().parent.parent
RPC_SCHEMA = json.loads((REPO_ROOT / "schemas" / "rpc.schema.json").read_text(encoding="utf-8"))
RPC_VALIDATOR = Draft202012Validator(RPC_SCHEMA)


def test_missing_frozen_resource_override_falls_back_to_embedded_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "missing"
    monkeypatch.setattr(sys, "frozen", True, raising=False)

    assert _resolve_resource_override(missing, "plugins directory") is None

    missing.mkdir()
    assert _resolve_resource_override(missing, "plugins directory") == missing


def _spawn_server(data_dir: Path, plugins_dir: Path | None = None) -> subprocess.Popen[str]:
    cmd = [
        sys.executable,
        "-u",
        "-m",
        "engine.rpc_server",
        "--data-dir",
        str(data_dir),
    ]
    if plugins_dir is not None:
        cmd.extend(["--plugins-dir", str(plugins_dir)])
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.Popen(
        cmd,
        cwd=str(REPO_ROOT),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )


def _send(proc: subprocess.Popen[str], payload: dict[str, Any]) -> None:
    assert proc.stdin is not None
    proc.stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
    proc.stdin.flush()


def _read_frame(proc: subprocess.Popen[str]) -> dict[str, Any]:
    assert proc.stdout is not None
    line = proc.stdout.readline()
    assert line, "Unexpected EOF from rpc_server stdout"
    frame = json.loads(line)
    RPC_VALIDATOR.validate(frame)
    return frame


def test_rpc_server_health_plugins_dispatch_and_clean_eof(tmp_path: Path) -> None:
    plugins_dir = tmp_path / "plugins"
    echo_dir = plugins_dir / "sample_echo"
    echo_dir.mkdir(parents=True)
    (echo_dir / "manifest.json").write_text(
        json.dumps(
            {
                "id": "sample_echo",
                "name": "Sample Echo",
                "version": "0.1.0",
                "icon": "flask-conical",
                "order": 1,
                "description": "Echo test plugin",
                "extensions": [".txt"],
                "actions": [
                    {
                        "name": "ping",
                        "label": "Ping",
                        "description": "Return pong and emit progress.",
                        "supports_progress": True,
                        "supports_cancel": True,
                    }
                ],
                "capabilities": {
                    "import": False,
                    "export": False,
                    "fit": False,
                    "batch": False,
                    "streaming": True,
                },
            }
        ),
        encoding="utf-8",
    )
    (echo_dir / "plugin.py").write_text(
        "def handle_action(action, params, emit_progress, cancel_event):\n"
        "    print('stray print must never hit rpc stdout')\n"
        "    emit_progress(50.0, 'halfway', 'run')\n"
        "    return {'pong': params.get('msg')}\n",
        encoding="utf-8",
    )

    proc = _spawn_server(tmp_path, plugins_dir=plugins_dir)
    try:
        _send(proc, {"jsonrpc": "2.0", "id": "h1", "method": "system.health"})
        health = _read_frame(proc)
        assert health["id"] == "h1"
        assert health["result"]["status"] == "ok"
        assert health["result"]["plugins_loaded"] == 1
        assert health["result"]["plugin_errors"] == []

        _send(proc, {"jsonrpc": "2.0", "id": "l1", "method": "system.list_plugins"})
        listed = _read_frame(proc)
        assert [p["id"] for p in listed["result"]["plugins"]] == ["sample_echo"]

        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": "p1",
                "method": "plugin.sample_echo.ping",
                "params": {"msg": "kenthy"},
            },
        )
        progress = _read_frame(proc)
        assert progress["method"] == "progress"
        assert progress["params"]["request_id"] == "p1"
        assert progress["params"]["percent"] == 50.0

        plugin_resp = _read_frame(proc)
        assert plugin_resp["id"] == "p1"
        assert plugin_resp["result"] == {"pong": "kenthy"}

        assert proc.stdin is not None
        proc.stdin.close()
        exit_code = proc.wait(timeout=5)
        assert exit_code == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)

    stderr_output = proc.stderr.read() if proc.stderr else ""
    assert "stray print must never hit rpc stdout" in stderr_output
    assert (tmp_path / "logs" / "engine.log").is_file()


def test_rpc_server_demo_progress_completion_and_cancel(tmp_path: Path) -> None:
    proc = _spawn_server(tmp_path)
    try:
        # 1) Full completion stream
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": "demo-full",
                "method": "system.demo_progress",
                "params": {"steps": 4, "step_delay_ms": 10},
            },
        )
        percents: list[float] = []
        final_frame: dict[str, Any] | None = None
        for _ in range(10):
            frame = _read_frame(proc)
            if frame.get("method") == "progress":
                percents.append(frame["params"]["percent"])
            else:
                final_frame = frame
                break
        assert final_frame is not None
        assert final_frame["id"] == "demo-full"
        assert final_frame["result"]["completed"] is True
        assert percents[0] == 0.0
        assert percents[-1] == 100.0

        # 2) Cooperative mid-flight cancellation
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": "demo-cancel",
                "method": "system.demo_progress",
                "params": {"steps": 40, "step_delay_ms": 80},
            },
        )
        # Wait until at least the initial progress frame arrives so the worker is active.
        first_progress = _read_frame(proc)
        assert first_progress["method"] == "progress"
        assert first_progress["params"]["request_id"] == "demo-cancel"

        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": "cancel-cmd",
                "method": "system.cancel",
                "params": {"request_id": "demo-cancel"},
            },
        )

        responses: dict[str, dict[str, Any]] = {}
        for _ in range(20):
            frame = _read_frame(proc)
            if "id" in frame:
                responses[str(frame["id"])] = frame
                if "cancel-cmd" in responses and "demo-cancel" in responses:
                    break

        assert responses["cancel-cmd"]["result"] == {
            "request_id": "demo-cancel",
            "cancelled": True,
        }
        assert responses["demo-cancel"]["error"]["code"] == -32001

        assert proc.stdin is not None
        proc.stdin.close()
        assert proc.wait(timeout=5) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
