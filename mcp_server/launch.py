"""Start the MCP server as a child process on a given database and a free port.

Used by the measurement scripts and the tests, so they never touch data/ucj.db or a server you
already have running.
"""

from __future__ import annotations

import atexit
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from config.settings import PROJECT_ROOT


class ServerProcess:
    def __init__(self, db_path: str | Path, log_path: str | Path):
        self.db_path, self.log_path = Path(db_path), Path(log_path)
        self.proc: subprocess.Popen | None = None
        self.url = ""

    def start(self, timeout_s: float = 30) -> str:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        log = open(self.log_path, "w")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "mcp_server.server"], cwd=PROJECT_ROOT, stdout=log, stderr=subprocess.STDOUT,
            env={**os.environ, "UCJ_DB_PATH": str(self.db_path), "MCP_SERVER_PORT": str(port),
                 "MCP_SERVER_HOST": "127.0.0.1"})
        atexit.register(self.stop)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                tail = self.log_path.read_text().strip().splitlines()[-1:]
                raise RuntimeError(f"MCP server did not start: {' '.join(tail)}")
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.1).close()
                self.url = f"http://127.0.0.1:{port}/mcp"
                return self.url
            except OSError:
                time.sleep(0.1)
        self.stop()
        raise RuntimeError(f"MCP server did not start within {timeout_s:.0f} seconds")

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=10)
