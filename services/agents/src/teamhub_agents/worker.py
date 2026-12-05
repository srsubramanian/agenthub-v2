"""Worker entrypoint.

Run one agent once (schedules, by hand):
    uv run python -m teamhub_agents.worker --agent briefing --team payments-core
Listen for events and wake agents (the ambient mode; docs/event-layer.md):
    uv run python -m teamhub_agents.worker --listen --post-to http://localhost:8000
    Locally it long-polls the API's event queue; with TEAMHUB_EVENTS_QUEUE_URL set it reads SQS.
Handle one event from a file or stdin (a HubEvent or an EventBridge envelope):
    uv run python -m teamhub_agents.worker --event event.json
"""

import argparse
import json
import logging
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
from langgraph.checkpoint.base import BaseCheckpointSaver, maybe_add_typed_methods
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from teamhub_shared import audit
from teamhub_shared.config import get_settings
from teamhub_shared.connectors.demo_mcp import demo_mcp_connections
from teamhub_shared.connectors.fake import demo_systems
from teamhub_shared.events import EVENT_SOURCE, from_eventbridge
from teamhub_shared.llm import make_llm
from teamhub_shared.mcp_source import McpServers
from teamhub_shared.models import AgentName, AgentReview, HubEvent, ReviewRequest
from teamhub_shared.tools import ApiEventHistory

from teamhub_agents.context import context_for
from teamhub_agents.dispatch import Dispatcher, checkpoint_config
from teamhub_agents.effects import EffectLog, MemoryEffectLog, PostgresEffectLog
from teamhub_agents.leases import Leases, MemoryLeases, PostgresLeases
from teamhub_agents.ledger import MemoryWakeLedger, PostgresWakeLedger, WakeLedger
from teamhub_agents.outbox import ApiOutbox, MemoryOutbox, Outbox
from teamhub_agents.registry import REGISTRY
from teamhub_agents.sources import ApiPullSource, EventSource, SqsSource
from teamhub_agents.spec import check_specs
from teamhub_agents.specs import BY_NAME, SPECS
from teamhub_agents.triggers import thread_id_for

log = logging.getLogger("teamhub_agents.worker")

# Our models that agent state holds; the checkpointer may rebuild only these from a checkpoint.
CHECKPOINT_TYPES = [
    ("teamhub_shared.models", name)
    for name in ("Card", "ReviewRequest", "ReviewDecision", "Source")
]


def checkpoint_serde() -> JsonPlusSerializer:
    return JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES)


@contextmanager
def persistence() -> Iterator[BaseCheckpointSaver]:
    """Postgres checkpointer and audit log when TEAMHUB_DATABASE_URL is set, memory otherwise.

    With Postgres a run paused for review survives the process: the API (or a later worker run)
    resumes it from the checkpoint by thread ID.
    """
    settings = get_settings()
    if not settings.database_url:
        yield InMemorySaver(serde=checkpoint_serde())
        return
    # Production: Aurora via langgraph-checkpoint-postgres (install the [aws] extra).
    from langgraph.checkpoint.postgres import PostgresSaver  # noqa: PLC0415

    previous = audit.get_sink()
    audit.set_sink(audit.SyncPostgresAuditSink(settings.database_url))
    try:
        with PostgresSaver.from_conn_string(settings.database_url) as saver:
            saver.setup()
            saver.serde = maybe_add_typed_methods(checkpoint_serde())
            yield saver
    finally:
        audit.set_sink(previous)


@contextmanager
def wake_ledger() -> Iterator[WakeLedger]:
    settings = get_settings()
    yield PostgresWakeLedger(settings.database_url) if settings.database_url else MemoryWakeLedger()


@contextmanager
def delivery() -> Iterator[tuple[EffectLog, Leases]]:
    """The outbox and the thread leases: Postgres when TEAMHUB_DATABASE_URL is set, so several
    workers can share the queue safely; memory (one worker) otherwise."""
    settings = get_settings()
    if settings.database_url:
        yield PostgresEffectLog(settings.database_url), PostgresLeases(settings.database_url)
    else:
        yield MemoryEffectLog(), MemoryLeases()


def load_specs() -> None:
    """Refuse to start on a broken agent contract, and record what each agent is allowed to do."""
    problems = check_specs(SPECS)
    if problems:
        raise SystemExit("agent specs break the contract:\n  " + "\n  ".join(problems))
    for spec in SPECS:
        audit.record(
            "worker",
            "spec.loaded",
            None,
            {
                "agent": spec.name.value,
                "agent_version": spec.version,
                "status": spec.status,
                "digest": spec.digest(),
                "permissions": spec.permissions(),
            },
        )


