"""Process-wide dependencies: the store and the canvas assistant, chosen from settings."""

from typing import Annotated

from fastapi import Depends, Header
from langgraph.checkpoint.memory import InMemorySaver
from teamhub_shared.config import get_settings

from teamhub_api.assistant.graph import Assistant
from teamhub_api.assistant.models import choose_model
from teamhub_api.store import Store, get_store

_assistant: Assistant | None = None


def get_assistant() -> Assistant:
    global _assistant
    if _assistant is None:
        _assistant = Assistant(choose_model(get_settings()), InMemorySaver())
    return _assistant


def set_assistant(assistant: Assistant | None) -> None:
    global _assistant
    _assistant = assistant


def current_user(x_teamhub_user: Annotated[str, Header()] = "anonymous") -> str:
    """Stand-in for the portal's SSO identity. Do not ship the header to production."""
    return x_teamhub_user


StoreDep = Annotated[Store, Depends(get_store)]
AssistantDep = Annotated[Assistant, Depends(get_assistant)]
UserDep = Annotated[str, Depends(current_user)]
