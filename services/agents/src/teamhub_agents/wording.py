"""Real-language words on agent cards, written by Claude (see ``teamhub_shared.llm``).

The agent's rules decide the card (urgency, kind, gates, sources, reviews). The model only rewrites
``title`` and ``why`` and adds a short summary as a text part. Any failure, or text that looks like
cardholder data, keeps the rules' wording, so the agents work the same with no model configured.
"""

import json
import logging
from importlib import resources
from typing import Any

from teamhub_shared import audit
from teamhub_shared.llm import ClaudeJSON, LLMError
from teamhub_shared.models import AgentName, Card
from teamhub_shared.parts import MAX_TEXT, looks_like_pan

log = logging.getLogger(__name__)

WORDING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "At most 80 characters"},
        "why": {"type": "string", "description": "One line, at most 160 characters"},
        "summary": {"type": "string", "description": "Two short sentences, at most 240 characters"},
    },
    "required": ["title", "why", "summary"],
    "additionalProperties": False,
}


def load_prompt(name: str) -> str:
    return resources.files("teamhub_agents").joinpath("prompts", f"{name}.md").read_text()


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def reword(llm: ClaudeJSON | None, agent: AgentName, card: Card, facts: dict[str, Any]) -> Card:
    """The card with the model's words, or the card unchanged if there is no usable answer."""
    if llm is None:
        return card
    draft = card.model_dump(mode="json", include={"title", "why", "urgency", "kind", "parts"})
    message = json.dumps({"agent": agent.value, "draft": draft, "facts": facts}, default=str)
    try:
        out = llm.json(load_prompt("card_wording"), message, WORDING_SCHEMA)
    except LLMError as exc:
        log.warning("card wording failed (%s); keeping the rules' words", exc)
        return card
    title, why, summary = (
        _clip(out.get(k) or "", n) for k, n in (("title", 120), ("why", 200), ("summary", MAX_TEXT))
    )
    if not title or not why or any(looks_like_pan(s) for s in (title, why, summary)):
        log.warning("card wording unusable; keeping the rules' words")
        return card
    data = card.model_dump()
    data.update(title=title, why=why)
    if summary:
        data["parts"] = [{"type": "text", "text": summary}, *data["parts"]]
    worded = Card.model_validate(data)
    audit.record(
        agent,
        "conclude.wording",
        card.thread_id,
        {"model": llm.name, "title": worded.title, "why": worded.why},
    )
    return worded
