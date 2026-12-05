"""Worker entrypoint: run one agent once for one team/thread.

Local:  uv run python -m teamhub_agents.worker --agent briefing --team payments-core
ECS:    started by EventBridge with the same arguments.
"""

import argparse
import json
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from teamhub_shared import audit
from teamhub_shared.config import get_settings
from teamhub_shared.connectors.fake import demo_systems
from teamhub_shared.llm import make_llm
from teamhub_shared.models import AgentName

from teamhub_agents.registry import REGISTRY
from teamhub_agents.triggers import thread_id_for

log = logging.getLogger("teamhub_agents.worker")


@contextmanager
def persistence() -> Iterator[BaseCheckpointSaver]:
    """Postgres checkpointer and audit log when TEAMHUB_DATABASE_URL is set, memory otherwise.

    With Postgres a run paused for review survives the process: the API (or a later worker run)
    resumes it from the checkpoint by thread ID.
    """
    settings = get_settings()
    if not settings.database_url:
        yield InMemorySaver()
        return
    # Production: Aurora via langgraph-checkpoint-postgres (install the [aws] extra).
    from langgraph.checkpoint.postgres import PostgresSaver  # noqa: PLC0415

    previous = audit.get_sink()
    audit.set_sink(audit.SyncPostgresAuditSink(settings.database_url))
    try:
        with PostgresSaver.from_conn_string(settings.database_url) as saver:
            saver.setup()
            yield saver
    finally:
        audit.set_sink(previous)


def run(agent: AgentName, team: str, ref: str | None = None) -> dict:
    systems = demo_systems(team)  # TODO: real connectors once systems of record are confirmed
    llm = make_llm(get_settings())  # None = the rules write the cards' words
    thread_id = thread_id_for(agent, team=team, ref=ref)
    config = {"configurable": {"thread_id": thread_id}}
    with persistence() as checkpointer:
        graph = REGISTRY[agent](systems, llm).compile(checkpointer=checkpointer)
        return graph.invoke({"team": team, "thread_id": thread_id}, config)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO)
    p = argparse.ArgumentParser()
    p.add_argument("--agent", type=AgentName, choices=list(REGISTRY), required=True)
    p.add_argument("--team", required=True)
    p.add_argument("--ref", help="Change ticket, release or incident ID (thread)")
    p.add_argument("--post-to", help="Local only: API base URL to push cards to")
    args = p.parse_args(argv)

    result = run(args.agent, args.team, args.ref)
    cards = [c.model_dump(mode="json") for c in result.get("cards", [])]
    if args.post_to:
        for card in cards:
            httpx.post(f"{args.post_to}/v1/cards", json=card, timeout=10).raise_for_status()
    if "__interrupt__" in result:
        log.info("run paused for review: %s", result["__interrupt__"][0].value)
    json.dump(cards, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
