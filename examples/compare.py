"""Paired in-process experiment; only the fixed synthetic corpora are available."""

import argparse
import platform
from importlib.metadata import version
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

import pytest
import yaml

from api_access_tester.analyzer import analyze
from api_access_tester.io import InputError, load_mapping, write_new
from api_access_tester.report import to_json

from .documents import SIZES, documents
from .local_demo import CONFIG, SUBJECTS, collect_evidence, prepare

# Independent oracle: the alias pairs affected by the seeded grants in the largest corpus.
GRANTS = {"user_a:doc_b", "user_a:doc_12", "user_a:doc_22", "user_a:doc_32", "user_a:doc_42"}


def score(size: int, state: str, rows: dict[str, str]) -> dict:
    matrix = {f"{user}:{name}" for name in documents(size) for user in SUBJECTS}
    if rows.keys() - matrix or set(rows.values()) - {"PASS", "FAIL", "ERROR", "INCONCLUSIVE"}:
        raise ValueError("unexpected benchmark case or outcome")
    truth = matrix & GRANTS if state == "incorrect" else set()
    findings = {key for key, value in rows.items() if value == "FAIL"}
    passes = {key for key, value in rows.items() if value == "PASS"}
    return {
        "checks": len(rows), "matrix": len(matrix), "coverage": len(rows) / len(matrix),
        "seeded": len(truth), "detected": len(findings & truth),
        "false_positive": len(findings - truth), "false_negative": len(passes & truth),
        "unresolved": len(rows) - len(findings) - len(passes),
    }


def accesslens(size: int, state: str) -> tuple[float, dict[str, str]]:
    # Expand only the expected policy. The HTTP fixture never reads this file.
    data = load_mapping(CONFIG, "benchmark policy")
    names = documents(size)
    data["target"]["openapi_file"] = str(CONFIG.with_name(data["target"]["openapi_file"]))
    data["operations"][0]["resources"] = {k: {"document_id": v} for k, v in names.items()}
    for rule in data["policies"]["allow"]:
        offset = {"user_a": 0, "user_b": 1}[rule["subject"]]
        rule["resources"] = list(names)[offset::2]
    with TemporaryDirectory() as folder:
        path = Path(folder) / "policy.yaml"
        write_new(path, yaml.safe_dump(data))
        review, cases = prepare(path, size)
    start = perf_counter()
    evidence = collect_evidence(size=size, incorrect_acl=state == "incorrect")
    _, results = analyze(review, cases, evidence)
    elapsed = perf_counter() - start
    attempted = {(row.subject, row.resource) for row in evidence.observations}
    return elapsed, {r.case.case_id: r.outcome for r in results
                     if (r.case.subject, r.case.resource) in attempted}


class PytestRun:
    """Measure the real pytest execution loop, not collection or terminal formatting."""

    def __init__(self):
        self.rows = {}
        self.elapsed = 0.0
        self.setups = 0
        self.invalid = False

    @pytest.hookimpl(wrapper=True)
    def pytest_runtestloop(self):
        start = perf_counter()
        result = yield
        self.elapsed = perf_counter() - start
        return result

    def pytest_fixture_setup(self, fixturedef):
        if fixturedef.argname == "sessions":
            self.setups += 1

    def pytest_runtest_logreport(self, report):
        if report.when != "call":
            self.invalid |= not report.passed
            return
        pair = dict(report.user_properties).get("pair")
        if not pair or pair in self.rows:
            self.invalid = True
            return
        self.rows[pair] = {"passed": "PASS", "failed": "FAIL", "skipped": "INCONCLUSIVE"}[
            report.outcome
        ]


def baseline(size: int, state: str) -> tuple[float, dict[str, str]]:
    run = PytestRun()
    test = Path(__file__).with_name("pytest_acl.py")
    code = pytest.main([str(test), "-k", f"acl_{state}_{size}_", "-p", "no:terminal",
                        "-p", "no:cacheprovider"], plugins=[run])
    if (run.invalid or run.setups != 1 or not run.rows or run.elapsed <= 0
            or code != int("FAIL" in run.rows.values())):
        raise RuntimeError("pytest did not complete exactly one valid fixture run")
    return run.elapsed, run.rows


def compare(size: int, state: str, repeats: int) -> list[dict]:
    methods = [("AccessLens", accesslens), ("pytest+HTTPX", baseline)]
    timings = {name: [] for name, _ in methods}
    outcomes = {}
    for iteration in range(repeats + 1):
        for name, run in (methods if iteration % 2 else reversed(methods)):
            seconds, rows = run(size, state)
            if iteration == 0:  # Warm-up, not a time sample.
                outcomes[name] = rows
            elif rows != outcomes[name]:
                raise RuntimeError("unstable verdicts across repetitions")
            else:
                timings[name].append(seconds * 1000)
    return [
        dict(size=size, state=state, method=name, **score(size, state, outcomes[name]),
             median_ms=median(samples), samples_ms=samples)
        for name, samples in timings.items()
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=6)
    parser.add_argument("--output", type=Path, default=Path("reports/comparison.json"))
    args = parser.parse_args()
    if args.repeats < 2:
        parser.error("use at least two repetitions")
    if args.output.exists() or args.output.is_symlink():
        parser.error("output already exists; choose a different --output")
    rows = []
    for size in SIZES:
        for state in ("correct", "incorrect"):
            for row in compare(size, state, args.repeats):
                rows.append(row)
                print(f"{size:2} {state:9} {row['method']:12} checks={row['checks']:3} "
                      f"coverage={row['coverage']:.0%} detected={row['detected']}/{row['seeded']} "
                      f"FP={row['false_positive']} FN={row['false_negative']} "
                      f"unresolved={row['unresolved']} median={row['median_ms']:.2f} ms")
    packages = {p: version(p) for p in ("pytest", "httpx", "fastapi", "starlette")}
    report = dict(python=platform.python_version(), packages=packages, repeats=args.repeats,
                  warmups=1, results=rows)
    try:
        args.output.parent.mkdir(exist_ok=True, parents=True)
        write_new(args.output, to_json(report))
    except (OSError, InputError):
        parser.error("cannot write comparison report")
    print(f"JSON: {args.output}")


if __name__ == "__main__":
    main()
