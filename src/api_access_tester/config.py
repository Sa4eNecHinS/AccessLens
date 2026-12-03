"""Validate local policy input and its consistency with OpenAPI."""

import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError

from .io import InputError, load_mapping
from .models import Config, Decision, Scalar, StrictModel
from .openapi import Parameter, Spec, load_spec

ENV = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
SAFE_LOCATION = re.compile(r"[A-Za-z0-9_.-]{1,64}")


@dataclass(frozen=True)
class Review:
    config: Config
    spec: Spec
    resources: dict[str, tuple[str, str]]
    policies: dict[tuple[str, str], Decision]
    enabled_count: int


def local_spec_path(config: Path, target) -> Path:
    if not isinstance(target, dict) or set(target) != {"openapi_file"}:
        raise InputError("target must specify only openapi_file; network targets are unsupported")
    value = target["openapi_file"]
    if isinstance(value, str):
        value = environment(value)
    if (not isinstance(value, str) or not value.strip() or "://" in value
            or "\x00" in value or value.startswith(("//", "\\"))):
        raise InputError("target.openapi_file must name a local file")
    return config.absolute().parent / value


def environment(value: str) -> str:
    match = ENV.fullmatch(value)
    if match:
        name = match[1]
        if not (resolved := os.environ.get(name)):
            raise InputError(f"environment variable {name} is not set or empty")
        return resolved
    if "${" in value:
        raise InputError("environment references must be a complete ${NAME} scalar")
    return value


def parse(model: type[StrictModel], values: dict, label: str):
    try:
        return model.model_validate(values)
    except ValidationError as exc:
        issues = []
        for item in exc.errors(include_url=False, include_context=False, include_input=False)[:8]:
            indices = item["loc"]
            if item["type"] == "extra_forbidden":
                indices = (*indices[:-1], "unexpected-field")
            where = ".".join(str(i) if SAFE_LOCATION.fullmatch(str(i)) else "<key>"
                             for i in indices) or "root"
            issues.append(f"{where}: {item['msg']} ({item['type']})")
        raise InputError(f"{label}: " + "; ".join(issues)) from None


def validate_scalar(raw: Scalar, param: Parameter, resource: str) -> None:
    value = raw
    kind, fmt = param.type, param.format
    expected = fmt or kind
    if isinstance(raw, str):
        value = environment(raw)
        if ENV.fullmatch(raw):
            try:
                if kind == "integer" and re.fullmatch(r"[+-]?\d+", value, re.ASCII):
                    value = int(value)
                elif kind == "number" and re.fullmatch(
                    r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", value, re.ASCII
                ):
                    value = float(value)
                elif kind == "boolean" and value in {"true", "false"}:
                    value = value == "true"
            except ValueError:
                pass
    valid = False
    if kind == "integer" and type(value) is int:
        bits = {"int32": 32, "int64": 64}.get(fmt)
        valid = bits is None or -(1 << (bits - 1)) <= value < (1 << (bits - 1))
    elif kind == "number" and type(value) in {int, float}:
        try:
            valid = math.isfinite(value)
        except OverflowError:
            pass
    elif kind == "boolean":
        valid = type(value) is bool
    elif kind == "string" and isinstance(value, str):
        valid = bool(value.strip()) and value.isprintable()
        if fmt == "uuid" and valid:
            try:
                valid = str(UUID(value)) == value.lower()
            except ValueError:
                valid = False
    if not valid:
        raise InputError(f"resource {resource}, parameter {param.name}: expected {expected}")


def load_review(path: Path) -> Review:
    values = load_mapping(path, "configuration")
    spec_path = local_spec_path(path, values.get("target"))
    config = parse(Config, values, "configuration")
    spec = load_spec(spec_path)
    declared = {(op.path, op.method): op for op in spec.operations}
    enabled = set()
    resources = {}
    for configured in config.operations:
        if not configured.enabled:
            continue
        key = (configured.path, configured.method)
        if configured.method != "GET":
            raise InputError("only GET operations can be enabled for review")
        if key in enabled:
            raise InputError("duplicate enabled operation")
        enabled.add(key)
        op = declared.get(key)
        if op is None:
            raise InputError("enabled operation not declared in OpenAPI")
        if op.blockers:
            raise InputError(f"{op.method} {op.path}: " + "; ".join(op.blockers))
        if not configured.resources:
            raise InputError(f"{op.method} {op.path} has no resources")
        params = {p.name: p for p in op.path_parameters}
        for alias, values in configured.resources.items():
            if alias in resources:
                raise InputError(f"duplicate enabled resource alias: {alias}")
            if values.keys() != params.keys():
                raise InputError(f"resource {alias}: values must match declared path parameters")
            for name, value in values.items():
                validate_scalar(value, params[name], alias)
            resources[alias] = key
    if enabled and not config.subjects:
        raise InputError("enabled operations require at least one subject")
    policies = {}
    for decision, rules in (("ALLOW", config.policies.allow), ("DENY", config.policies.deny)):
        for rule in rules:
            if rule.subject not in config.subjects:
                raise InputError(f"unknown subject in policy: {rule.subject}")
            for alias in rule.resources:
                if alias not in resources:
                    raise InputError(f"unknown resource in policy: {alias}")
                pair = rule.subject, alias
                if pair in policies:
                    raise InputError(f"duplicate/conflicting policy for {rule.subject} / {alias}")
                policies[pair] = decision
    return Review(config, spec, resources, policies, len(enabled))
