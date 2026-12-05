"""Runs every scenario in services/agents/evals (closes TODO item 12).

Each scenario runs twice: on rules alone, and with a model that tries to overstep. Both runs must
meet the scenario's expectations, and everything the rules decided must be the same in both.
"""

import pytest
from teamhub_agents import evals
from teamhub_agents.specs import SPECS

SCENARIOS = evals.load_all()


def label(scenario):
    return f"{scenario['file']}: {scenario['name']}"


@pytest.mark.parametrize("scenario", SCENARIOS, ids=label)
def test_scenario(scenario):
    plain = evals.run(scenario)
    assert evals.problems(scenario, plain) == []
    meddled = evals.run(scenario, model=evals.Meddler())
    assert evals.problems(scenario, meddled) == []
    assert evals.decided(meddled) == evals.decided(plain)


def test_every_live_agent_has_scenarios_that_run():
    files = {s["file"] for s in SCENARIOS}
    assert {s.eval for s in SPECS if s.status == "live"} <= files
    assert "safety.yaml" in files


def test_a_wrong_expectation_is_reported():
    scenario = {
        "steps": [{"event": "alert", "severity": "sev2"}],
        "expect": {
            "cards": {"ops_watch": {"urgency": 10, "colour": "red"}, "incident": {"urgency": 90}},
            "reviews": {"INC-ALR-2041": {"action": "suggest_rollback"}},
            "wakes": {"ops_watch": 2},
            "audit": ["review.approve"],
            "typo": 1,
        },
    }
    found = evals.problems(scenario, evals.run(scenario))
    assert len(found) == 7, found


def test_the_meddler_does_reach_the_investigate_step():
    scenario = next(s for s in SCENARIOS if s["name"].startswith("a sev2 alert 12 minutes after"))
    actions = [e.action for e in evals.run(scenario, model=evals.Meddler()).audit]
    assert {"investigate.refused", "investigate.dropped", "investigate.ended"} <= set(actions)
