"""Models the canvas assistant can use. Both return a raw proposal ``{"summary", "ops"}``; the
server validates it, so a model can be wrong but never unsafe.

- ``ClaudeEditModel``: Claude through :mod:`teamhub_shared.llm`: the Anthropic API locally
  (``ANTHROPIC_API_KEY``), Bedrock in production (``TEAMHUB_BEDROCK_MODEL_ID``).
- ``RuleEditModel``: deterministic keyword rules. Used offline, in tests, and as the fallback when
  no model is configured or a call fails.
"""

import json
import logging
import re
from importlib import resources
from typing import Any, Protocol

from teamhub_shared.config import Settings
from teamhub_shared.llm import ClaudeJSON, LLMError, make_llm
from teamhub_shared.models import AREA_LABELS, Area

log = logging.getLogger(__name__)

Proposal = dict[str, Any]


def load_prompt(name: str) -> str:
    return resources.files("teamhub_api.assistant").joinpath("prompts", f"{name}.md").read_text()


class EditModel(Protocol):
    name: str

    async def propose(self, context: dict[str, Any]) -> Proposal: ...


# --- Offline rules --------------------------------------------------------------------------------

ACTION_WORDS: list[tuple[str, tuple[str, ...], str]] = [
    (
        "hold_release",
        ("hold the release", "hold release", "hold it", "hold this", "stop the release"),
        "hold the release",
    ),
    ("rollback", ("roll back", "rollback", "revert the release"), "roll back"),
    ("page_on_call", ("page ", "wake up", "call the on-call", "escalate to"), "page the on-call"),
    (
        "post_status_update",
        ("post a status", "status update", "tell the stakeholders"),
        "post a status update",
    ),
]
REMOVE_WORDS = ("remove", "delete", "drop", "get rid of", "hide")
MORE_URGENT = ("more urgent", "raise", "bump", "higher", "top", "important")
LESS_URGENT = ("less urgent", "lower", "calm", "not urgent", "deprioriti", "less important")
FAILING = (
    "only fail",
    "only the fail",
    "only failing",
    "just the fail",
    "only problems",
    "only what's failing",
    "only what is failing",
    "failing only",
    "only red",
)
HELP = (
    'I couldn\'t turn that into a change. Try "show only the failing gates", "make this more '
    'urgent", "rename to ...", "move to Pipelines", or "hide cards below 30".'
)


def _area_in(text: str) -> Area | None:
    for area, label in AREA_LABELS.items():
        if label.lower() in text or area.value.replace("_", " ") in text or area.value in text:
            return area
    first_words = {label.split()[0].lower(): area for area, label in AREA_LABELS.items()}
    for word, area in first_words.items():
        if re.search(rf"\b{re.escape(word)}\b", text):
            return area
    return None


def _failing_only(part: dict[str, Any]) -> dict[str, Any] | None:
    if part.get("type") != "status_list":
        return None
    bad = [i for i in part["items"] if i.get("status") in ("fail", "warn")]
    if not bad:
        return None
    return {k: v for k, v in part.items() if v is not None} | {"items": bad}


def _as_table(part: dict[str, Any]) -> dict[str, Any] | None:
    if part.get("type") == "status_list":
        return {
            "type": "table",
            "columns": ["Check", "Status", "Detail"],
            "rows": [[i["label"], i["status"], i.get("detail") or ""] for i in part["items"]],
            "fallback": part.get("fallback"),
        }
    if part.get("type") == "diff":
        return {
            "type": "table",
            "columns": ["Field", "Before", "After"],
            "rows": [
                [r["field"], r.get("before") or "", r.get("after") or ""] for r in part["rows"]
            ],
        }
    return None


