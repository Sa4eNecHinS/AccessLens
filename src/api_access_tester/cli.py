"""Offline policy review and explicit specification import."""

from pathlib import Path
from time import perf_counter

import typer
import yaml
from rich.console import Console
from rich.table import Table
from rich.text import Text

from .analyzer import analyze, load_evidence
from .config import load_review, local_spec_path
from .discovery import DISCOVERY_WARNING, template
from .discovery import discover as classify
from .generator import generate
from .io import InputError, load_mapping, write_new
from .openapi import load_spec
from .remote_spec import fetch_document
from .report import build_report, render, to_json

app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)


def terminal_text(value: str) -> str:
    return "".join(char if char.isprintable() else ascii(char)[1:-1] for char in value)


def fail(exc: InputError) -> None:
    message = terminal_text(str(exc))
    Console(stderr=True).print(f"Error: {message}", markup=False, highlight=False, soft_wrap=True)
    raise typer.Exit(2)


@app.callback()
def main() -> None:
    """Review OpenAPI metadata and existing access-policy evidence offline."""


@app.command("fetch-spec")
def fetch_spec(
    config: Path,
    output: Path = typer.Option(..., "--output", "-o"),
) -> None:
    """Download a single unauthenticated OpenAPI document for offline review."""
    try:
        if output.exists() or output.is_symlink():
            raise InputError("output already exists; choose a different --output")
        if not output.parent.is_dir():
            raise InputError("output parent directory does not exist")
        values = load_mapping(config, "specification source")
        payload = fetch_document(values)
        write_new(output, payload)
    except InputError as exc:
        fail(exc)
    Console().print(f"Saved OpenAPI snapshot to {output}", markup=False)


@app.command()
def discover(
    config: Path,
    output: Path = typer.Option(Path("config.discovered.yaml"), "--output", "-o"),
) -> None:
    """Review a local specification and write a disabled configuration template."""
    try:
        raw = load_mapping(config, "configuration")
        path = local_spec_path(config, raw.get("target"))
        spec = load_spec(path)
        findings = classify(spec)
        content = yaml.safe_dump(template(path, output, findings), sort_keys=False)
        write_new(output, content)
    except InputError as exc:
        fail(exc)
    console = Console()
    table = Table("Method", "Path", "Classification", "Reasons")
    for finding in findings:
        table.add_row(*(Text(terminal_text(value)) for value in (
            finding.operation.method, finding.operation.path, finding.classification,
            "; ".join(finding.reasons),
        )))
    console.print(table)
    console.print()
    console.print(Text("WARNING", style="bold yellow"))
    for warning in spec.warnings:
        console.print(terminal_text(warning), markup=False, highlight=False)
    console.print(DISCOVERY_WARNING, markup=False, highlight=False)
    console.print()
    saved_path = terminal_text(str(output))
    console.print(f"Wrote {saved_path}", markup=False, highlight=False, soft_wrap=True)


@app.command()
def validate(config: Path) -> None:
    """Check policy inputs against the local specification without executing requests."""
    try:
        review = load_review(config)
    except InputError as exc:
        fail(exc)
    console = Console()
    for warning in review.spec.warnings:
        console.print(warning, markup=False)
    console.print(f"Valid configuration: {review.enabled_count} enabled operation(s), "
                  f"{len(review.resources)} resource(s). No requests sent.", markup=False)


@app.command()
def run(
    config: Path,
    observations: Path = typer.Option(..., "--observations"),
    output: Path | None = typer.Option(None, "--output", "-o"),
) -> None:
    """Analyze synthetic or prerecorded observations, without making HTTP requests."""
    try:
        review = load_review(config)
        cases = generate(review)
        evidence = load_evidence(observations)
        start = perf_counter()
        auth, results = analyze(review, cases, evidence)
        report = build_report(evidence.source, auth, results, perf_counter() - start)
        if output is not None:
            write_new(output, to_json(report))
    except InputError as exc:
        fail(exc)
    render(report, Console())
    if any(item.outcome != "PASS" for item in results):
        raise typer.Exit(1)
