# Brain: how the hub remembers what people teach it

Status: design only, nothing built (checked 2026-12-05). Scope: one team.

## Why

The brain holds what people teach the hub that no system of record knows: who really owns a
service, where the runbook for a scary alert lives, why the team chose one queue over another,
that UAT is refreshed every Sunday night. Agents use it to explain cards and answer questions.

The brief sets four rules for anything people teach: it is **reviewed**, **owned**, **cited** and
**refreshed when stale**. Those four rules decide the schema.

## The decision: a fixed envelope around free text

Memory is schema driven, but only partly, the same way cards have a fixed frame with open contents.

| Layer | What it holds | Schema |
| --- | --- | --- |
| Envelope | type, subject, owner, source, review status, valid-until, taught-by | Fixed, required, same for every fact |
| Body | What the person taught, in their own words | Free text |
| Data | Exact fields for a few types that agents query and join | Strict per type, versioned |

Why not fully free text: review, citation and staleness refresh all need to know who owns a fact,
where it came from and when it goes stale. Free text cannot tell you that.

Why not fully typed: teaching the hub has to be as easy as chatting with it. Forcing every fact
into a form would make people stop teaching it.

## The model will keep changing

subra expects the memory model to keep evolving as the project goes. The design is built for that:

- **The envelope is the only hard contract.** It is small and changes rarely. Everything that is
  likely to change lives in `data` (JSONB), which is validated per type in Python, not by columns.
- **Types are versioned.** Each typed fact stores `type` and `schema_version`. Adding a type or a
  field never needs a SQL migration.
- **Old facts upgrade lazily.** Each type version ships an `upgrade()` from the version before.
  Facts are upgraded when read, and written back as a new version only when someone next edits,
  confirms or refreshes them. A backfill job can upgrade everything at once when we want to drop an
  old version.
- **Unknown fields are kept, not dropped.** If a reader is older than the data, it still shows the
  body and envelope.
- **`note` is the escape hatch.** Anything that doesn't fit a type is a note. A note becomes a type
  only when the same kind keeps coming up (see "Promoting notes to types").
- **v1 is minimal.** Five strict types plus `note`, a handful of fields each. We add fields when an
  agent actually needs to query them, not before.

## The envelope

Every fact, whatever its type:

| Field | Meaning |
| --- | --- |
| `id` | `fact_…`. Stable across versions. |
| `version` | Bumps on every change. Old versions are never overwritten. |
| `team` | The team whose brain this is (one team for now). |
| `type` | `service_owner`, `on_call_rota`, `runbook_link`, `decision`, `environment_fact` or `note`. |
| `schema_version` | Version of the type's `data` schema. `note` has none. |
| `subject` | What the fact is about: `{kind, id}`, e.g. `{service, payments-api}`, `{team, payments-core}`, `{release, REL-2026.12}`, `{environment, uat}`. |
| `owner` | Person who answers for the fact being true. Reviews and refresh questions go to them. |
| `taught_by` | Person (or agent) who taught it. May differ from the owner. |
| `source` | How it got here: `{via: chat | click_and_ask | brain_screen | agent | import, ref}`. `ref` points at the chat message, card or document it came from. |
| `status` | `draft`, `in_review`, `approved`, `rejected`, `retired`. See the lifecycle below. |
| `reviewed_by`, `reviewed_at` | Who approved this version, and when. |
| `valid_until` | When the fact needs confirming again. Default per type, overridable. |
| `body` | Plain words, as taught. Max 2,000 characters. |
| `data` | Typed fields; `{}` for notes. |
| `supersedes` | Another fact id this one replaces, when two facts said conflicting things. |
| `created_at` | When this version was written. |

"Stale" is not a stored status. A fact is **stale** when it is approved and `valid_until` has
passed. Deriving it means nothing has to flip a flag at midnight.

### Proposed Pydantic shape (in `teamhub_shared`, not built)

