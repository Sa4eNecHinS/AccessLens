import json
import os
import signal
import socket
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from api_access_tester.io import InputError

pytestmark = pytest.mark.skipif(os.name != "posix", reason="requires POSIX Unix sockets")


def test_auth_demo_records_independent_sessions_across_processes(tmp_path, monkeypatch):
    from examples import network_auth_demo

    original_connect = socket.socket.connect

    def connect_locally(self, address):
        assert self.family == socket.AF_UNIX
        return original_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect_locally)
    monkeypatch.setenv("WEB_CONCURRENCY", "2")
    output = tmp_path / "auth.json"
    report = network_auth_demo.run_demo(output)
    assert json.loads(output.read_text()) == report
    assert report["client_pid"] == os.getpid() != report["server_pid"]
    assert report["transport"] == "unix_http"
    assert report["anonymous_status"] == 401
    assert report["invalid_credentials_status"] == 401
    assert report["users"] == {
        "user_a": {"login_status": 204, "me_status": 200, "identity_verified": True},
        "user_b": {"login_status": 204, "me_status": 200, "identity_verified": True},
    }
    assert report["separate_cookies"] is True
    assert set(report) == {
        "mode", "transport", "server_pid", "client_pid", "anonymous_status",
        "invalid_credentials_status", "users", "separate_cookies",
    }


def test_auth_manager_wraps_connection_errors(tmp_path: Path):
    from examples.auth_manager import AuthenticationManager

    manager = AuthenticationManager(tmp_path / "missing.sock")
    with manager.session() as client:
        with pytest.raises(InputError, match="authentication fixture is not reachable"):
            manager.sign_in(client, "user_a", "synthetic-only-placeholder")


def test_terminated_demo_reaps_server_and_removes_socket(tmp_path, monkeypatch):
    marker = tmp_path / "pid"
    program = """
from pathlib import Path
import os, signal, sys
from examples import network_auth_demo

marker = Path(sys.argv[1])

def interrupt(server_pid, manager, passwords):
    marker.write_text(f'{server_pid}\\n{manager.socket_path.parent}')
    os.kill(os.getpid(), signal.SIGTERM)

network_auth_demo.collect_auth = interrupt
sys.argv = [sys.argv[0], '--output', sys.argv[2]]
network_auth_demo.main()
"""
    # Keep the UDS path short even when pytest's fixture directory is deeply nested.
    with TemporaryDirectory(prefix="acl-test-") as temp_dir:
        monkeypatch.setenv("TMPDIR", temp_dir)
        result = subprocess.run(
            [sys.executable, "-c", program, str(marker), str(tmp_path / "auth.json")],
            timeout=15, check=False,
        )
        pid, socket_dir = marker.read_text().splitlines()
        try:
            assert result.returncode == 143
            assert not Path(socket_dir).exists()
            with pytest.raises(ProcessLookupError):
                os.kill(int(pid), 0)
        finally:
            try:
                os.kill(int(pid), signal.SIGTERM)
            except ProcessLookupError:
                pass
