"""Compare policy cases with existing status-only observations."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .config import Review, parse
from .generator import MAX_CASES, Case
from .io import InputError, load_mapping
from .models import Alias, Decision, Status, StrictModel

Verification = Literal["verified", "failed", "not_checked"]
Outcome = Literal["PASS", "FAIL", "INCONCLUSIVE", "ERROR"]
Classification = Literal["UNEXPECTED_ALLOW", "UNEXPECTED_DENY"]


class Observation(StrictModel):
    subject: Alias
    resource: Alias
    status: Status | None = None
    error: Literal["timeout", "network_error"] | None = None

    @model_validator(mode="after")
    def one_observation(self):
        if (self.status is None) == (self.error is None):
            raise ValueError("provide exactly one of status or error")
        return self


class Evidence(StrictModel):
    source: Literal["synthetic", "recorded"]
    authentication: dict[Alias, Verification] = Field(default_factory=dict)
    observations: list[Observation] = Field(max_length=MAX_CASES)


@dataclass(frozen=True)
class Result:
    case: Case
    outcome: Outcome
    reason: str
    actual: Decision | None = None
    status: int | None = None
    classification: Classification | None = None


def load_evidence(path: Path) -> Evidence:
    return parse(Evidence, load_mapping(path, "observations"), "observations")


def analyze(review: Review, cases: tuple[Case, ...], evidence: Evidence):
    subjects = review.config.subjects
    auth = {
        name: ("not_required" if subject.auth.type == "none"
               else evidence.authentication.get(name, "not_checked"))
        for name, subject in sorted(subjects.items())
    }
    if any(name not in subjects or subjects[name].auth.type == "none"
           for name in evidence.authentication):
        raise InputError("authentication evidence must name a configured non-anonymous subject")
    allowed = {(c.subject, c.resource) for c in cases}
    observations = {}
    for row in evidence.observations:
        key = row.subject, row.resource
        if key not in allowed:
            raise InputError("observation refers to a pair outside the policy matrix")
        if key in observations:
            raise InputError("duplicate observation for a subject/resource pair")
        observations[key] = row
    allow_codes = set(review.config.response_analysis.allow_statuses)
    deny_codes = set(review.config.response_analysis.deny_statuses)
    results = []
    controls = set()
    status_results = {}
    for case in cases:
        if auth[case.subject] not in {"verified", "not_required"}:
            status_results[case] = Result(
                case, "INCONCLUSIVE", "authentication not verified; skipped",
            )
            continue
        row = observations.get((case.subject, case.resource))
        if row is None:
            status_results[case] = Result(case, "INCONCLUSIVE", "no observation supplied")
        elif row.error:
            reason = "recorded timeout" if row.error == "timeout" else "recorded network error"
            status_results[case] = Result(case, "ERROR", reason)
        elif row.status == 401 and auth[case.subject] != "not_required":
            status_results[case] = Result(
                case, "INCONCLUSIVE", "possible authentication failure", status=row.status,
            )
        else:
            actual: Decision | None = None
            if row.status in allow_codes:
                actual = "ALLOW"
            elif row.status in deny_codes:
                actual = "DENY"
            status_results[case] = Result(
                case, "INCONCLUSIVE", "unclassified HTTP status", actual, row.status,
            )
            if case.expected == actual == "ALLOW":
                controls.add(case.resource)
    for case in cases:
        result = status_results[case]
        if result.actual is None:
            results.append(result)
        elif case.expected == result.actual == "ALLOW":
            results.append(Result(case, "PASS", "positive control passed", "ALLOW", result.status))
        elif case.resource not in controls:
            results.append(Result(case, "INCONCLUSIVE", "no successful positive control",
                                  result.actual, result.status))
        elif case.expected == result.actual == "DENY":
            results.append(Result(case, "PASS", "denial with a valid positive control",
                                  "DENY", result.status))
        elif case.expected == "DENY":
            results.append(Result(case, "FAIL", "potential unauthorized access; review evidence",
                                  "ALLOW", result.status, "UNEXPECTED_ALLOW"))
        else:
            results.append(Result(case, "FAIL", "denial despite another subject's positive control",
                                  "DENY", result.status, "UNEXPECTED_DENY"))
    return auth, tuple(results)
