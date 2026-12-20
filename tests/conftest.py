import os

os.environ["LANGFUSE_TRACING_ENABLED"] = "false"  # tests never send traces, even if .env has keys
from datetime import datetime
from typing import Any

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.calcom import Attendee, FakeCalClient
from app.scheduling import Scheduler

TZ = "America/New_York"
# A Monday far enough ahead that "now" never catches up with the tests.
DAY = "2030-06-17"


class ScriptedModel(BaseChatModel):
    """Returns pre-written AIMessages in order, so agent flows are testable without an LLM."""

    script: list[AIMessage]
    seen: list[list] = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Any, **kwargs: Any):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        self.seen.append(list(messages))
        msg = self.script.pop(0) if self.script else AIMessage(content="(script finished)")
        return ChatResult(generations=[ChatGeneration(message=msg)])


def call(name: str, args: dict, id: str) -> dict:
    return {"name": name, "args": args, "id": id, "type": "tool_call"}


@pytest.fixture
def cal():
    c = FakeCalClient(timezone=TZ, now=datetime(2030, 1, 1))
    c.seed("Team sync", datetime(2030, 6, 17, 9, 0), 30, Attendee("Sam Lee", "sam@example.com"))
    c.seed("Investor call", datetime(2030, 6, 17, 13, 0), 30, Attendee("Sam Lee", "sam@example.com"))
    c.seed("Design review", datetime(2030, 6, 17, 15, 0), 30, Attendee("Ava Chen", "ava@example.com"))
    return c


@pytest.fixture
def sched(cal):
    return Scheduler(client=cal, timezone=TZ)
