import json
import socket
from io import StringIO
from pathlib import Path

import pytest
import yaml
from fastapi import Request, Response
from rich.console import Console

from api_access_tester.analyzer import Evidence, analyze, load_evidence
from api_access_tester.config import load_review
from api_access_tester.generator import generate
from api_access_tester.io import InputError
from api_access_tester.openapi import parse_spec


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("the FastAPI demo must run without network or DNS")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


def test_local_demo_reports_both_scenarios(tmp_path: Path):
    from examples import local_demo

    display = StringIO()
    run_dir = local_demo.run_demo(tmp_path, Console(file=display, width=80))
    correct = json.loads((run_dir / "correct.json").read_text())
    incorrect = json.loads((run_dir / "incorrect.json").read_text())
    assert correct["summary"] == dict(PASS=6, FAIL=0, INCONCLUSIVE=0, ERROR=0)
    assert incorrect["summary"] == dict(PASS=5, FAIL=1, INCONCLUSIVE=0, ERROR=0)
    for scenario, report in (("correct", correct), ("incorrect", incorrect)):
        assert report["case_count"] == len(report["results"]) == 6
        assert report["case_count"] == sum(report["summary"].values())
        assert report["mode"] == "local_demo" and report["scenario"] == scenario
        assert report["source"] == "synthetic"
        assert report["authentication"] == {
            "anonymous": "not_required", "user_a": "verified", "user_b": "verified",
        }

    allowed = [row for row in incorrect["results"] if row["outcome"] == "FAIL"]
    assert [(r["case_id"], r["status"], r["classification"]) for r in allowed] == [
        ("user_a:doc_b", 200, "UNEXPECTED_ALLOW"),
    ]
    assert [r["status"] for r in correct["results"] if r["case_id"] == "user_a:doc_b"] == [403]
    text = display.getvalue()
    assert str(run_dir / "correct.json") in text
    assert str(run_dir / "incorrect.json") in text
    assert "no network connections" in text and "UNEXPECTED_ALLOW" in text


def test_real_app_status_changes_evidence_and_disables_dependent_verdict(monkeypatch):
    from examples import local_demo

    original = local_demo.create_app

    def app_with_unavailable_control(**kwargs):
        app = original(**kwargs)

        @app.middleware("http")
        async def unavailable_owner_read(request: Request, call_next):
            response = await call_next(request)
            if request.url.path == "/demo/documents/102" and response.status_code == 200:
                return Response(status_code=503)
            return response

        return app

    monkeypatch.setattr(local_demo, "create_app", app_with_unavailable_control)
    evidence = local_demo.collect_evidence()
    assert isinstance(evidence, Evidence)
    statuses = {(row.subject, row.resource): row.status for row in evidence.observations}
    assert statuses[("user_b", "doc_b")] == 503
    assert statuses[("user_a", "doc_b")] == 403
    review = load_review(local_demo.CONFIG)
    _, results = analyze(review, generate(review), evidence)
    dependent = next(result for result in results if result.case.case_id == "user_a:doc_b")
    assert dependent.outcome == "INCONCLUSIVE"
    assert "no successful positive control" in dependent.reason


def test_enabled_demo_operation_agrees_with_fastapi_openapi():
    from examples import local_demo

    review = load_review(local_demo.CONFIG)
    declared = parse_spec(local_demo.create_app().openapi())
    actual = {(op.path, op.method): op for op in declared.operations}
    for op in review.spec.operations:
        served = actual[(op.path, op.method)]
        assert served.path_parameters == op.path_parameters
        assert not served.blockers


def test_demo_config_cannot_relabel_a_fixed_document_request(tmp_path, monkeypatch):
    from examples import local_demo

    config = yaml.safe_load(local_demo.CONFIG.read_text())
    spec_name = config["target"]["openapi_file"]
    config["target"]["openapi_file"] = str(local_demo.CONFIG.with_name(spec_name))
    config["operations"][0]["resources"]["doc_b"]["document_id"] = 999
    edited = tmp_path / "edited.yaml"
    edited.write_text(yaml.safe_dump(config))
    monkeypatch.setattr(local_demo, "CONFIG", edited)
    output = tmp_path / "reports"
    with pytest.raises(InputError, match="fixed demo fixture"):
        local_demo.run_demo(output, Console(file=StringIO()))
    assert not output.exists()


