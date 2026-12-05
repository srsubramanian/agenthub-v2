"""Every agent test runs with a release manager who is not the change approver (priya.n), so a
test shows that a hold goes by role (teamhub_shared.approvers), not to the change's approver."""

import pytest
from teamhub_agents.evals import RELEASE_MANAGER
from teamhub_shared.config import get_settings


@pytest.fixture(autouse=True)
def release_manager(monkeypatch):
    monkeypatch.setattr(get_settings(), "release_manager", RELEASE_MANAGER)
    return RELEASE_MANAGER
