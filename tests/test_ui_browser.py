"""The page in a real browser: instant log lines, the glow, the stale-plan race and the tamper wall."""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import threading
import time
from functools import partial
from pathlib import Path

import httpx
import pytest
import uvicorn
from test_live_activity import reply

from mathfax_agent.control.deepseek_provider import LazyDeepSeek
from mathfax_agent.service import activity as activity_module
from mathfax_agent.service.config import ServerConfig
from mathfax_agent.web.app import create_app

SPEC = Path(__file__).parent / "e2e" / "ui_spec.js"


def browser_available() -> bool:
    node = shutil.which("node")
    return bool(node) and subprocess.run([node, "-e", "require('playwright')"], capture_output=True,
                                         check=False).returncode == 0


@pytest.mark.skipif(not browser_available(), reason="node with playwright is not installed")
def test_the_page_in_a_browser(tmp_path, monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        time.sleep(3.0)
        return reply(json.loads(request.content)["model"])

    monkeypatch.setattr(activity_module, "HEARTBEAT_SECS", 0.6)
    monkeypatch.setattr("mathfax_agent.service.run_manager.LazyDeepSeek",
                        partial(LazyDeepSeek, transport=httpx.MockTransport(handler), api_key="test-key-000000"))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    app = create_app(ServerConfig(tmp_path / "projects", provider="deepseek", max_run_usd=1.0))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 30
        while not server.started:
            assert time.monotonic() < deadline and thread.is_alive(), "the server did not start"
            time.sleep(0.05)
        done = subprocess.run([shutil.which("node"), str(SPEC), f"http://127.0.0.1:{port}", str(tmp_path / "projects")],
                              capture_output=True, text=True, timeout=480, check=False)
        assert done.returncode == 0, done.stderr[-4000:] + done.stdout[-2000:]
    finally:
        server.should_exit = True
        thread.join(timeout=10)
