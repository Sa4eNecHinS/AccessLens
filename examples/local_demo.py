"""Fixed synthetic ASGI demonstration; not a configurable request executor."""

import argparse
from contextlib import ExitStack
from pathlib import Path
from tempfile import mkdtemp
from time import perf_counter

import httpx
import yaml
from fastapi.testclient import TestClient
from rich.console import Console

from api_access_tester.analyzer import Evidence, Observation, Verification, analyze
from api_access_tester.config import Review, load_review
from api_access_tester.generator import Case, generate
from api_access_tester.io import InputError, write_new
from api_access_tester.report import build_report, render, to_json

from .auth_manager import AuthenticationManager
from .auth_server import USERS
from .documents import DOCUMENT_ROUTE, create_app, credentials, documents

CONFIG = Path(__file__).with_name("local-demo.config.yaml")
SUBJECTS = (*USERS, "anonymous")


def prepare(config: Path, size: int) -> tuple[Review, tuple[Case, ...]]:
    review = load_review(config)
    cases = generate(review)
    enabled = [op for op in review.config.operations if op.enabled]
    fixtures = {name: {"document_id": number} for name, number in documents(size).items()}
    methods = {name: subject.auth.type for name, subject in review.config.subjects.items()}
    if (len(enabled) != 1 or enabled[0].path != DOCUMENT_ROUTE or enabled[0].method != "GET"
            or enabled[0].resources != fixtures or len(cases) != len(SUBJECTS) * size
            or methods != {"user_a": "login", "user_b": "login", "anonymous": "none"}):
        raise InputError("local configuration does not match the fixed demo fixture")
    return review, cases


def collect_evidence(*, incorrect_acl: bool = False, size: int = 2) -> Evidence:
    """Observe the fixed corpus, owners first; YAML never supplies HTTP inputs."""
    passwords = credentials()
    app = create_app(incorrect_acl=incorrect_acl, size=size, passwords=passwords)
    auth: dict[str, Verification] = {}
    observations = []
    corpus = documents(size)
    owners = {name: USERS[i % 2] for i, name in enumerate(corpus)}
    pairs = [(user, name) for name in corpus for user in SUBJECTS]
    pairs.sort(key=lambda pair: pair[0] != owners[pair[1]])
    with ExitStack() as stack:
        clients = {user: stack.enter_context(TestClient(app, follow_redirects=False))
                   for user in SUBJECTS}
        for user in USERS:
            client = clients[user]
            try:
                status = AuthenticationManager.sign_in(client, user, passwords[user])
                verified = status == 204 and AuthenticationManager.verify(client, user)[1]
            except InputError:
                verified = False
            auth[user] = "verified" if verified else "failed"
        for user, resource in pairs:
            if user != "anonymous" and auth[user] != "verified":
                continue
            path = DOCUMENT_ROUTE.format(document_id=corpus[resource])
            try:
                status = clients[user].get(path).status_code
                row = Observation(subject=user, resource=resource, status=status)
            except httpx.TimeoutException:
                row = Observation(subject=user, resource=resource, error="timeout")
            except httpx.RequestError:
                row = Observation(subject=user, resource=resource, error="network_error")
            observations.append(row)
    return Evidence(source="synthetic", authentication=auth, observations=observations)


def run_demo(output_dir: Path, console: Console) -> Path:
    return run_scenarios(CONFIG, output_dir, console, ("correct", "incorrect"))[0]


def run_scenarios(config: Path, output_dir: Path, console: Console,
                  scenarios: tuple[str, ...]) -> tuple[Path, bool]:
    review, cases = prepare(config, 2)
    output_dir.mkdir(parents=True, exist_ok=True)
    run_dir = Path(mkdtemp(prefix="run-", dir=output_dir))
    non_pass = False
    for scenario in scenarios:
        evidence = collect_evidence(incorrect_acl=scenario == "incorrect")
        start = perf_counter()
        auth, results = analyze(review, cases, evidence)
        report = build_report(evidence.source, auth, results, perf_counter() - start)
        report.update(mode="local_demo", scenario=scenario)
        non_pass |= any(row.outcome != "PASS" for row in results)
        path = run_dir / f"{scenario}.json"
        observations = yaml.safe_dump(evidence.model_dump(exclude_none=True), sort_keys=False)
        write_new(run_dir / f"{scenario}.observations.yaml", observations)
        write_new(path, to_json(report))
        render(report, console)
        console.print(f"JSON: {path}", markup=False, soft_wrap=True)
    return run_dir, non_pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Run synthetic FastAPI HTTP checks in process.")
    parser.add_argument("--execute-http", choices=("correct", "incorrect"),
                        help="Run one fixture and exit 1 for any non-pass; default: demo both.")
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--output-dir", type=Path, default=Path("reports/local-demo"))
    args = parser.parse_args()
    states = (args.execute_http,) if args.execute_http else ("correct", "incorrect")
    try:
        _, non_pass = run_scenarios(args.config, args.output_dir, Console(), states)
    except InputError as exc:
        parser.exit(2, f"Error: {exc}\n")
    except OSError:
        parser.exit(2, "Error: cannot create report directory\n")
    raise SystemExit(int(bool(args.execute_http) and non_pass))


if __name__ == "__main__":
    main()