class RuleEditModel:
    """Understands a handful of phrasings. Good enough to demo and test the flow offline."""

    name = "rules"

    async def propose(self, context: dict[str, Any]) -> Proposal:
        text = " ".join(context["request"].split())
        low = text.lower()
        selection = context.get("selection") or {}
        cards: list[dict[str, Any]] = context["cards"]
        by_id = {c["id"]: c for c in cards}
        target = by_id.get(selection.get("card_id"))
        part_index = selection.get("part_index")

        for action, words, label in ACTION_WORDS:
            if any(w in low for w in words):
                card = (
                    target
                    or next((c for c in cards if c.get("area") == Area.changes.value), None)
                    or (cards[0] if cards else None)
                )
                if card is None:
                    break
                op = {
                    "op": "request_action",
                    "card_id": card["id"],
                    "action": action,
                    "reason": text[:200],
                }
                return {
                    "summary": f'Drafted a request to {label} for "{card["title"]}". '
                    "It goes to a named approver; nothing happens until they approve.",
                    "ops": [op],
                }

        if target is not None and part_index is not None:
            return self._part(low, target, part_index)
        if target is not None:
            return self._card(text, low, target)
        return self._canvas(low, cards)

    def _part(self, low: str, card: dict[str, Any], index: int) -> Proposal:
        parts = card.get("parts") or []
        if index >= len(parts):
            return {"summary": "That part is no longer on the card.", "ops": []}
        part = parts[index]
        base = {"card_id": card["id"], "index": index}
        if any(w in low for w in FAILING):
            new = _failing_only(part)
            if new:
                return {
                    "summary": "Showed only the failing and warning items.",
                    "ops": [base | {"op": "replace_part", "part": new}],
                }
            return {"summary": "Nothing in that part is failing, so I left it as is.", "ops": []}
        if "table" in low:
            new = _as_table(part)
            if new:
                return {
                    "summary": "Showed that part as a table.",
                    "ops": [base | {"op": "replace_part", "part": new}],
                }
        if any(w in low for w in REMOVE_WORDS):
            return {
                "summary": "Removed that part from the card.",
                "ops": [base | {"op": "remove_part"}],
            }
        return {"summary": HELP, "ops": []}

    def _card(self, text: str, low: str, card: dict[str, Any]) -> Proposal:
        cid = card["id"]
        rename = re.search(
            r"(?:rename|retitle|call it|change the title)(?: it| this| this card)?(?: to)?"
            r"\s*[:\"']?\s*(.+?)[\"']?$",
            text,
            re.IGNORECASE,
        )
        if rename and rename.group(1).strip():
            title = rename.group(1).strip()[:120]
            return {
                "summary": f'Renamed the card to "{title}".',
                "ops": [{"op": "set_title", "card_id": cid, "title": title}],
            }
        number = re.search(r"urgency (?:to |of |at )?(\d{1,3})", low)
        if number:
            value = max(0, min(100, int(number.group(1))))
            return {
                "summary": f"Set urgency to {value}.",
                "ops": [{"op": "set_urgency", "card_id": cid, "urgency": value}],
            }
        note = re.search(
            r"(?:add a note|add note|note|add a callout|callout)[:\s]+(.+)", text, re.IGNORECASE
        )
        if note:
            body = note.group(1).strip()[:280]
            return {
                "summary": "Added a callout to the card.",
                "ops": [
                    {
                        "op": "add_part",
                        "card_id": cid,
                        "part": {"type": "callout", "tone": "info", "text": body},
                    }
                ],
            }
        if any(w in low for w in FAILING):
            for i, part in enumerate(card.get("parts") or []):
                new = _failing_only(part)
                if new:
                    return {
                        "summary": "Showed only the failing and warning items.",
                        "ops": [{"op": "replace_part", "card_id": cid, "index": i, "part": new}],
                    }
            return {"summary": "Nothing on this card is failing.", "ops": []}
        if "table" in low:
            for i, part in enumerate(card.get("parts") or []):
                new = _as_table(part)
                if new:
                    return {
                        "summary": "Showed the list as a table.",
                        "ops": [{"op": "replace_part", "card_id": cid, "index": i, "part": new}],
                    }
        if "move" in low:
            area = _area_in(low)
            if area and area.value != card.get("area"):
                return {
                    "summary": f"Moved the card to {AREA_LABELS[area]}.",
                    "ops": [{"op": "set_area", "card_id": cid, "area": area.value}],
                }
        if any(w in low for w in LESS_URGENT):
            value = max(0, card["urgency"] - 20)
            return {
                "summary": f"Lowered urgency from {card['urgency']} to {value}.",
                "ops": [{"op": "set_urgency", "card_id": cid, "urgency": value}],
            }
        if any(w in low for w in MORE_URGENT):
            value = min(100, card["urgency"] + 20)
            return {
                "summary": f"Raised urgency from {card['urgency']} to {value}.",
                "ops": [{"op": "set_urgency", "card_id": cid, "urgency": value}],
            }
        if any(w in low for w in REMOVE_WORDS) or "dismiss" in low:
            return {
                "summary": "Hid the card from the canvas.",
                "ops": [{"op": "hide_card", "card_id": cid}],
            }
        return {"summary": HELP, "ops": []}

    def _canvas(self, low: str, cards: list[dict[str, Any]]) -> Proposal:
        visible = [c for c in cards if not c.get("hidden")]
        if any(w in low for w in ("show all", "show everything", "unhide", "bring back")):
            hidden = [c for c in cards if c.get("hidden")]
            return {
                "summary": f"Brought back {len(hidden)} hidden card(s)."
                if hidden
                else "No cards are hidden.",
                "ops": [{"op": "show_card", "card_id": c["id"]} for c in hidden],
            }
        if any(w in low for w in REMOVE_WORDS):
            below = re.search(r"(?:below|under|less than|lower than)\s+(\d{1,3})", low)
            if below or "calm" in low or "quiet" in low or "low urgency" in low:
                limit = int(below.group(1)) if below else 40
                hits = [c for c in visible if c["urgency"] < limit and not c.get("pinned")]
                return {
                    "summary": f"Hid {len(hits)} card(s) with urgency below {limit}."
                    if hits
                    else f"No unpinned cards are below {limit}.",
                    "ops": [{"op": "hide_card", "card_id": c["id"]} for c in hits],
                }
            area = _area_in(low)
            if area:
                hits = [c for c in visible if c.get("area") == area.value and not c.get("pinned")]
                return {
                    "summary": f"Hid {len(hits)} card(s) in {AREA_LABELS[area]}.",
                    "ops": [{"op": "hide_card", "card_id": c["id"]} for c in hits],
                }
        return {"summary": HELP, "ops": []}