```python
class FactType(StrEnum):
    service_owner = "service_owner"
    on_call_rota = "on_call_rota"
    runbook_link = "runbook_link"
    decision = "decision"
    environment_fact = "environment_fact"
    note = "note"


class FactStatus(StrEnum):
    draft = "draft"  # the teacher's preview, only they see it
    in_review = "in_review"  # waiting on the owner
    approved = "approved"  # used in answers and cards
    rejected = "rejected"
    retired = "retired"  # no longer true; kept for history


class Subject(BaseModel):
    kind: Literal["service", "team", "release", "environment", "system", "process"]
    id: str


class FactSource(BaseModel):
    via: Literal["chat", "click_and_ask", "brain_screen", "agent", "import"]
    ref: str | None = None


class Fact(BaseModel):
    id: str = Field(default_factory=lambda: _id("fact"))
    version: int = 1
    team: str
    type: FactType
    schema_version: int | None = None
    subject: Subject
    owner: str
    taught_by: str
    source: FactSource
    status: FactStatus = FactStatus.draft
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    valid_until: datetime | None = None
    body: str = Field(min_length=1, max_length=2000)
    data: dict[str, Any] = Field(default_factory=dict)  # validated by the type registry
    supersedes: str | None = None
    created_at: datetime = Field(default_factory=_now)
```

`data` is validated by a **type registry** (`teamhub_shared.brain_types`) that maps
`(type, schema_version)` to a Pydantic model and an `upgrade()` function, the same way the parts
catalog validates card bodies. On write, invalid `data` is rejected with a reason the assistant can
show the teacher. Unlike card parts, it is not silently replaced, because a wrong service owner is
worse than a missing one.

## v1 types

Each type has an **identity key**: the fields that say "this is the same fact". Teaching the same
thing again makes a new version of the existing fact instead of a duplicate.

| Type | `data` fields (v1) | Identity key | Default valid-until |
| --- | --- | --- | --- |
| `service_owner` | `service`, `owner`, `backup_owner?`, `channel?` | `service` | 90 days |
| `on_call_rota` | `rota`, `schedule_ref`, `handoff?` (e.g. "Mon 09:00 UK"), `escalation?` | `rota` | 30 days |
| `runbook_link` | `service`, `scenario` (alert name or situation), `url`, `last_tested?` | `service` + `scenario` | 180 days |
| `decision` | `title`, `decided_on`, `decided_by`, `alternatives?`, `revisit_on?`, `link?` | `title` | `revisit_on`, else 365 days |
| `environment_fact` | `environment`, `service?`, `topic` (short label, e.g. "refresh schedule") | `environment` + `service` + `topic` | 60 days |
| `note` | none | none | 90 days |