def test_document_requires_login_and_isolates_sessions():
    from fastapi.testclient import TestClient

    from examples.local_demo import create_app

    app = create_app(passwords={"user_a": "synthetic-a", "user_b": "synthetic-b"})
    path = "/demo/documents/101"
    with TestClient(app) as a, TestClient(app) as b, TestClient(app) as guest:
        assert guest.get(path, headers={"X-Demo-User": "user_a"}).status_code == 401
        assert a.post("/demo/login", json={"user": "user_a", "password": "bad"}).status_code == 401
        assert a.get(path).status_code == 401
        for user, client in (("a", a), ("b", b)):
            login = {"user": f"user_{user}", "password": f"synthetic-{user}"}
            assert client.post("/demo/login", json=login).status_code == 204
        assert a.get(path).status_code == 200
        assert b.get(path).status_code == 403
        assert guest.get(path).status_code == 401
        assert a.get("/demo/documents/102").status_code == 403
        assert b.get("/demo/documents/102").status_code == 200


def test_policy_edit_changes_expectation_not_fixture(tmp_path):
    from examples import local_demo

    config = yaml.safe_load(local_demo.CONFIG.read_text())
    spec_name = config["target"]["openapi_file"]
    config["target"]["openapi_file"] = str(local_demo.CONFIG.with_name(spec_name))
    config["policies"]["allow"][0]["resources"].append("doc_b")
    edited = tmp_path / "policy.yaml"
    edited.write_text(yaml.safe_dump(config))
    folder, non_pass = local_demo.run_scenarios(edited, tmp_path, Console(file=StringIO()),
                                                ("correct",))
    assert non_pass
    rows = json.loads((folder / "correct.json").read_text())["results"]
    denied = next(row for row in rows if row["case_id"] == "user_a:doc_b")
    assert denied["status"] == 403 and denied["classification"] == "UNEXPECTED_DENY"


def test_failed_identity_verification_skips_reads(monkeypatch):
    from fastapi.testclient import TestClient

    from examples import local_demo

    original = TestClient.get
    reads = []

    def wrong_identity(self, path, **kwargs):
        response = original(self, path, **kwargs)
        if path == "/demo/me" and response.json() == {"user": "user_a"}:
            return original(self, "/demo/documents/101")  # 200, but not an identity.
        if path.startswith("/demo/documents/"):
            reads.append(path)
        return response

    monkeypatch.setattr(TestClient, "get", wrong_identity)
    evidence = local_demo.collect_evidence()
    assert evidence.authentication == {"user_a": "failed", "user_b": "verified"}
    assert len(reads) == 4
    assert all(row.subject != "user_a" for row in evidence.observations)


@pytest.mark.parametrize("scenario,code", [("correct", 0), ("incorrect", 1)])
def test_explicit_http_mode(tmp_path, monkeypatch, scenario, code):
    import sys

    from examples import local_demo

    monkeypatch.setattr(sys, "argv", ["demo", "--execute-http", scenario, "--config",
                                     str(local_demo.CONFIG), "--output-dir", str(tmp_path)])
    with pytest.raises(SystemExit) as result:
        local_demo.main()
    assert result.value.code == code
    report, = tmp_path.glob("run-*/*.json")
    text = report.read_text()
    assert report.stem == scenario
    assert json.loads(text)["summary"]["FAIL"] == code
    evidence_path = report.with_suffix(".observations.yaml")
    review = load_review(local_demo.CONFIG)
    _, replay = analyze(review, generate(review), load_evidence(evidence_path))
    assert [r.outcome for r in replay] == [r["outcome"] for r in json.loads(text)["results"]]
    for word in ("demo_session", "password", "/101", "Synthetic document"):
        assert word not in text and word not in evidence_path.read_text()


def test_document_timeout_is_an_error_not_an_access_verdict(monkeypatch):
    import httpx
    from fastapi.testclient import TestClient

    from examples import local_demo

    original = TestClient.get

    def timeout(self, path, **kwargs):
        if path.endswith("/101"):
            raise httpx.ReadTimeout("sensitive marker")
        return original(self, path, **kwargs)

    monkeypatch.setattr(TestClient, "get", timeout)
    evidence = local_demo.collect_evidence()
    assert "sensitive marker" not in evidence.model_dump_json()
    review = load_review(local_demo.CONFIG)
    _, rows = analyze(review, generate(review), evidence)
    assert all(r.outcome == ("ERROR" if r.case.resource == "doc_a" else "PASS") for r in rows)