# --- Claude (Anthropic API locally, Bedrock in production) ---------------------------------------

# Structured outputs need a closed schema, and op_schema is open-ended (parts), so each op comes
# back as a JSON string. The server parses and validates every op (parse_ops), so a wrong op is
# dropped, never applied.
PROPOSAL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "One sentence: what you changed"},
        "ops": {
            "type": "array",
            "description": "At most 10 changes",
            "items": {"type": "string", "description": "One op, a JSON object matching op_schema"},
        },
    },
    "required": ["summary", "ops"],
    "additionalProperties": False,
}


def decode_ops(raw: list[Any]) -> list[Any]:
    """Each op arrives as a JSON string. Keep what parses; the server validates the rest."""
    ops: list[Any] = []
    for item in raw:
        if isinstance(item, dict):
            ops.append(item)
            continue
        try:
            ops.append(json.loads(item))
        except (TypeError, json.JSONDecodeError):
            ops.append({"op": "unparseable", "raw": str(item)[:200]})
    return ops


class ClaudeEditModel:
    """Claude with structured output. Falls back to the rules if a call fails."""

    def __init__(self, llm: ClaudeJSON, fallback: EditModel | None = None) -> None:
        self.llm = llm
        self.name = llm.name
        self.fallback = fallback or RuleEditModel()
        self.prompt = load_prompt("canvas_edit")

    async def propose(self, context: dict[str, Any]) -> Proposal:
        try:
            result = await self.llm.ajson(
                self.prompt, json.dumps(context, default=str), PROPOSAL_SCHEMA
            )
        except LLMError as exc:
            log.warning("canvas edit model failed (%s); using rules", exc)
            proposal = await self.fallback.propose(context)
            return proposal | {"model": f"{self.fallback.name} (model unavailable)"}
        return {
            "summary": str(result.get("summary") or ""),
            "ops": decode_ops(list(result.get("ops") or [])),
        }


def choose_model(settings: Settings) -> EditModel:
    """Claude when a provider is configured (see teamhub_shared.llm), otherwise the rules."""
    llm = make_llm(settings)
    model: EditModel = ClaudeEditModel(llm) if llm else RuleEditModel()
    log.info("canvas assistant model: %s", model.name)
    return model