The body stays the human version in every type. For a decision, the body is the rationale. For an
environment fact, the body is the fact itself ("UAT is refreshed from prod every Sunday 22:00, so
test data you set up on Friday is gone by Monday").

**Live data stays in its system of record.** An `on_call_rota` fact says where the rota lives and
how hand-off works; it never says who is on call right now. The canvas keeps reading the current
on-call from the connector (today `teams.on_call`). Likewise, if a code-owners file or service
catalogue says who owns a service, that system wins; the brain fact adds what it lacks (backup,
channel, "ask Priya first"), and a disagreement triggers a refresh (below).

Default valid-until values live in config, not code, so the team can tune them.

## Lifecycle and review

```text
 teach (chat, click-and-ask,         draft ──submit──► in_review ──approve──► approved
 Brain screen, agent proposal)         │                   │                     │
                                     discard            reject                confirm ─► new version, approved
                                                           ▼                     │       (valid_until pushed out)
                                                       rejected                edit ──► new version, in_review
                                                                                 │
                                                                              retire ─► retired
```

1. **Teach.** A person says "remember that…" in the chat bar, or uses click-and-ask on a card
   ("the runbook for this alert is …"), or adds a fact on the Brain screen. The assistant picks the
   type, fills `data`, proposes the subject and owner, and keeps the body as the person said it.
2. **Preview.** The teacher sees the fact as a draft, the same preview step canvas edits use. They
   can fix the type, fields or owner before submitting. A draft is visible only to its teacher.
3. **Review.** Submitting sends an inbox `review` item to the **subject's owner**: the approved
   `service_owner` fact for a service, otherwise the team's brain owner from config. The reviewer
   can approve, edit or reject. Every step is an `audit.record` entry.
4. **Approved** facts are used in answers and cards. Drafts and facts in review are never used,
   except to tell the teacher "you taught this, it is waiting on Sam".

Agent-taught facts (for example the Knowledge agent reading a wiki page) go through the same flow
with `taught_by` set to the agent and `source.ref` to the page. Agents never approve facts.

Approving a fact changes only the hub's own memory, not an outside system, so it is an inbox review
rather than a LangGraph `interrupt`. If the Knowledge agent drafts facts inside a graph run, the run
does not wait for the review.

**Sensitive data is refused at write time**, before it reaches a draft: the same cardholder-data
check cards use (`looks_like_pan`), plus credential patterns (tokens, passwords, keys). The
assistant tells the teacher why and suggests what to say instead ("the password is in the vault
under X"). Per `CLAUDE.md`: never cardholder data, never credentials in the brain.

## Storage in Postgres

The brain follows the same append-only pattern as cards in PR 2 (`cards` + `card_versions`): one
table for the latest version for fast reads, one append-only table that keeps every version.

```sql
-- 000N_brain.sql (sketch)
CREATE TABLE IF NOT EXISTS brain_facts (          -- latest version of each fact
    id              TEXT PRIMARY KEY,
    team            TEXT NOT NULL,
    version         INTEGER NOT NULL,
    type            TEXT NOT NULL,
    schema_version  INTEGER,
    subject_kind    TEXT NOT NULL,
    subject_id      TEXT NOT NULL,
    identity_key    TEXT,                         -- e.g. 'payments-api' or 'uat|payments-api|refresh schedule'
    owner           TEXT NOT NULL,
    status          TEXT NOT NULL,
    valid_until     TIMESTAMPTZ,
    doc             JSONB NOT NULL,               -- the whole Fact, as in card_versions.doc
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS brain_facts_subject ON brain_facts (team, subject_kind, subject_id);
CREATE INDEX IF NOT EXISTS brain_facts_due ON brain_facts (team, valid_until) WHERE status = 'approved';
-- one live fact per identity: two approved owners for one service is a bug
CREATE UNIQUE INDEX IF NOT EXISTS brain_facts_identity
    ON brain_facts (team, type, identity_key) WHERE status IN ('in_review', 'approved') AND identity_key IS NOT NULL;

-- Append-only. No UPDATE or DELETE grants for application roles.
CREATE TABLE IF NOT EXISTS brain_fact_versions (
    fact_id     TEXT NOT NULL,
    version     INTEGER NOT NULL,
    team        TEXT NOT NULL,
    doc         JSONB NOT NULL,
    author      TEXT NOT NULL,
    change      TEXT NOT NULL,                    -- taught, submitted, approved, edited, confirmed, retired, upgraded
    at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (fact_id, version)
);

-- Append-only. Which fact versions an answer or card relied on.
CREATE TABLE IF NOT EXISTS brain_citations (
    id          BIGSERIAL PRIMARY KEY,
    team        TEXT NOT NULL,
    fact_id     TEXT NOT NULL,
    version     INTEGER NOT NULL,
    used_in     TEXT NOT NULL,                    -- card id, chat answer id or thread id
    used_by     TEXT NOT NULL,                    -- agent or assistant
    at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS brain_citations_fact ON brain_citations (fact_id, at);
```

Notes:

- Every write to `brain_facts` also inserts a `brain_fact_versions` row in the same transaction,
  exactly like cards. "What did the brain say at 2 AM?" is the latest version at or before 2 AM,
  so the time-travel view gets the brain for free.
- Only the columns we filter on are real columns. Everything else is in `doc`, so new fields and
  types need no migration.
- We do **not** use LangGraph's Postgres Store for the brain. It has no review status, versions or
  owners. It stays available for agents' private working memory, which is not shown to people.
- Strict-type lookups ("who owns payments-api?", "runbook for alert X?") go straight to Postgres
  by subject and identity key. They are exact, so search is the wrong tool for them.

## Retrieval with OpenSearch

OpenSearch is for the fuzzy questions ("why do we batch settlements at night?"). The team already
runs OpenSearch, so it is the search and vector index; we do not add pgvector. Postgres is the
source of truth: nothing writes to OpenSearch except the indexer, and the index can be dropped and
rebuilt from `brain_facts` at any time.

- **One document per fact**, current version only, in an index per team (`brain-<team>`).
- **Fields:** envelope fields as keywords (`type`, `subject_kind`, `subject_id`, `owner`, `status`,
  `valid_until`), `body` as text plus an embedding, `data` flattened as text so typed fields are
  searchable too.
- **Hybrid search:** BM25 on body and data plus k-NN on the embedding. Filter to `status =
  approved`. Stale facts are kept but ranked lower and returned with a `stale` flag.
- **Indexing:** the API writes the fact and its version in Postgres, then an indexer picks up new
  `brain_fact_versions` rows by `(fact_id, version)` and upserts the document. Indexing is
  idempotent, so retries are safe and a full reindex is one loop over `brain_facts`.
- **Embedding model:** Bedrock, model ID from config (open, see below).

Agents reach the brain through two read tools, also exposed on the MCP server:
`brain.lookup(type, subject)` (Postgres, exact) and `brain.search(query, subject?)` (OpenSearch).
Both return fact id, version, body, data, owner, reviewed-at and stale flag.

## Citations in answers and cards

Every answer or card that uses a fact cites it, using the existing `Source` model:

```python
Source(system="brain", ref="fact_8c1e…@v3", taught_by="priya")
```

- The ref pins the **version**, so the citation still shows the exact words even after the fact
  changes. Clicking it opens the fact with its history.
- Each use is written to `brain_citations` and to the audit log. That tells owners which facts
  matter, and lets us rank the refresh queue by use.
- A stale fact is quoted with a caveat: "Priya said on 3 Sep that Sam owns payments-api; not
  confirmed since". After a 30-day grace period past `valid_until`, stale facts are left out of
  answers entirely, until someone confirms them.
- If the brain and a system of record disagree, the answer gives the system of record and mentions
  the brain fact as possibly out of date.

## Staleness refresh

A daily Knowledge-agent run (EventBridge schedule) keeps the brain fresh. It only reads and posts
inbox items, so it fits the read-only rule.

1. **Due soon.** Approved facts whose `valid_until` falls in the next 7 days get an inbox
   `question` to their owner: "Still true?" with **Confirm**, **Edit** and **Retire**. Confirm
   writes a new version with `valid_until` pushed out by the type's default; nothing else changes.
2. **Overdue.** Facts past `valid_until` show a stale badge on the Brain screen and in citations.
   The owner gets one reminder a week, not one a day.
3. **Contradicted.** When a connector read disagrees with a fact (the service catalogue names a
   different owner, a runbook URL returns 404), the fact gets a refresh question right away,
   whatever its `valid_until`.
4. **Owner gone.** If a fact's owner leaves the team, its facts go to the team's brain owner for
   reassignment.
5. **Used a lot.** Facts that were cited often in the last 30 days are asked first, so the refresh
   queue starts with what matters.

## Promoting notes to types

Types are added when the data says so, not up front.

1. A weekly report groups recent `note` facts by shape (subject kind plus an LLM label such as
   "deploy window" or "vendor contact").
2. When one shape shows up in 5 or more notes in 30 days, the report proposes a new type with its
   fields and identity key, as a draft for the team's brain owner.
3. Adding the type is a small PR: a Pydantic model and `upgrade()` in the type registry, a
   default valid-until in config, and a test. No SQL migration.
4. A backfill turns matching notes into the new type. Each conversion is a new version of the note
   and goes through review, so a person checks the extracted fields. The original words stay in
   the body.

Changing an existing type follows the same rule: a new `schema_version`, an `upgrade()` from the
previous one, lazy upgrade on read, and an optional backfill. Fields are added as optional first and
made required only after a backfill.

## API sketch

| Method | Path | What it does |
| --- | --- | --- |
| `POST` | `/brain/facts` | Create a draft (from the assistant or the Brain screen) |
| `POST` | `/brain/facts/{id}/submit` | Draft to in review; creates the inbox review item |
| `POST` | `/brain/facts/{id}/review` | Approve, edit or reject (`ReviewDecision`) |
| `POST` | `/brain/facts/{id}/confirm` | Owner confirms it is still true |
| `POST` | `/brain/facts/{id}/retire` | Owner retires it |
| `GET` | `/brain/facts?subject=service:payments-api&type=…` | Exact lookup |
| `GET` | `/brain/search?q=…` | Hybrid search, approved facts only |
| `GET` | `/brain/facts/{id}/versions` | History, for the fact view and time travel |

Live updates reuse the WebSocket envelope: `brain.fact.updated`, `brain.fact.stale`.

## Open decisions (do not assume)

- **Brain owners:** who is the team's default reviewer when a subject has no owner fact.
- **Self-approval:** may a subject's owner approve a fact they taught themselves? Suggested: yes,
  recorded as self-approved; anyone else's fact needs the owner.
- **Systems of record** for ownership and on-call (service catalogue, code owners, PagerDuty or
  similar). The brain should point at them, not copy them.
- **Embedding model** and whether to use OpenSearch's neural search plugin or embed in the API.
- **Default valid-until** per type and the 30-day grace period: proposed values above, all config.
- **Promotion threshold** (5 notes in 30 days) is a starting guess.

## Build order, when we build it

1. Models, type registry with the five types plus `note`, migration, append-only writes, tests.
2. Teach in chat with preview, submit, and inbox review.
3. `brain.lookup` in Postgres and citations on cards and answers.
4. OpenSearch indexer and `brain.search`.
5. Daily refresh run and stale badges.
6. Weekly note-promotion report.
