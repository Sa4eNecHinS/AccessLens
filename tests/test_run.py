import json
import socket
from pathlib import Path

import pytest
import yaml
from tests_support import save_config
from typer.testing import CliRunner

from api_access_tester.cli import app

pytestmark = pytest.mark.usefixtures("block_network")


@pytest.fixture
def block_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("offline review must not open sockets")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


def run_review(project, observations):
    config = save_config(project)
    evidence = config.with_name("evidence.yaml")
    evidence.write_text(yaml.safe_dump(observations))
    output = config.with_name("report.json")
    args = ["run", str(config), "--observations", str(evidence), "-o", str(output)]
    cli = CliRunner().invoke(app, args)
    report = json.loads(output.read_text()) if output.exists() else None
    return cli, report


def evidence(alice=200, guest=403, auth="verified"):
    return {"source": "synthetic", "authentication": {"alice": auth}, "observations": [
        {"subject": "alice", "resource": "item", **(
            {"status": alice} if isinstance(alice, int) else {"error": alice})},
        {"subject": "guest", "resource": "item", "status": guest},
    ]}


@pytest.mark.parametrize(("guest", "exit_code", "outcome", "classification"), [
    (403, 0, "PASS", None),
    (401, 0, "PASS", None),
    (200, 1, "FAIL", "UNEXPECTED_ALLOW"),
    (503, 1, "INCONCLUSIVE", None),
    (302, 1, "INCONCLUSIVE", None),
])
def test_reports_observed_response_and_labels_synthetic_data(
    project, guest, exit_code, outcome, classification,
):
    cli, report = run_review(project, evidence(guest=guest))
    assert cli.exit_code == exit_code, cli.output
    assert "synthetic" in cli.output and "no HTTP requests" in cli.output
    assert report["source"] == "synthetic"
    assert report["case_count"] == 2
    assert report["analysis_seconds"] >= 0
    assert report["results"][0]["case_id"] == "alice:item"
    assert report["results"][0]["outcome"] == "PASS"
    denied = report["results"][1]
    assert denied["case_id"] == "guest:item"
    assert denied["status"] == guest
    assert denied["outcome"] == outcome
    assert denied["classification"] == classification
    if classification:
        assert "potential" in denied["reason"].lower()
        assert classification in cli.output


@pytest.mark.parametrize(("alice", "guest", "auth", "owner_result"), [
    (404, 403, "verified", "INCONCLUSIVE"),
    (401, 403, "verified", "INCONCLUSIVE"),
    (403, 200, "verified", "INCONCLUSIVE"),
    ("timeout", 403, "verified", "ERROR"),
    ("network_error", 403, "verified", "ERROR"),
    (200, 403, "failed", "INCONCLUSIVE"),
    (200, 403, "not_checked", "INCONCLUSIVE"),
])
def test_failed_positive_control_blocks_negative_verdict(project, alice, guest, auth, owner_result):
    cli, report = run_review(project, evidence(alice, guest, auth))
    assert cli.exit_code == 1, cli.output
    owner, denied = report["results"]
    assert owner["outcome"] == owner_result
    assert denied["outcome"] == "INCONCLUSIVE" and "positive control" in denied["reason"]
    if alice == 401:
        assert "authentication" in owner["reason"] and owner["actual"] is None
    if auth != "verified":
        assert "authentication" in owner["reason"] and owner["status"] is None


def test_other_successful_allow_control_can_support_unexpected_deny(project):
    config = project[1]
    config["policies"]["allow"].append({"subject": "guest", "resources": ["item"]})
    cli, report = run_review(project, evidence(alice=403, guest=200))
    assert cli.exit_code == 1, cli.output
    owner, guest = report["results"]
    assert owner["outcome"] == "FAIL" and owner["classification"] == "UNEXPECTED_DENY"
    assert guest["outcome"] == "PASS"


def test_default_deny_is_not_implicit(project):
    config = project[1]
    del config["policies"]["default"]
    observations = evidence()
    observations["observations"].pop()
    cli, report = run_review(project, observations)
    assert cli.exit_code == 0, cli.output
    assert report["case_count"] == 1
    assert report["results"][0]["expected"] == "ALLOW"


def test_missing_observation_is_not_a_pass(project):
    observations = evidence()
    observations["observations"].pop()
    observations["source"] = "recorded"
    cli, report = run_review(project, observations)
    assert cli.exit_code == 1, cli.output
    assert report["source"] == "recorded"
    assert report["results"][1]["outcome"] == "INCONCLUSIVE"
    assert "no observation" in report["results"][1]["reason"]


@pytest.mark.parametrize(("field", "value", "message"), [
    ("subject", "stranger", "outside the policy matrix"),
    ("status", 3020, "less than or equal to 599"),
    ("body", "sensitive marker", "extra_forbidden"),
    ("error", "timeout", "exactly one"),
])
def test_invalid_evidence_never_generates_a_report(project, field, value, message):
    observations = evidence()
    observations["observations"][0][field] = value
    cli, report = run_review(project, observations)
    assert cli.exit_code == 2, cli.output
    assert message in cli.output and "sensitive marker" not in cli.output
    assert report is None


def test_run_refuses_to_report_when_none_enabled(project):
    project[1]["operations"][0]["enabled"] = False
    project[1]["policies"]["allow"].clear()
    cli, report = run_review(project, evidence())
    assert cli.exit_code == 2 and "no operations are enabled" in cli.output
    assert report is None


def test_review_template_to_report_workflow(tmp_path):
    examples = Path(__file__).resolve().parents[1] / "examples"
    runner = CliRunner()
    review = tmp_path / "review.yaml"
    discover = runner.invoke(app, ["discover", str(examples / "config.example.yaml"),
                                   "--output", str(review)])
    assert discover.exit_code == 0, discover.output
    data = yaml.safe_load(review.read_text())
    assert all(not row["enabled"] for row in data["operations"])
    assert runner.invoke(app, ["validate", str(review)]).exit_code == 0
    sample = yaml.safe_load((examples / "config.example.yaml").read_text())
    for key in ("subjects", "policies"):
        data[key] = sample[key]
    selected = next(row for row in data["operations"]
                    if row["path"] == "/documents/{document_id}" and row["method"] == "GET")
    selected.update(enabled=True, resources=sample["operations"][0]["resources"])
    review.write_text(yaml.safe_dump(data))
    output = tmp_path / "result.json"
    cli = runner.invoke(app, ["run", str(review), "--observations",
                              str(examples / "observations.unexpected.yaml"), "-o", str(output)])
    assert cli.exit_code == 1, cli.output
    report = json.loads(output.read_text())
    assert report["case_count"] == sum(report["summary"].values()) == 6
    assert report["summary"] == {"PASS": 5, "FAIL": 1, "INCONCLUSIVE": 0, "ERROR": 0}
