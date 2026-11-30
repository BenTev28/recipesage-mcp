"""The real entry point in http mode: starts uvicorn, serves metadata, and keeps secrets out of its output."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from typing import Any

import httpx

KEY = "entrypoint-test-key-" + "z" * 32


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_http_mode_starts_and_serves_metadata(tmp_path: Any) -> None:
    port = free_port()
    env = {
        "PATH": os.environ.get("PATH", ""),
        "RECIPESAGE_API_URL": "https://recipes.example.com/api",
        "MCP_TRANSPORT": "http",
        "MCP_HOST": "127.0.0.1",
        "MCP_PORT": str(port),
        "MCP_PUBLIC_URL": f"http://localhost:{port}",
        "TOKEN_ENCRYPTION_KEY": KEY,
        "DATA_DIR": str(tmp_path / "data"),
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "recipesage_mcp"],
        env=env,
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 20
        while True:
            try:
                if httpx.get(f"{base}/healthz", timeout=1).text == "ok":
                    break
            except httpx.HTTPError:
                pass
            assert proc.poll() is None, proc.communicate()[1]
            assert time.monotonic() < deadline, "server didn't start"
            time.sleep(0.2)
        meta = httpx.get(f"{base}/.well-known/oauth-authorization-server", headers={"Host": f"localhost:{port}"})
        assert meta.json()["issuer"] == f"http://localhost:{port}"
        # Host header validation: an unexpected hostname can't reach the MCP endpoint.
        bad = httpx.post(f"{base}/mcp", json={}, headers={"Host": "evil.example.com"})
        assert bad.status_code in (401, 421)
        assert (tmp_path / "data" / "auth.sqlite3").exists()
    finally:
        proc.terminate()
        _, stderr = proc.communicate(timeout=10)
    assert KEY not in stderr
    assert "Starting recipesage-mcp (http)" in stderr
