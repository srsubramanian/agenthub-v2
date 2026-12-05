from typing import Any

from fastapi import APIRouter
from teamhub_shared.parts import PART_TYPES, CardAction, catalog_schema
from teamhub_shared.queries import APPROVED_QUERIES, ApprovedQuery

router = APIRouter(prefix="/v1/catalog", tags=["catalog"])


@router.get("/parts", response_model=dict[str, Any])
async def parts_catalog() -> dict[str, Any]:
    """The parts agents may compose a card body from, as JSON schema, plus the fixed actions."""
    return {
        "types": list(PART_TYPES),
        "actions": [a.value for a in CardAction],
        "schema": catalog_schema(),
    }


@router.get("/queries", response_model=list[ApprovedQuery])
async def approved_queries() -> list[ApprovedQuery]:
    """Queries a data part may reference by name."""
    return list(APPROVED_QUERIES.values())
