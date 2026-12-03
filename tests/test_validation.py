import pytest
from tests_support import save_config
from typer.testing import CliRunner

from api_access_tester.cli import app


def invoke(project, command="validate"):
    return CliRunner().invoke(app, [command, str(save_config(project))])


def test_validate_resolves_typed_environment_id(project, monkeypatch):
    project[1]["operations"][0]["resources"]["item"]["id"] = "${FIXTURE_ID}"
    monkeypatch.setenv("FIXTURE_ID", "42")
    result = invoke(project)
    assert result.exit_code == 0, result.output
    assert "1 enabled" in result.output


def test_validation_rejects_missing_environment_without_value(project, monkeypatch):
    project[1]["operations"][0]["resources"]["item"]["id"] = "${FIXTURE_ID}"
    monkeypatch.delenv("FIXTURE_ID", raising=False)
    result = invoke(project)
    assert result.exit_code == 2 and "FIXTURE_ID is not set" in result.output


@pytest.mark.parametrize(("field", "value", "message"), [
    ("method", "POST", "only GET"),
    ("path", "/missing/{id}", "not declared"),
    ("resources", {"item": {"id": True}}, "expected int32"),
    ("resources", {"item": {"id": 1 << 31}}, "expected int32"),
    ("resources", {"item": {"unrelated": 1}}, "path parameters"),
    ("resources", {}, "has no resources"),
])
def test_validation_rejects_invalid_enabled_operations(project, field, value, message):
    project[1]["operations"][0][field] = value
    result = invoke(project)
    assert result.exit_code == 2 and message in result.output


def test_disabled_operations_do_not_resolve_resources(project):
    project[1]["operations"].append({"path": "/unlisted/{id}", "method": "POST",
                                     "enabled": False,
                                     "resources": {"item": {"id": "${NOT_NEEDED}"}}})
    result = invoke(project)
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize(("field", "value", "message"), [
    ("subject", "unknown", "unknown subject"),
    ("resources", ["unknown"], "unknown resource"),
])
def test_validation_rejects_invalid_policy_references(project, field, value, message):
    project[1]["policies"]["allow"][0][field] = value
    result = invoke(project)
    assert result.exit_code == 2 and message in result.output


def test_validation_rejects_conflicting_status_categories(project):
    project[1]["response_analysis"]["deny_statuses"] = [200]
    result = invoke(project)
    assert result.exit_code == 2 and "disjoint" in result.output


def test_validation_rejects_network_target(project):
    project[1]["target"]["openapi_url"] = "https://example.invalid/openapi.json"
    result = invoke(project)
    assert result.exit_code == 2 and "network targets are unsupported" in result.output


def test_validation_never_echoes_credentials(project):
    project[1]["subjects"]["alice"]["auth"]["credentials"] = {"example": "do-not-echo-this"}
    result = invoke(project)
    assert result.exit_code == 2
    assert "extra_forbidden" in result.output and "do-not-echo-this" not in result.output