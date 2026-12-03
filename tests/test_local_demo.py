import json
import socket
from io import StringIO
from pathlib import Path

import pytest
import yaml
from fastapi import Request, Response
from rich.console import Console

from api_access_tester.analyzer import Evidence, analyze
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

    def app_with_unavailable_control(*, incorrect_acl):
        app = original(incorrect_acl=incorrect_acl)

        @app.middleware("http")
        async def unavailable_owner_read(request: Request, call_next):
            if (request.url.path == "/demo/documents/102"
                    and request.headers.get("X-Demo-User") == "user_b"):
                return Response(status_code=503)
            return await call_next(request)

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
