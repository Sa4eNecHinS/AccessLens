"""Run the authentication fixture and verify it over private Unix HTTP."""

import argparse
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from api_access_tester.io import InputError, write_new
from api_access_tester.report import to_json

from .auth_manager import AuthenticationManager
from .auth_server import SESSION_COOKIE, USERS


def wait_for_service(process: subprocess.Popen, manager: AuthenticationManager) -> None:
    deadline = monotonic() + 8.0
    with manager.session() as client:
        while process.poll() is None and monotonic() < deadline:
            try:
                status, _ = manager.verify(client)
            except InputError:
                sleep(0.05)
                continue
            if status == 401:
                return
            raise InputError(f"authentication fixture readiness: expected 401, got {status}")
    raise InputError("Uvicorn authentication fixture did not become ready")


def collect_auth(
    server_pid: int, manager: AuthenticationManager, passwords: dict[str, str],
) -> dict:
    with ExitStack() as stack:
        anon = stack.enter_context(manager.session())
        invalid_status = manager.sign_in(anon, USERS[0], secrets.token_urlsafe(32))
        clients = {user: stack.enter_context(manager.session()) for user in USERS}
        statuses = {
            user: manager.sign_in(client, user, passwords[user]) for user, client in clients.items()
        }
        users = {}
        cookies = set()
        for user, client in clients.items():
            status, verified = manager.verify(client, user)
            cookies.add(client.cookies.get(SESSION_COOKIE))
            users[user] = {
                "login_status": statuses[user], "me_status": status, "identity_verified": verified,
            }
        anonymous_status, _ = manager.verify(anon)
        separate = len(cookies) == len(USERS) and None not in cookies and not anon.cookies
    return {
        "mode": "local_auth_demo", "transport": "unix_http", "server_pid": server_pid,
        "client_pid": os.getpid(), "anonymous_status": anonymous_status,
        "invalid_credentials_status": invalid_status, "users": users, "separate_cookies": separate,
    }


def run_demo(output: Path) -> dict:
    if output.exists() or output.is_symlink():
        raise InputError("output already exists; choose a different --output")
    if not hasattr(socket, "AF_UNIX") or os.name != "posix":
        raise InputError("the authentication demo requires POSIX Unix domain sockets")
    passwords = {user: secrets.token_urlsafe(32) for user in USERS}
    with TemporaryDirectory(prefix="acl-auth-") as temp_dir:
        socket_path = Path(temp_dir) / "auth.sock"
        manager = AuthenticationManager(socket_path)
        with subprocess.Popen(
            [sys.executable, "-m", "examples.auth_server", str(socket_path)],
            stdin=subprocess.PIPE, text=True,
        ) as process:
            try:
                assert process.stdin is not None
                with process.stdin as stdin:
                    json.dump(passwords, stdin)
                wait_for_service(process, manager)
                report = collect_auth(process.pid, manager, passwords)
            except BrokenPipeError:
                raise InputError("Uvicorn authentication fixture exited during startup") from None
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
    output.parent.mkdir(parents=True, exist_ok=True)
    write_new(output, to_json(report))
    return report


def terminate(signum: int, _frame) -> None:
    raise SystemExit(128 + signum)


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify synthetic cookie sessions via Unix HTTP.")
    parser.add_argument("--output", type=Path, default=Path("reports/auth-demo.json"))
    args = parser.parse_args()
    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        report = run_demo(args.output)
    except (InputError, OSError) as exc:
        parser.exit(2, f"Error: {exc}\n")
    finally:
        signal.signal(signal.SIGTERM, previous)
    print(to_json(report), end="")
    print(f"JSON: {args.output}")
    if (report["anonymous_status"] != 401 or report["invalid_credentials_status"] != 401
            or not report["separate_cookies"] or not all(
                row["identity_verified"] and row["login_status"] == 204
                for row in report["users"].values()
            )):
        raise SystemExit(1)


if __name__ == "__main__":
    main()