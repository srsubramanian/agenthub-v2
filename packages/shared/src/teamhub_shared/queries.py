"""Approved queries: the only data a card part may reference by name.

Agents never inline arbitrary SQL or URLs into a card. A data part carries a ``QueryRef`` (a query
name plus parameters) and the server resolves it at read time through a ``QueryResolver``. Which
systems back these queries (Snowflake, metrics store, CI) is an open decision, so the registry only
names queries and their parameters; the fake resolver serves local runs and tests.
"""

import math
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ApprovedQuery(BaseModel):
    name: str
    description: str
    params: tuple[str, ...] = ()
    returns: str = Field(description="'number' or 'series'")


APPROVED_QUERIES: dict[str, ApprovedQuery] = {
    q.name: q
    for q in (
        ApprovedQuery(
            name="payments.auth_rate",
            description="Authorization approval rate (%) for the team's flows",
            params=("team", "window"),
            returns="series",
        ),
        ApprovedQuery(
            name="payments.decline_rate",
            description="Decline rate (%) for the team's flows",
            params=("team", "window"),
            returns="series",
        ),
        ApprovedQuery(
            name="slo.error_budget_left",
            description="Error budget remaining this period (%)",
            params=("team", "slo"),
            returns="number",
        ),
        ApprovedQuery(
            name="ci.pass_rate",
            description="Pipeline pass rate (%) on main",
            params=("team", "window"),
            returns="series",
        ),
        ApprovedQuery(
            name="tests.pass_rate",
            description="Regression suite pass rate (%) for a release",
            params=("team", "release"),
            returns="number",
        ),
    )
}


class QueryRef(BaseModel):
    """Reference to an approved query. Validated against ``APPROVED_QUERIES``."""

    model_config = ConfigDict(extra="forbid")

    query: str
    params: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _approved(self) -> "QueryRef":
        approved = APPROVED_QUERIES.get(self.query)
        if approved is None:
            raise ValueError(f"query '{self.query}' is not an approved query")
        unknown = set(self.params) - set(approved.params)
        if unknown:
            raise ValueError(f"unknown params for {self.query}: {sorted(unknown)}")
        return self


class QueryResolver(Protocol):
    """Read-only: resolves a reference to a number or a series."""

    def resolve(self, ref: QueryRef) -> float | list[float] | None: ...


class FakeQueryResolver:
    """Deterministic made-up values for local runs and tests."""

    def __init__(self, overrides: dict[str, Any] | None = None) -> None:
        self.overrides = overrides or {}

    def resolve(self, ref: QueryRef) -> float | list[float] | None:
        if ref.query in self.overrides:
            return self.overrides[ref.query]
        approved = APPROVED_QUERIES[ref.query]
        base = {
            "payments.auth_rate": 97.4,
            "payments.decline_rate": 2.6,
            "ci.pass_rate": 91.0,
        }.get(ref.query, 80.0)
        if approved.returns == "number":
            return {"slo.error_budget_left": 38.0, "tests.pass_rate": 94.0}.get(ref.query, base)
        return [round(base + 0.6 * math.sin(i / 3), 2) for i in range(24)]
