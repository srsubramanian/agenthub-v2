# Event layer: how ambient agents wake up

Status: built for local use, on demo data (2026-12-05). Step 1 of the roadmap in
[ambient-agents.md](ambient-agents.md). Production wiring (EventBridge bus, SQS queue, IAM) is
described below and in `infra/README.md`; it has not been deployed.

## What it does

Something happens in a system the team watches (a build fails, a deploy finishes, a change ticket
moves, a regression run ends, an alert fires). The right agent wakes on the right thread, updates
its card on the canvas in place, and, if a state change is needed, drafts a review for a named
approver. Nobody has to start the agent.

```
system of record ──adapter──▶ POST /v1/events ──▶ bus ──▶ worker --listen
                                (API: store once,         │  routing.route(event)
                                 audit, publish)          │  wake ledger (once per event+agent)
                                                          │  audit trigger.received
                                                          ▼
                                       agent graph on thread = change / incident / run
                                                          │
                       POST /v1/cards  ◀──────────────────┤  card updated in place
                       PUT/DELETE /v1/reviews/{thread}/request  review drafted or withdrawn
                                                          │
          canvas + inbox refresh over /v1/live ◀──────────┘
```

## Pieces

| Piece | Where | Notes |
| --- | --- | --- |
| `HubEvent` and typed `data` per type | `teamhub_shared.models` | `type`, `source`, `raw_id`, `team`, `ref`, `occurred_at`, `data`. `key = source:raw_id` is the idempotency key. Cardholder-looking strings are refused. |
| Event types | `EventType` | `BuildFailed`, `BuildPassed`, `TestRunFinished`, `DeployFinished`, `TicketMoved`, `AlertFired`, `AlertResolved`, `ReviewDecided`, and the hub-only `IncidentSuspected`, `IncidentOpened`, `IncidentClosed` that agents' rules emit inside the worker (`docs/specialist-agents.md`). The value is the EventBridge `detail-type`. |
| Buses | `teamhub_shared.events` | `EventBridgeBus` (prod), `MemoryBus` (tests). Locally the API's store is the queue. |
| Front door | `POST /v1/events` | Bearer token from `TEAMHUB_EVENTS_INGEST_TOKEN` (unset = local only). 202 with `{key, duplicate}`. |
| Local queue | `GET /v1/events/pull` | Long poll, each event handed out once. Only with `env=local` and `TEAMHUB_EVENT_BUS=local`. |
| History | `GET /v1/events?team=` | Newest first. Table `hub_events` (migration 0005). |
| Routing | `teamhub_agents.routing` | The single list of routes, built from the agent specs (`teamhub_agents/specs`). Pure: looks only at the event. `event_patterns()` gives one EventBridge rule per route. |
| Wake ledger | `teamhub_agents.ledger` | One row per (event key, agent) in `agent_wakes`. Failed wakes can be retried; a wake stuck in `running` for 15 minutes can be taken over. |
| Dispatcher | `teamhub_agents.dispatch` | Route, dedupe, take the thread's lease, audit, run, record the results in the outbox, deliver them. `ReviewDecided` resumes the paused run instead. |
| Thread leases | `teamhub_agents.leases` | One wake at a time per (team, agent, thread). Postgres advisory lock per key; it goes away with a dead worker's connection. |
| Outbox | `teamhub_agents.effects` | A run's card, review request or withdrawal, and emitted events, kept in `agent_outbox` (migration 0006) until delivered, in the order recorded. |
| Sources | `teamhub_agents.sources` | `ApiPullSource` (local), `SqsSource` (prod). |
| Sample events | `teamhub_shared.sample_events` | CLI that fires made-up events at the API. |

## Routes today

| Route | Events | Agent | Thread |
| --- | --- | --- | --- |
| `release.change-signals` | builds, test runs, deploys, ticket moves that carry `change_id` | Release | the change ticket |
| `quality.unlinked-runs` | failed builds and test runs with no `change_id` | Quality (not enabled) | the run ID |
| `ops_watch.alerts` | `AlertFired`, `AlertResolved` | Ops watch | the alert ID |
| `incident.suspected` | `IncidentSuspected`, `IncidentClosed` (hub-only) | Incident orchestrator | `INC-<alert ID>` |
| `review.decided` | `ReviewDecided` | the agent that asked | the review's thread |

