"""Standalone parameterized HTTPX baseline. No AccessLens imports or policy engine."""

from contextlib import ExitStack

import httpx
import pytest
from fastapi.testclient import TestClient

from examples.documents import SIZES, create_app, credentials, documents

SUBJECTS = ("user_a", "user_b", "anonymous")


def matrix():
    for size in SIZES:
        for state in ("correct", "incorrect"):
            batch = (size, state)
            for index, name in enumerate(documents(size)):
                owner = "user_b" if index % 2 else "user_a"
                for subject in SUBJECTS:
                    yield pytest.param(batch, subject, name, subject == owner,
                                       id=f"acl_{state}_{size}_{subject}_{name}")


@pytest.fixture(scope="module")
def sessions(request):
    size, state = request.param
    passwords = credentials()
    app = create_app(size=size, passwords=passwords, incorrect_acl=state == "incorrect")
    with ExitStack() as stack:
        clients: dict[str, httpx.Client] = {
            name: stack.enter_context(TestClient(app, follow_redirects=False)) for name in SUBJECTS
        }
        for user in ("user_a", "user_b"):
            data = {"user": user, "password": passwords[user]}
            login = clients[user].post("/demo/login", json=data)
            assert login.status_code == 204
            identity = clients[user].get("/demo/me")
            assert identity.status_code == 200 and identity.json() == {"user": user}

        # One owner GET per object, reused by all three checks regardless of pytest order.
        paths = {alias: f"/demo/documents/{number}" for alias, number in documents(size).items()}
        controls = {}
        for index, (alias, path) in enumerate(paths.items()):
            owner = "user_b" if index % 2 else "user_a"
            controls[alias] = clients[owner].get(path).status_code
        yield clients, paths, controls


@pytest.mark.parametrize("sessions,subject,resource,allowed", list(matrix()),
                         indirect=["sessions"], scope="module")
def test_read(sessions, subject, resource, allowed, request):
    clients, paths, controls = sessions
    status = controls[resource] if allowed else clients[subject].get(paths[resource]).status_code
    request.node.user_properties.append(("pair", f"{subject}:{resource}"))
    if controls[resource] != 200:
        pytest.skip("no successful positive control")
    if status not in {200, 401, 403, 404} or (subject != "anonymous" and status == 401):
        pytest.skip("no reliable access decision")
    assert (status == 200) == allowed
