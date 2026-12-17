"""Thin HTTPX client for the two endpoints of the private auth fixture."""

from pathlib import Path

import httpx

from api_access_tester.io import InputError


class AuthenticationManager:
    def __init__(self, socket_path: Path) -> None:
        self.socket_path = socket_path

    def session(self) -> httpx.Client:
        return httpx.Client(
            transport=httpx.HTTPTransport(uds=str(self.socket_path), trust_env=False),
            base_url="http://localhost", timeout=1.0, trust_env=False, follow_redirects=False,
        )

    @staticmethod
    def sign_in(client: httpx.Client, user: str, password: str) -> int:
        try:
            response = client.post("/demo/login", json={"user": user, "password": password})
        except httpx.RequestError:
            raise InputError("authentication fixture is not reachable") from None
        return response.status_code

    @staticmethod
    def verify(client: httpx.Client, expected_user: str | None = None) -> tuple[int, bool]:
        try:
            response = client.get("/demo/me")
        except httpx.RequestError:
            raise InputError("authentication fixture is not reachable") from None
        try:
            verified = expected_user is not None and response.status_code == 200 and (
                response.json() == {"user": expected_user}
            )
        except ValueError:
            verified = False
        return response.status_code, verified