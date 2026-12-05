# Agent evals

One YAML file per agent with recorded scenarios: connector fixtures in, expected cards out
(kind, urgency band, key phrases in `why`). Every new agent ships with at least five scenarios.

Runner to come (LangSmith or a pytest-based harness, decided with the runtime choice). Until then,
scenario files document the expected behaviour and seed the unit tests.
