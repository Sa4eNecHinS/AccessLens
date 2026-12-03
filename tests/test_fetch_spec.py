import json
import socket
from pathlib import Path

import httpx
import pytest
import yaml
from typer.testing import CliRunner

from api_access_tester.cli import app
from api_access_tester.io import MAX_BYTES

URL = "https://specs.example.invalid/openapi.yaml"
SPEC = b"""openapi: 3.1.0
servers: [{url: 'https://not-a-target.example.invalid'}]
paths:
  /items/{item_id}:
    get:
      parameters:
        - {name: item_id, in: path, required: true, schema: {type: integer}}
"""


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("test tried to contact a real host")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


def mock_client(monkeypatch, handler):
    client_type = httpx.Client

    def client(**kwargs):
        assert kwargs["trust_env"] is False
        return client_type(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "Client", client)


def fetch(tmp_path: Path, url: str | None = URL):
    source = tmp_path / "source.yaml"
    target = {"openapi_url": url} if url is not None else {"openapi_file": "missing.yaml"}
    source.write_text(yaml.safe_dump({"target": target}))
    snapshot = tmp_path / "snapshot.yaml"
    result = CliRunner().invoke(app, ["fetch-spec", str(source), "-o", str(snapshot)])
    return result, snapshot


@pytest.mark.parametrize("url", [URL, URL.replace("https://", "http://")])
@pytest.mark.parametrize("payload", [SPEC, json.dumps(yaml.safe_load(SPEC)).encode()])
def test_fetch_writes_a_snapshot_usable_by_offline_discovery(tmp_path, monkeypatch, url, payload):
    requested = []

    def handler(request):
        requested.append((request.method, str(request.url)))
        assert not {"authorization", "cookie", "proxy-authorization"} & request.headers.keys()
        return httpx.Response(200, stream=httpx.ByteStream(payload))

    mock_client(monkeypatch, handler)
    result, snapshot = fetch(tmp_path, url)
    assert result.exit_code == 0, result.output
    assert snapshot.read_bytes() == payload
    offline = tmp_path / "offline.yaml"
    offline.write_text("target:\n  openapi_file: snapshot.yaml\n")
    review = tmp_path / "review.yaml"
    discovered = CliRunner().invoke(app, ["discover", str(offline), "-o", str(review)])
    assert discovered.exit_code == 0, discovered.output
    assert yaml.safe_load(review.read_text())["operations"] == [
        {"path": "/items/{item_id}", "method": "GET", "enabled": False, "resources": {}}
    ]
    assert requested == [("GET", url)]


@pytest.mark.parametrize("url", [
    "file:///openapi.yaml", "https:///no-host", "https://user:secret@example.invalid/openapi",
    "https://specs.example.invalid:99999/openapi.yaml", "https://specs.example.invalid:0/",
    URL + "?secret=hidden", URL + "#fragment", URL + "\t", None,
])
def test_fetch_rejects_bad_urls_without_connecting(tmp_path, url):
    result, snapshot = fetch(tmp_path, url)
    assert result.exit_code == 2, result.output
    assert "target.openapi_url" in result.output
    assert "user:secret" not in result.output and "hidden" not in result.output
    assert not snapshot.exists()


@pytest.mark.parametrize(("status", "headers", "content", "message"), [
    (302, {"Location": "https://elsewhere.example.invalid/"}, b"", "HTTP 302"),
    (503, {}, b"ignore this body", "HTTP 503"),
    (200, {}, b"not an OpenAPI document", "expected a mapping"),
    (200, {}, b"x" * (MAX_BYTES + 1), "exceeds the 2 MiB limit"),
    (200, {"Content-Encoding": "gzip"}, b"", "compressed"),
])
def test_fetch_rejects_unusable_responses_without_writing(
    tmp_path, monkeypatch, status, headers, content, message,
):
    def handler(request):
        assert str(request.url) == URL
        return httpx.Response(status, headers=headers, stream=httpx.ByteStream(content))

    mock_client(monkeypatch, handler)
    result, snapshot = fetch(tmp_path)
    assert result.exit_code == 2, result.output
    assert message in result.output
    assert "ignore this body" not in result.output
    assert not snapshot.exists()


@pytest.mark.parametrize(("error", "message"), [
    (httpx.ReadTimeout, "timed out"), (httpx.ConnectError, "could not retrieve"),
])
def test_fetch_reports_transport_errors_without_echoing_details(
    tmp_path, monkeypatch, error, message,
):
    def handler(request):
        raise error("sensitive upstream message", request=request)

    mock_client(monkeypatch, handler)
    result, snapshot = fetch(tmp_path)
    assert result.exit_code == 2, result.output
    assert message in result.output and "sensitive upstream message" not in result.output
    assert not snapshot.exists()


def test_fetch_refuses_existing_snapshot_before_download(tmp_path):
    original = tmp_path / "snapshot.yaml"
    original.write_text("keep this")
    result, snapshot = fetch(tmp_path)
    assert result.exit_code == 2, result.output
    assert "output already exists" in result.output
    assert snapshot.read_text() == "keep this"
