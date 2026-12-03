"""Extract operation metadata from local OpenAPI 3.0/3.1 documents."""

import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from .io import InputError, load_mapping

METHODS = frozenset("get put post delete options head patch trace".split())
PLACEHOLDER = re.compile(r"\{([^/{}]+)\}")
PRIMITIVES = {"integer", "number", "string", "boolean"}
FORMATS = {"integer": {"int32", "int64"}, "number": {"float", "double"}, "string": {"uuid"}}


@dataclass(frozen=True)
class Parameter:
    name: str
    location: str
    required: bool
    type: str | None
    format: str | None
    blockers: tuple[str, ...]


@dataclass(frozen=True)
class Operation:
    path: str
    method: str
    operation_id: str | None
    parameters: tuple[Parameter, ...]
    security: tuple[dict[str, tuple[str, ...]], ...]
    blockers: tuple[str, ...]

    @property
    def path_parameters(self) -> tuple[Parameter, ...]:
        return tuple(p for p in self.parameters if p.location == "path")


@dataclass(frozen=True)
class Spec:
    operations: tuple[Operation, ...]
    warnings: tuple[str, ...]


def mapping(value, label: str) -> dict:
    if not isinstance(value, dict):
        raise InputError(f"OpenAPI {label}: expected an object")
    return value


def security(value) -> tuple[dict[str, tuple[str, ...]], ...]:
    if not isinstance(value, list):
        raise InputError("OpenAPI security: expected a list of requirements")
    result = []
    for requirement in value:
        entry = mapping(requirement, "security requirement")
        if any(not isinstance(key, str) or not isinstance(scopes, list)
               or any(not isinstance(scope, str) for scope in scopes)
               for key, scopes in entry.items()):
            raise InputError("OpenAPI security: invalid scheme or scope list")
        result.append({key: tuple(scopes) for key, scopes in entry.items()})
    return tuple(result)


def resolve_parameter(document: dict, value) -> dict:
    seen = set()
    entry = mapping(value, "parameter")
    while "$ref" in entry:
        ref = entry["$ref"]
        if not isinstance(ref, str) or not ref.startswith("#/components/parameters/"):
            raise InputError("OpenAPI: only local components/parameters references are supported")
        if set(entry) - {"$ref", "summary", "description"}:
            raise InputError("OpenAPI: unsupported parameter reference siblings")
        if ref in seen:
            raise InputError("OpenAPI: cyclic parameter reference")
        seen.add(ref)
        entry = document
        for token in unquote(ref[2:]).split("/"):
            key = token.replace("~1", "/").replace("~0", "~")
            if not isinstance(entry, dict) or key not in entry:
                raise InputError("OpenAPI: unresolved local parameter reference")
            entry = entry[key]
        entry = mapping(entry, "referenced parameter")
    return entry


def parameters(document: dict, value) -> dict[tuple[str, str], Parameter]:
    if not isinstance(value, list):
        raise InputError("OpenAPI parameters: expected a list")
    result = {}
    for item in value:
        entry = resolve_parameter(document, item)
        name, location = entry.get("name"), entry.get("in")
        required = entry.get("required", False)
        if (not isinstance(name, str) or not name or not isinstance(location, str)
                or location not in {"path", "query", "header", "cookie"}
                or type(required) is not bool):
            raise InputError("OpenAPI: invalid parameter name, location or required flag")
        if (location, name) in result:
            raise InputError("OpenAPI: duplicate parameter name and location")
        schema = mapping(entry.get("schema", {}), "parameter schema")
        kind, fmt = schema.get("type"), schema.get("format")
        blockers = []
        if location == "path":
            if not required:
                blockers.append(f"path parameter {name} must be required")
            if not isinstance(kind, str) or kind not in PRIMITIVES:
                blockers.append(f"path parameter {name} has an unsupported schema type")
            if fmt is not None and (not isinstance(fmt, str) or not isinstance(kind, str)
                                    or fmt not in FORMATS.get(kind, set())):
                blockers.append(f"path parameter {name} has an unsupported format")
            if entry.get("style", "simple") != "simple" or "content" in entry:
                blockers.append(f"path parameter {name} has unsupported serialization")
            info = {"type", "format", "title", "description", "example", "examples", "default",
                    "deprecated", "readOnly", "writeOnly", "nullable"}
            if set(schema) - info:
                blockers.append(f"path parameter {name} has unsupported schema keywords")
        result[(location, name)] = Parameter(
            name, location, required, kind if isinstance(kind, str) else None,
            fmt if isinstance(fmt, str) else None, tuple(blockers),
        )
    return result


