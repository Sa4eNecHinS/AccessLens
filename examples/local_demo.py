"""Fixed synthetic ASGI demonstration; not a configurable request executor."""

import argparse
from pathlib import Path
from tempfile import mkdtemp
from time import perf_counter
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from rich.console import Console

from api_access_tester.analyzer import Evidence, Observation, Verification, analyze
from api_access_tester.config import load_review
from api_access_tester.generator import generate
from api_access_tester.io import InputError, write_new
from api_access_tester.report import build_report, render, to_json

CONFIG = Path(__file__).with_name("local-demo.config.yaml")
DEMO_USERS = frozenset({"user_a", "user_b"})
RESOURCE_IDS = {"doc_a": 101, "doc_b": 102}
DEMO_DOCUMENTS = {RESOURCE_IDS["doc_a"]: "Synthetic A", RESOURCE_IDS["doc_b"]: "Synthetic B"}
DOCUMENT_ROUTE = "/demo/documents/{document_id}"
DemoIdentity = Annotated[str | None, Header(alias="X-Demo-User")]


def create_app(*, incorrect_acl: bool = False) -> FastAPI:
    """Create a fresh in-memory fixture with an explicit document ACL."""
    app = FastAPI(title="Synthetic documents", openapi_url=None, docs_url=None, redoc_url=None)
    readers = {RESOURCE_IDS["doc_a"]: {"user_a"}, RESOURCE_IDS["doc_b"]: {"user_b"}}
    if incorrect_acl:
        readers[RESOURCE_IDS["doc_b"]].add("user_a")  # Deliberately overbroad fixture grant.

    def require_identity(identity: str | None) -> str:
        if identity is None or identity not in DEMO_USERS:
            raise HTTPException(status_code=401, detail="Unknown synthetic identity")
        return identity

    @app.get("/demo/me")
    def who_am_i(demo_user: DemoIdentity = None) -> dict[str, str]:
        return {"user": require_identity(demo_user)}

    @app.get(DOCUMENT_ROUTE)
    def read_document(document_id: int, demo_user: DemoIdentity = None) -> dict[str, str]:
        user = require_identity(demo_user)
        if document_id not in DEMO_DOCUMENTS:
            raise HTTPException(status_code=404, detail="Unknown synthetic document")
        if user not in readers[document_id]:
            raise HTTPException(status_code=403, detail="Document access denied")
        return {"title": DEMO_DOCUMENTS[document_id]}

    return app


def collect_evidence(*, incorrect_acl: bool = False) -> Evidence:
    """Observe fixed fixture requests directly against an in-process ASGI app."""
    auth: dict[str, Verification] = {}
    observations = []
    # Positive controls first. This list doesn't come from config or generated cases.
    requests = (
        ("user_a", "doc_a"), ("user_b", "doc_b"),
        ("user_a", "doc_b"), ("user_b", "doc_a"),
        ("anonymous", "doc_a"), ("anonymous", "doc_b"),
    )
    with TestClient(create_app(incorrect_acl=incorrect_acl), follow_redirects=False) as client:
        for user in sorted(DEMO_USERS):
            response = client.get("/demo/me", headers={"X-Demo-User": user})
            verified = response.status_code == 200 and response.json() == {"user": user}
            auth[user] = "verified" if verified else "failed"
        for user, resource in requests:
            if user != "anonymous" and auth[user] != "verified":
                continue
            headers = {} if user == "anonymous" else {"X-Demo-User": user}
            path = DOCUMENT_ROUTE.format(document_id=RESOURCE_IDS[resource])
            response = client.get(path, headers=headers)
            observations.append(
                Observation(subject=user, resource=resource, status=response.status_code)
            )
    return Evidence(source="synthetic", authentication=auth, observations=observations)


def run_demo(output_dir: Path, console: Console) -> Path:
    review = load_review(CONFIG)
    enabled = [op for op in review.config.operations if op.enabled]
    fixtures = {alias: {"document_id": number} for alias, number in RESOURCE_IDS.items()}
    if (len(enabled) != 1 or enabled[0].path != DOCUMENT_ROUTE or enabled[0].method != "GET"
            or enabled[0].resources != fixtures):
        raise InputError("local configuration does not match the fixed demo fixture")
    cases = generate(review)
    output_dir.mkdir(parents=True, exist_ok=True)
    run_dir = Path(mkdtemp(prefix="run-", dir=output_dir))
    for scenario, incorrect_acl in (("correct", False), ("incorrect", True)):
        evidence = collect_evidence(incorrect_acl=incorrect_acl)
        start = perf_counter()
        auth, results = analyze(review, cases, evidence)
        report = build_report(evidence.source, auth, results, perf_counter() - start)
        report.update(mode="local_demo", scenario=scenario)
        path = run_dir / f"{scenario}.json"
        write_new(path, to_json(report))
        render(report, console)
        console.print(f"JSON: {path}", markup=False, soft_wrap=True)
    return run_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="Run both local synthetic FastAPI ACL scenarios.")
    parser.add_argument("--output-dir", type=Path, default=Path("reports/local-demo"))
    args = parser.parse_args()
    run_demo(args.output_dir, Console())


if __name__ == "__main__":
    main()