def systems_for(team: str):
    return demo_systems(team)  # TODO: real connectors once systems of record are confirmed


def mcp_servers() -> McpServers:
    # TODO: real servers (read-scoped service account from the environment) once systems of
    # record are confirmed. Until then the demo source-control server runs inside the worker.
    return McpServers(demo_mcp_connections())


def read_event(path: str) -> HubEvent:
    raw = json.loads(sys.stdin.read() if path == "-" else Path(path).read_text())
    return (
        from_eventbridge(raw) if raw.get("source") == EVENT_SOURCE else HubEvent.model_validate(raw)
    )


def listen(dispatcher: Dispatcher, source: EventSource, once: bool = False) -> None:
    log.info("listening for events (Ctrl-C to stop)")
    while True:
        try:
            source.poll(dispatcher.handle)
        except httpx.HTTPError as exc:
            log.warning("event source unreachable (%s); retrying in 3s", exc)
            time.sleep(3)
        # Results a lost or failed delivery left in the outbox, from this worker or another.
        dispatcher.deliver_pending()
        if once:
            return


def run(agent: AgentName, team: str, ref: str | None = None) -> dict:
    systems = demo_systems(team)  # TODO: real connectors once systems of record are confirmed
    llm = make_llm(get_settings())  # None = the rules write the cards' words
    thread_id = thread_id_for(agent, team=team, ref=ref)
    config = checkpoint_config(team, agent, thread_id)
    with persistence() as checkpointer:
        load_specs()
        ctx = context_for(BY_NAME[agent], systems, team, llm, mcp=mcp_servers())
        graph = REGISTRY[agent](ctx).compile(checkpointer=checkpointer)
        return graph.invoke({"team": team, "thread_id": thread_id}, config)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    p = argparse.ArgumentParser()
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--agent", type=AgentName, choices=list(REGISTRY), help="Run one agent once")
    mode.add_argument("--listen", action="store_true", help="Wake agents on events")
    mode.add_argument("--event", metavar="FILE", help="Handle one event ('-' for stdin)")
    p.add_argument("--team", help="With --agent")
    p.add_argument("--ref", help="Change ticket, release or incident ID (thread)")
    p.add_argument("--post-to", help="API base URL to post cards and reviews to")
    args = p.parse_args(argv)

    outbox: Outbox = ApiOutbox(args.post_to) if args.post_to else MemoryOutbox()
    if args.listen or args.event:
        settings = get_settings()
        with (
            persistence() as checkpointer,
            wake_ledger() as ledger,
            delivery() as (effects, leases),
        ):
            load_specs()
            dispatcher = Dispatcher(
                systems_for=systems_for,
                checkpointer=checkpointer,
                ledger=ledger,
                outbox=outbox,
                llm=make_llm(settings),  # None = the rules write the cards' words
                history=ApiEventHistory(args.post_to) if args.post_to else None,
                mcp=mcp_servers(),
                effects=effects,
                leases=leases,
            )
            if args.event:
                results = dispatcher.handle(read_event(args.event))
                json.dump([r.__dict__ for r in results], sys.stdout, indent=2, default=str)
                print()
                return 0
            if settings.events_queue_url:
                source: EventSource = SqsSource(settings.events_queue_url, settings.aws_region)
            elif args.post_to:
                source = ApiPullSource(args.post_to)
            else:
                p.error("--listen needs --post-to (local queue) or TEAMHUB_EVENTS_QUEUE_URL (SQS)")
            try:
                listen(dispatcher, source)
            except KeyboardInterrupt:
                return 0
        return 0

    if not args.team:
        p.error("--agent needs --team")
    result = run(args.agent, args.team, args.ref)
    cards = [c.model_dump(mode="json") for c in result.get("cards", [])]
    for card in result.get("cards", []):
        outbox.post_card(card)
    if "__interrupt__" in result:
        request = ReviewRequest.model_validate(result["__interrupt__"][0].value)
        log.info("run paused for review: %s", request.action)
        thread = result["thread_id"]
        outbox.request_review(
            thread, AgentReview(team=args.team, agent=args.agent, request=request)
        )
    json.dump(cards, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