def load_spec(path: Path) -> Spec:
    return parse_spec(load_mapping(path, "OpenAPI"))


def parse_spec(document: dict) -> Spec:
    version = document.get("openapi")
    if not isinstance(version, str) or not re.fullmatch(r"3\.[01]\.\d+", version):
        raise InputError("only OpenAPI 3.0.x and 3.1.x are supported")
    paths = mapping(document.get("paths"), "paths")
    inherited = security(document.get("security", []))
    findings = []
    warnings = set()
    if "webhooks" in document:
        warnings.add("OpenAPI webhooks are not analyzed")
    if "servers" in document:
        warnings.add("OpenAPI servers are ignored; no network target is selected")
    for route, raw in paths.items():
        if isinstance(route, str) and route.startswith("x-"):
            continue
        if (not isinstance(route, str) or not route.startswith("/") or route.startswith("//")
                or any(c in "?#\\" or c.isspace() or not c.isprintable() for c in route)):
            raise InputError("OpenAPI: invalid relative path template")
        names = PLACEHOLDER.findall(route)
        suffix = PLACEHOLDER.sub("", route)
        if "{" in suffix or "}" in suffix or len(names) != len(set(names)):
            raise InputError("OpenAPI: malformed or repeated path placeholder")
        item = mapping(raw, "path item")
        if "$ref" in item:
            raise InputError("OpenAPI: path item references are unsupported")
        common = parameters(document, item.get("parameters", []))
        for verb, raw_operation in item.items():
            if verb not in METHODS:
                if (verb not in {"summary", "description", "servers", "parameters"}
                        and not (isinstance(verb, str) and verb.startswith("x-"))):
                    raise InputError("OpenAPI: unsupported path item field")
                continue
            op = mapping(raw_operation, "operation")
            if "$ref" in op:
                raise InputError("OpenAPI: operation references are unsupported")
            declared = security(op["security"]) if "security" in op else inherited
            merged = common | parameters(document, op.get("parameters", []))
            blockers = [problem for p in merged.values() for problem in p.blockers]
            path_names = {p.name for p in merged.values() if p.location == "path"}
            if set(names) != path_names:
                blockers.append("path placeholders do not match declared path parameters")
            if any(p.required and p.location != "path" for p in merged.values()):
                blockers.append("required non-path parameters are unsupported")
            if "requestBody" in op:
                body = mapping(op["requestBody"], "request body")
                if "$ref" in body or body.get("required", False):
                    blockers.append("required or referenced request bodies are unsupported")
                else:
                    warnings.add("optional request bodies are not analyzed")
            if "callbacks" in op:
                warnings.add("OpenAPI callbacks are not analyzed")
            if "servers" in item or "servers" in op:
                warnings.add("OpenAPI servers are ignored; no network target is selected")
            op_id = op.get("operationId")
            if op_id is not None and not isinstance(op_id, str):
                raise InputError("OpenAPI: operationId must be a string")
            findings.append(Operation(route, verb.upper(), op_id, tuple(merged.values()),
                                      declared, tuple(blockers)))
    return Spec(tuple(sorted(findings, key=lambda x: (x.path, x.method))), tuple(sorted(warnings)))
