"""The consult bus: how one agent asks another a typed question.

Today the answer is a direct call inside the worker (decided 2026-12-05); the bus hides that, so
an event transport can replace it when the chat hub agent has to ask across processes.

An answer function gets only the answering agent's own tools: it cannot ask, post or draft, so
questions are one level deep and cannot loop. A missing answer is ``None``, never an error and
never "nothing found": the asker must treat the fact as unknown.
"""

import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from pydantic import BaseModel, ValidationError
from teamhub_shared import audit
from teamhub_shared.consults import QUESTIONS, Question
from teamhub_shared.models import AgentName
from teamhub_shared.tools import AgentTools

from teamhub_agents.spec import AgentSpec

BUS = "consult-bus"  # audit actor when the bus itself refuses or gives up
MAX_PER_RUN = 5
TIMEOUT_SECONDS = 10.0

_asked: ContextVar[list[str] | None] = ContextVar("consults_asked", default=None)


class ConsultRefused(Exception):
    """The agent may not ask this. A bug in the agent or its spec, not a missing answer."""


class AgentAsk:
    """One agent's way to ask: only the questions its spec lists, only about its own team."""

    def __init__(self, bus: "ConsultBus", spec: AgentSpec, team: str) -> None:
        self._bus = bus
        self.spec = spec
        self.team = team

    def __call__(self, question: str, thread_id: str | None = None, **args: Any) -> Any | None:
        return self._bus.ask(self.spec, self.team, question, thread_id, args)


class ConsultBus:
    def __init__(
        self,
        specs: Mapping[AgentName, AgentSpec],
        tools_for: Callable[[AgentSpec, str], AgentTools],
        questions: Mapping[str, Question] | None = None,
    ) -> None:
        self.specs = specs
        self.tools_for = tools_for
        self.questions = QUESTIONS if questions is None else questions

    def for_agent(self, spec: AgentSpec, team: str) -> AgentAsk:
        return AgentAsk(self, spec, team)

    @contextmanager
    def run(self) -> Iterator[None]:
        """One agent run: the per-run question budget starts at zero."""
        token = _asked.set([])
        try:
            yield
        finally:
            _asked.reset(token)

    def ask(
        self, asker: AgentSpec, team: str, name: str, thread_id: str | None, args: dict[str, Any]
    ) -> BaseModel | None:
        who = asker.name.value
        question = self.questions.get(name)

        def refuse(why: str) -> ConsultRefused:
            audit.record(BUS, "consult.refused", thread_id, {"agent": who, "q": name, "why": why})
            return ConsultRefused(f"{who} may not ask {name}: {why}")

        if name not in asker.asks or question is None:
            raise refuse("not on this agent's list of questions")
        try:
            request = question.request.model_validate(args)
        except ValidationError as exc:
            # Arguments are often built from outside data (a service name). Refuse the question,
            # but as a missing answer: a strange value must not cost the team its card.
            refuse(f"bad arguments ({exc.error_count()})")
            return None

        detail = {"q": name, "args": request.model_dump(mode="json")}
        to = question.answered_by.value

        def gave_up(action: str, why: str) -> None:
            audit.record(BUS, action, thread_id, detail | {"asked_by": who, "to": to, "why": why})

        asked = _asked.get()
        if asked is not None:
            if len(asked) >= MAX_PER_RUN:
                gave_up("consult.refused", f"more than {MAX_PER_RUN} questions in one run")
                return None
            asked.append(name)
        audit.record(who, "consult.asked", thread_id, detail | {"to": to})

        answerer = self.specs.get(question.answered_by)
        fn = answerer.answers.get(name) if answerer and answerer.status != "off" else None
        if fn is None:
            gave_up("consult.failed", f"{to} is not answering")
            return None
        started = time.monotonic()
        try:
            raw = fn(self.tools_for(answerer, team), request, thread_id)
            answer = question.answer.model_validate(
                raw.model_dump(mode="json") if isinstance(raw, BaseModel) else raw
            )
        except Exception as exc:  # noqa: BLE001 - any failure is a missing answer for the asker
            gave_up("consult.failed", repr(exc)[:300])
            return None
        if time.monotonic() - started > TIMEOUT_SECONDS:
            gave_up("consult.timeout", f"took longer than {TIMEOUT_SECONDS:.0f}s")
            return None
        sources = [s.ref for s in getattr(answer, "sources", [])][:20]
        audit.record(
            to, "consult.answered", thread_id, {"q": name, "asked_by": who, "sources": sources}
        )
        return answer
