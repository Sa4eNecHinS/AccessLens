import json
from pathlib import Path

from typer.testing import CliRunner

from api_access_tester.cli import app


def test_discover_writes_only_disabled_review_entries(tmp_path: Path):
    spec = {"openapi": "3.1.0", "paths": {
        "/items/{chatId}": {
            "parameters": [{"$ref": "#/components/parameters/Id"}],
            "get": {"operationId": "readItem"}, "post": {"security": []},
        },
        "/page/{segment}": {"get": {"parameters": [
            {"name": "segment", "in": "path", "required": True, "schema": {"type": "string"}}
        ]}},
        "/health": {"get": {}},
    }, "components": {"parameters": {"Id": {
        "name": "chatId", "in": "path", "required": True,
        "schema": {"type": "string", "format": "uuid"},
    }}}, "security": [{"bearer": []}]}
    (tmp_path / "spec.json").write_text(json.dumps(spec))
    config = tmp_path / "config.yaml"
    config.write_text("target:\n  openapi_file: spec.json\n")
    output = tmp_path / "review.yaml"
    runner = CliRunner()
    result = runner.invoke(app, ["discover", str(config), "--output", str(output)])
    assert result.exit_code == 0, result.output
    assert all(word in result.output for word in ("CANDIDATE", "UNCERTAIN", "NO_EVIDENCE"))
    assert "heuristic" in result.output and "explicitly enable" in result.output
    import yaml
    rows = yaml.safe_load(output.read_text())["operations"]
    assert [(r["path"], r["method"], r["enabled"]) for r in rows] == [
        ("/items/{chatId}", "GET", False), ("/items/{chatId}", "POST", False),
        ("/page/{segment}", "GET", False),
    ]
    before = output.read_bytes()
    assert runner.invoke(app, ["discover", str(config), "-o", str(output)]).exit_code == 2
    assert output.read_bytes() == before


def test_discovery_warning_is_separated_and_styled(tmp_path, monkeypatch):
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("NO_COLOR", raising=False)
    (tmp_path / "spec.yaml").write_text("openapi: 3.1.0\npaths: {/health: {get: {}}}\n")
    config = tmp_path / "config.yaml"
    config.write_text("target:\n  openapi_file: spec.yaml\n")
    command = ["discover", str(config), "-o", str(tmp_path / "review.yaml")]
    result = CliRunner().invoke(app, command, color=True)
    assert result.exit_code == 0, result.output
    assert "┘\n\n\x1b[1;33mWARNING\x1b[0m\n" in result.output
    assert "Discovery is heuristic.\nRelevant operations" in result.output
    assert "\nReview the template" in result.output
    assert "\n\nWrote " in result.output


def test_discovery_does_not_send_spec_control_characters_to_terminal(tmp_path, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    spec = {"openapi": "3.1.0", "paths": {"/items/{id}": {"get": {"parameters": [
        {"name": "id", "in": "path", "required": True, "schema": {"type": "\x1b[2J"}},
    ]}}}}
    (tmp_path / "spec.json").write_text(json.dumps(spec))
    config = tmp_path / "config.yaml"
    config.write_text("target:\n  openapi_file: spec.json\n")
    result = CliRunner().invoke(app, ["discover", str(config), "-o", str(tmp_path / "review.yaml")])
    assert result.exit_code == 0, result.output
    assert "\x1b" not in result.output and r"\x1b[2J" in result.output