Routes to agents that are not enabled are audited as `wake.skipped`, so the record shows what would
have woken them.

Routes stay pure. Lookups such as "which change ships from this branch" happen in the adapter at
the edge, which puts the answer in `data.change_id`. Adapters are per system of record, which is
still an open decision, so none are built.

## Release agent on events

Each change ticket is one LangGraph thread, so the agent remembers what earlier events said:

- **Gates:** change approved (from the ticket, or the latest `TicketMoved`), the branch's build
  (the CI connector's latest run, then events), regression tests, production deploy.
- **Order:** every signal keeps the time it happened. An older event never overwrites newer news
  (it shows on the timeline as "ignored").
- **Card:** one card per agent per thread. The API's upsert now finds the agent's existing card
  for the thread and writes a new version of it (pins kept), so the card changes in place.
- **Hold:** a red build or failing tests before release drafts `hold_release` for the change's
  approver and pauses on `interrupt()`. A later event that clears it starts a new run of the same
  thread; the worker then withdraws the open review (status `withdrawn`). A new, different draft
  supersedes the old one (status `superseded`). One open review per thread.
- **Decision:** when the approver decides in the inbox, the API publishes `ReviewDecided`, carrying
  the draft the approver saw. It is routed back to the Release agent, which resumes its paused run
  and records the decision. `POST /v1/events` refuses `ReviewDecided` (403), and the worker resumes
  only when the event is from the hub, by the named approver, for the draft now open; anything
  else is audited as `review.refused` and the run stays paused. Nothing
  outside the hub changes: executing an approved hold belongs to a separate executor that is not
  built.

## Idempotency and delivery

- The API stores each `key` once. A replay is accepted (202, `duplicate: true`) and not published.
- If EventBridge refuses an event, the API forgets it and answers 503, so the source's retry with
  the same `raw_id` goes through.
- The worker's wake ledger guards against at-least-once delivery from SQS: a redelivered message
  finds its `(key, agent)` row and wakes nobody. An SQS message is deleted only after it is handled.
- Locally, the pull queue hands each event out once. If the worker dies mid-event, that event is
  lost locally; production redelivers.

## More than one worker

Any number of `worker --listen` processes can read the same queue. Two things make that safe:

- **One run at a time per thread.** Before it runs, a wake takes a lease on its checkpoint key
  (team, agent, thread): a Postgres advisory lock on the worker's own connection. A second event
  for the same change ticket waits up to 30 seconds for the first run to finish; if it is still
  busy, the wake is audited as `wake.busy` and the SQS message comes back 10 seconds later.
  Different threads, and different agents on the same thread, never wait for each other. If a
  worker dies, its connection closes and the lock goes with it.
- **An outbox for what a run produced.** A run's card, its review request or withdrawal, and the
  events its rules emitted are written to `agent_outbox` in one transaction once they pass the spec
  checks, and only then delivered. The wake counts as done once they are written. Delivery is
  retried until it lands, in the order recorded: by the next run on the same thread (before it
  runs), by a redelivered event, and by a sweep that `worker --listen` makes between polls for
  anything 30 seconds old. If the same wake ever runs twice, the first recorded results are the
  ones delivered. After 10 failed tries an effect is audited as `effect.abandoned` and left.

Delivery is harmless to repeat: a card upsert writes a new version of the same card, a review
`PUT` or `DELETE` lands the same state, and an emitted event is deduped by the wake ledger.

Why not a FIFO queue with the thread as the message group: the lease does the same job on a
standard queue, works the same in the local pull mode, and does not depend on how EventBridge
fills in the group ID. Strict order between events of one thread is not
needed either: the Release agent already keeps the newest news when events arrive out of order.

## Audit

| Action | Actor | When |
| --- | --- | --- |
| `event.received` / `event.duplicate` | the adapter (or the reviewer for `ReviewDecided`) | API accepted an event |
| `trigger.received` | the agent | a wake started; detail has the event key, type and route |
| `wake.duplicate`, `wake.skipped`, `wake.failed`, `wake.busy`, `event.unrouted` | `event-router` | a wake did not run (`wake.busy`: another worker had the thread) |
| `effect.failed`, `effect.abandoned` | `event-router` | a card, review or emitted event could not be delivered yet; it stays in the outbox (abandoned after 10 tries) |
| `read`, `conclude`, `propose` | the agent | as before |
| `tool.call` | the agent | every read through the tool gateway: tool, arguments, result digest, source ids |
| `tool.refused`, `tool.failed`, `tool.redacted` | `tool-gateway` | not on the allowlist or bad arguments; the system did not answer; sensitive text removed |
| `consult.asked` | the asking agent | a typed question to another agent: question, arguments, who answers |
| `consult.answered` | the answering agent | with the answer's source ids |
| `consult.refused`, `consult.failed`, `consult.timeout` | `consult-bus` | not on the asker's list, bad arguments or over budget; the answerer failed; too slow |
| `event.emitted` | the agent, or `event-router` for an announcement | a rule emitted a hub-only event |
| `event.refused`, `event.dropped` | `event-router` | a hub-only incident event arrived from outside; a chain passed 4 rounds |
| `spec.loaded` | `worker` | at start: each agent's version, status and permissions digest |
| `spec.refused` | `event-router` | a run's card or review was outside the agent's spec; nothing was posted |
| `review.requested`, `review.withdrawn`, `review.<decision>` | agent or reviewer | review lifecycle |

## Production shape

One EventBridge bus `teamhub`. The API puts events on it (`TEAMHUB_EVENT_BUS=eventbridge`). One
rule per route sends matching events to one SQS queue with a dead-letter queue. The worker runs as
a long-lived ECS service with `worker --listen` and `TEAMHUB_EVENTS_QUEUE_URL`, one task or
several (see "More than one worker").

Why a queue and a long-lived worker rather than an ECS task per event (the roadmap's first sketch):
retries and a dead-letter queue come for free, bursts are buffered, and there is no container start
per build event. `worker --event FILE` still handles a single event, for a RunTask target or for
debugging. The checkpointer (`PostgresSaver`) and the ledger are in Aurora, so any worker instance
can pick up any thread; the thread leases and the outbox are there too.

Systems that cannot publish to EventBridge post to `POST /v1/events` through an adapter, or are
polled by a small poller that emits the same events. Which one per system is an open decision.

## Try it locally

Three terminals (no Docker needed; add `TEAMHUB_DATABASE_URL` to keep everything in Postgres):

```bash
make api            # 1. API on :8000 (seeds the demo team)
make web            # 2. canvas on :5173 (signed in as priya.n, the release approver)
make listen         # 3. the worker, waiting for events
```

Then fire events and watch the CHG-1042 release card and the Inbox:

```bash
make event E=build-failed    # card turns red, a hold is drafted in priya.n's inbox
make event E=build-passed    # card back to on track, the hold is withdrawn
make event-story             # a short release day, one event every 4 seconds
uv run python -m teamhub_shared.sample_events build-failed --raw-id demo-1   # run twice: the
                                                                            # second is a duplicate
```

Other samples: `tests-failed`, `tests-passed`, `deployed`, `ticket-approved`, `ticket-on-hold`,
`alert` and `alert-resolved` (Ops watch posts and closes an incident card in Production health;
fire `deployed` first and the card names CHG-1042 as a possible related change; use
`--alert ALR-2041` to give the alert a fixed ID). `make incident-story` plays a deploy, an alert
and its resolve: the incident card appears, a rollback suggestion goes to priya.n's inbox, and
both close. Approve or
reject the hold in the Inbox to see the decision go back to the agent (`review.approve` in the
worker log).

## Not built yet

- Adapters for real systems (depends on the systems of record).
- Debounce: a burst of events for one thread is one run per event today. Each run is cheap and
  the card converges; a 60-second window can be added in the dispatcher if bursts get noisy.
- The executor for an approved hold.
- Fan-out of live updates across more than one API instance (`/v1/live` is per process).
