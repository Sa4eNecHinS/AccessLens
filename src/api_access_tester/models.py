"""Configuration types for offline policy review; no credential storage."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Alias = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")]
Scalar = str | int | float | bool
AuthType = Literal["none", "bearer", "cookie", "login"]
Decision = Literal["ALLOW", "DENY"]
Status = Annotated[int, Field(ge=100, le=599)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Target(StrictModel):
    openapi_file: str


class Auth(StrictModel):
    type: AuthType


class Subject(StrictModel):
    auth: Auth


class OperationConfig(StrictModel):
    path: str
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD", "TRACE"]
    enabled: bool = False
    resources: dict[Alias, dict[str, Scalar]] = Field(default_factory=dict)


class PolicyRule(StrictModel):
    subject: Alias
    resources: Annotated[list[Alias], Field(min_length=1)]


class Policies(StrictModel):
    default: Literal["deny"] | None = None
    allow: list[PolicyRule] = Field(default_factory=list)
    deny: list[PolicyRule] = Field(default_factory=list)


class ResponseAnalysis(StrictModel):
    allow_statuses: Annotated[list[Status], Field(min_length=1)]
    deny_statuses: Annotated[list[Status], Field(min_length=1)]

    @model_validator(mode="after")
    def validate_categories(self):
        allow, deny = set(self.allow_statuses), set(self.deny_statuses)
        if allow & deny:
            raise ValueError("allow_statuses and deny_statuses must be disjoint")
        if len(allow) != len(self.allow_statuses) or len(deny) != len(self.deny_statuses):
            raise ValueError("status categories must not contain duplicates")
        if any(not 200 <= code <= 299 for code in allow):
            raise ValueError("allow_statuses must be 2xx")
        if any(not 400 <= code <= 499 for code in deny):
            raise ValueError("deny_statuses must be 4xx")
        return self


class Config(StrictModel):
    target: Target
    subjects: dict[Alias, Subject]
    operations: list[OperationConfig]
    policies: Policies
    response_analysis: ResponseAnalysis
