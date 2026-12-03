from pathlib import Path

import pytest
import yaml


@pytest.fixture
def project(tmp_path: Path):
    spec = {"openapi": "3.0.3", "paths": {"/items/{id}": {
        "parameters": [{"name": "id", "in": "path", "required": True,
                        "schema": {"type": "string"}}],
        "get": {"parameters": [{"name": "id", "in": "path", "required": True,
                                "schema": {"type": "integer", "format": "int32"}}]},
        "post": {},
    }}}
    (tmp_path / "spec.yaml").write_text(yaml.safe_dump(spec))
    config = {"target": {"openapi_file": "spec.yaml"},
              "subjects": {"alice": {"auth": {"type": "login"}},
                           "guest": {"auth": {"type": "none"}}},
              "operations": [{"path": "/items/{id}", "method": "GET", "enabled": True,
                              "resources": {"item": {"id": 7}}}],
              "policies": {"default": "deny", "allow": [{"subject": "alice",
                                                            "resources": ["item"]}]},
              "response_analysis": {"allow_statuses": [200], "deny_statuses": [401, 403, 404]}}
    return tmp_path / "config.yaml", config


def save_config(project):
    path, config = project
    path.write_text(yaml.safe_dump(config))
    return path
