"""Generate alias-based review cases, not executable request objects."""

from dataclasses import dataclass
from itertools import product

from .config import Review
from .io import InputError
from .models import Decision

MAX_CASES = 10_000


@dataclass(frozen=True)
class Case:
    case_id: str
    subject: str
    resource: str
    operation_path: str
    method: str
    expected: Decision


def generate(review: Review) -> tuple[Case, ...]:
    if not review.enabled_count:
        raise InputError("no operations are enabled; review and enable at least one GET operation")

    policies = review.policies
    if review.config.policies.default == "deny":
        if len(review.config.subjects) * len(review.resources) > MAX_CASES:
            raise InputError("policy matrix exceeds 10,000 cases")
        policies = {
            key: review.policies.get(key, "DENY")
            for key in product(review.config.subjects, review.resources)
        }

    if not policies:
        raise InputError("no applicable policies; configure explicit decisions or default: deny")

    if len(policies) > MAX_CASES:
        raise InputError("policy matrix exceeds 10,000 cases")

    cases = []
    for (subject, alias), expected in sorted(policies.items(), key=lambda row: (row[1], row[0])):
        path, method = review.resources[alias]
        cases.append(Case(f"{subject}:{alias}", subject, alias, path, method, expected))

    return tuple(cases)
