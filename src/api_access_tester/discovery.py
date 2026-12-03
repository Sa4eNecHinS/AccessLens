"""Deterministic path-only review hints, never authorization conclusions."""

import os
import re
from dataclasses import dataclass
from pathlib import Path

from .openapi import PLACEHOLDER, Operation, Spec

DISCOVERY_WARNING = (
    "Discovery is heuristic.\n"
    "Relevant operations may be missed or classified incorrectly.\n"
    "Review the template and explicitly enable applicable operations.\n"
    "NO_EVIDENCE is not a safety conclusion."
)


@dataclass(frozen=True)
class Finding:
    operation: Operation
    classification: str
    reasons: tuple[str, ...]


def discover(spec: Spec) -> tuple[Finding, ...]:
    findings = []
    for op in spec.operations:
        params = op.path_parameters
        has_path = bool(params or PLACEHOLDER.search(op.path))
        reasons = ["path parameter present" if has_path else "no path parameter"]
        if not params and has_path:
            reasons.append("path parameter metadata is missing")
        signal = False
        for param in params:
            is_id = re.search(r"(?:^id$|[_-]id$|(?<=[a-z0-9])Id$|Identifier$)", param.name)
            if is_id:
                reasons.append(f"identifier-like name: {param.name}")
            if param.format == "uuid":
                reasons.append(f"UUID format: {param.name}")
            if param.type:
                reasons.append(f"{param.name} type: {param.type}")
            signal |= param.format == "uuid" or (
                bool(is_id) and param.type in {"integer", "number", "string"}
            )
        if op.security and all(op.security):
            reasons.append("authentication declared (supporting signal only)")
        elif any(op.security):
            reasons.append("optional authentication declared (supporting signal only)")
        reasons.extend(op.blockers)
        state = "CANDIDATE" if signal else "UNCERTAIN" if has_path else "NO_EVIDENCE"
        findings.append(Finding(op, state, tuple(reasons)))
    return tuple(findings)


def template(spec_path: Path, output: Path, findings: tuple[Finding, ...]) -> dict:
    return {
        "target": {"openapi_file": os.path.relpath(spec_path, output.parent.resolve())},
        "subjects": {},
        "operations": [
            {
                "path": f.operation.path,
                "method": f.operation.method,
                "enabled": False,
                "resources": {},
            }
            for f in findings
            if f.classification != "NO_EVIDENCE"
        ],
        "policies": {"default": None, "allow": [], "deny": []},
        "response_analysis": {"allow_statuses": [200, 206], "deny_statuses": [401, 403, 404]},
    }
