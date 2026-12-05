"""The investigate step: after the rules have decided a card, Claude may look a little further.

It runs after ``decide`` and nothing it produces flows back: urgency, kind, sources, the review
draft and emitted events are already fixed. Claude picks from a short list of read-only lookups
(the spec's ``investigate_tools``; for an orchestrator, its questions) inside a budget, and may
return at most three short findings, each resting on results read in this run. Code checks every
finding. The card shows them in one ``findings`` part that is always labelled as Claude's findings,
not checked by rules. Any error means no findings and the card is posted as decided.
Design: ``docs/specialist-agents.md`` section 2a.
"""

import contextvars
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from importlib import resources
from typing import Any

from pydantic import BaseModel
from teamhub_shared import audit
from teamhub_shared.consults import QUESTIONS
from teamhub_shared.llm import ClaudeJSON
from teamhub_shared.models import Card, Source
from teamhub_shared.parts import MAX_PARTS, MAX_TEXT, looks_like_pan, redact_secrets
from teamhub_shared.tools import AgentTools, ToolFailed, ToolRefused

from teamhub_agents.consults import AgentAsk, ConsultRefused

MIN_URGENCY = 60  # the rule for "worth a look": quiet cards cost nothing
MAX_FINDINGS = 3
MAX_CITES = 5
LOOKUP_SECONDS = 5.0  # with less time left than this, no new lookup is started
GRACE_SECONDS = 2.0  # the whole step is cut off this long after its budget
MAX_READ_BACK = 24_000  # characters of results shown to the model in one run

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["call", "finish"]},
        "lookup": {"type": "string", "description": "With call: one of the lookup names"},
        "args": {"type": "string", "description": "With call: the arguments as a JSON object"},
        "findings": {
            "type": "array",
            "description": "With finish: at most three findings; empty if nothing is worth saying",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "One short claim, max 240 chars"},
                    "cites": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Source ids from results of this run, e.g. scm:PR-415",
                    },
                },
                "required": ["text", "cites"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["action", "lookup", "args", "findings"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class Budget:
    calls: int = 6
    seconds: float = 30.0


def _cite(source: Source) -> str:
    return f"{source.system}:{source.ref}"


class Investigator:
    """One agent's investigate step: its lookups, the model and the budget."""

    def __init__(
        self,
        agent: str,
        llm: ClaudeJSON,
        tools: AgentTools | None = None,
        ask: AgentAsk | None = None,
        questions: tuple[str, ...] = (),
        budget: Budget | None = None,
    ) -> None:
        self.agent = agent
        self.llm = llm
        self.tools = tools
        self.ask = ask
        self.budget = budget or Budget()
        self._tools: dict[str, type[BaseModel]] = tools.describe() if tools else {}
        self._questions = {q: QUESTIONS[q].request for q in questions if ask and q in QUESTIONS}

    def lookups(self) -> dict[str, type[BaseModel]]:
        return self._tools | self._questions

    def _read(self, name: str, raw_args: Any, thread: str) -> tuple[Any, list[Source]]:
        """One model-chosen lookup. Returns (data or an error note, the sources it rests on)."""
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) and raw_args.strip() else {}
        except json.JSONDecodeError:
            return {"error": "the arguments were not a JSON object"}, []
        if not isinstance(args, dict):
            return {"error": "the arguments were not a JSON object"}, []
        if name in self._tools and self.tools is not None:
            try:
                result = self.tools.call(name, thread, **args)
            except (ToolRefused, TypeError):  # TypeError: an argument named like a parameter
                return {"error": "refused: check the argument names and values"}, []
            except ToolFailed:
                return {"error": "no answer; treat this as unknown"}, []
            return [i.model_dump(mode="json") for i in result.items], result.sources
        if name in self._questions and self.ask is not None:
            try:
                answer = self.ask(name, thread, **args)
            except (ConsultRefused, TypeError):
                answer = None
            if answer is None:
                return {"error": "no answer; treat this as unknown"}, []
            return answer.model_dump(mode="json", exclude={"sources"}), list(answer.sources)
        # The name is the model's own text: record it only if it looks like a name.
        shown = name if re.fullmatch(r"[A-Za-z0-9_.]{1,60}", name) else "(not a name)"
        audit.record(
            self.agent, "investigate.refused", thread, {"lookup": shown, "why": "unlisted"}
        )
        return {"error": "there is no such lookup"}, []

    def _check(self, raw: Any, seen: dict[str, Source]) -> tuple[dict[str, Any] | None, str]:
        """A finding as card data, or None and why it was dropped."""
        if not isinstance(raw, dict):
            return None, "not a finding"
        text = " ".join(str(raw.get("text") or "").split())
        cites = raw.get("cites")
        if not text:
            return None, "empty"
        if len(text) > MAX_TEXT:
            return None, "too long"
        if looks_like_pan(text) or redact_secrets(text) != text:
            return None, "looks like cardholder data or a credential"
        if "://" in text or "www." in text.lower():
            return None, "contains a link"
        if not isinstance(cites, list) or not cites or len(cites) > MAX_CITES:
            return None, "cites nothing" if not cites else "cites too much"
        if any(c not in seen for c in cites):
            return None, "cites something this run did not read"
        sources = [{"system": seen[c].system, "ref": seen[c].ref} for c in dict.fromkeys(cites)]
        return {"text": text, "sources": sources}, ""

    def run(self, card: Card, facts: dict[str, Any]) -> list[dict[str, Any]]:
        """Findings for this card as ``FindingsPart`` items. Empty on any failure."""
        thread = card.thread_id
        lookups = self.lookups()
        audit.record(
            self.agent,
            "investigate.started",
            thread,
            {
                "calls": self.budget.calls,
                "seconds": self.budget.seconds,
                "lookups": sorted(lookups),
                "model": self.llm.name,
            },
        )
        deadline = time.monotonic() + self.budget.seconds
        seen: dict[str, Source] = {}
        results: list[dict[str, Any]] = []
        calls, read, why, proposed = 0, 0, "finished", []
        prompt = resources.files("teamhub_agents").joinpath("prompts", "investigate.md").read_text()
        draft = card.model_dump(mode="json", include={"title", "why", "urgency", "kind"})
        offered = {name: model.model_json_schema() for name, model in lookups.items()}
        try:
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    why = "out of time"
                    break
                # With little time left there is no room for one more lookup and an answer.
                last = calls >= self.budget.calls or left < LOOKUP_SECONDS
                message = {
                    "agent": self.agent,
                    "card": draft,
                    "facts": facts,
                    "lookups": offered,
                    "calls_left": 0 if last else self.budget.calls - calls,
                    "results": results,
                }
                out = self.llm.json(prompt, json.dumps(message, default=str), SCHEMA, timeout=left)
                if out.get("action") != "call" or last:
                    proposed = out.get("findings") or []
                    why = "finished" if out.get("action") != "call" else "out of budget"
                    break
                calls += 1
                name = str(out.get("lookup") or "")
                data, sources = self._read(name, out.get("args"), thread)
                size = len(json.dumps(data, default=str))
                if read + size > MAX_READ_BACK:
                    data, sources = {"error": "too much to read back; ask for less"}, []
                else:
                    read += size
                seen |= {_cite(s): s for s in sources}
                results.append(
                    {
                        "lookup": name,
                        "args": out.get("args"),
                        "data": data,
                        "sources": [_cite(s) for s in sources],
                    }
                )
        except Exception as exc:  # noqa: BLE001 - any failure means no findings, never no card
            audit.record(self.agent, "investigate.failed", thread, {"error": repr(exc)[:300]})
            return []

        findings: list[dict[str, Any]] = []
        for raw in proposed if isinstance(proposed, list) else []:
            finding, dropped = self._check(raw, seen)
            if finding and len(findings) >= MAX_FINDINGS:
                finding, dropped = None, f"more than {MAX_FINDINGS} findings"
            if finding:
                findings.append(finding)
                audit.record(self.agent, "investigate.finding", thread, finding)
            else:
                audit.record(self.agent, "investigate.dropped", thread, {"why": dropped})
        audit.record(
            self.agent,
            "investigate.ended",
            thread,
            {"calls": calls, "findings": len(findings), "why": why},
        )
        return findings


def look_further(investigator: Investigator | None, card: Card, facts: dict[str, Any]) -> list:
    """Run the step when the agent has it and a rule says the card is worth a look."""
    if investigator is None or card.urgency < MIN_URGENCY or not investigator.lookups():
        return []
    # One wall-clock limit for the whole step, so a slow lookup or model cannot hold up the card,
    # its review or its events. The run keeps this wake's audit context and question budget.
    run = contextvars.copy_context().run
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="investigate")
    future = pool.submit(run, investigator.run, card, facts)
    try:
        return future.result(timeout=investigator.budget.seconds + GRACE_SECONDS)
    except FutureTimeout:
        audit.record(
            investigator.agent,
            "investigate.failed",
            card.thread_id,
            {"error": "over the time limit"},
        )
        return []
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def with_findings(card: Card, findings: list[dict[str, Any]] | None) -> Card:
    """The card with one labelled findings part, or unchanged. Nothing else on the card moves."""
    if not findings:
        return card
    parts = [p.model_dump(mode="json") for p in card.parts]
    if len(parts) >= MAX_PARTS:
        audit.record(card.agent, "investigate.dropped", card.thread_id, {"why": "no room on card"})
        return card
    at = len(parts) - 1 if parts and parts[-1]["type"] == "action_bar" else len(parts)
    parts.insert(at, {"type": "findings", "items": findings[:MAX_FINDINGS]})
    return card.model_copy(
        update={"parts": Card.model_validate({**card.model_dump(), "parts": parts}).parts}
    )
