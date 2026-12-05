"""Claude writes the words on agent cards; the rules still decide the card."""

from langgraph.checkpoint.memory import InMemorySaver
from teamhub_agents.context import context_for
from teamhub_agents.graphs import briefing, release
from teamhub_agents.specs import BY_NAME
from teamhub_shared import audit
from teamhub_shared.connectors.fake import demo_systems
from teamhub_shared.llm import LLMError
from teamhub_shared.models import AgentName


class FakeLLM:
    name = "fake:claude"

    def __init__(self, answer=None, error: bool = False):
        self.answer = answer or {
            "title": "Settlement release at risk: main is red",
            "why": "The release window opens soon and the last pipeline run failed.",
            "summary": "Main failed overnight. A named approver decides whether to hold it.",
        }
        self.error = error
        self.messages: list[str] = []

    def json(self, system, user, schema):
        self.messages.append(user)
        if self.error:
            raise LLMError("down")
        return self.answer


CFG = {"configurable": {"thread_id": "CHG-1042"}}


def _release(llm):
    graph = release.build_graph(
        context_for(BY_NAME[AgentName.release], demo_systems(), llm=llm)
    ).compile(checkpointer=InMemorySaver())
    return graph.invoke({"team": "payments-core", "thread_id": "CHG-1042"}, CFG)


def test_model_words_land_on_the_card_and_rules_keep_the_decision():
    sink = audit.MemoryAuditSink()
    audit.set_sink(sink)
    llm = FakeLLM()
    out = _release(llm)
    (card,) = out["cards"]
    assert card.title == "Settlement release at risk: main is red"
    assert card.why.startswith("The release window")
    assert [p.type for p in card.parts][:3] == ["text", "countdown", "status_list"]
    assert card.urgency == 85  # decided by the rules, not the model
    assert out["__interrupt__"][0].value["action"] == "hold_release"
    assert "conclude.wording" in [e.action for e in sink.entries]
    assert "CHG-1042" in llm.messages[0]


def test_model_failure_keeps_the_rules_words():
    out = _release(FakeLLM(error=True))
    (card,) = out["cards"]
    assert card.title.startswith("CHG-1042")
    assert [p.type for p in card.parts][:2] == ["countdown", "status_list"]


def test_cardholder_looking_text_is_rejected():
    answer = {"title": "Card 4111 1111 1111 1111 failed", "why": "x", "summary": "y"}
    out = _release(FakeLLM(answer))
    assert out["cards"][0].title.startswith("CHG-1042")


def test_long_words_are_clipped_to_the_card_frame():
    answer = {"title": "t" * 300, "why": "w" * 300, "summary": "s " * 400}
    out = _release(FakeLLM(answer))
    card = out["cards"][0]
    assert len(card.title) <= 120 and len(card.why) <= 200
    assert card.parts[0].type == "text" and len(card.parts[0].text) <= 280
    assert card.part_issues == []


def test_briefing_uses_the_model_too():
    graph = briefing.build_graph(
        context_for(BY_NAME[AgentName.briefing], demo_systems(), llm=FakeLLM())
    ).compile(checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "briefing:payments-core:2026-12-05"}}
    out = graph.invoke(
        {"team": "payments-core", "thread_id": "briefing:payments-core:2026-12-05"}, cfg
    )
    assert out["cards"][0].parts[0].type == "text"
