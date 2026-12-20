"""Metrics and the monitor endpoints. Tracing export itself is Langfuse's code; here we check
what we add: run/tool/model metrics, cal.com request metrics, the cache collector, and the
span filter that decides which spans go to Langfuse."""

from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from prometheus_client import REGISTRY
from starlette.testclient import TestClient

from app import telemetry
from app.agent import build_agent
from app.cache import CachedCalClient
from app.db import Database
from tests.conftest import DAY, ScriptedModel, call


@pytest.fixture(autouse=True)
def no_langfuse(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    telemetry.setup()


def value(name: str, **labels) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


def test_agent_run_and_tools_are_counted(sched):
    runs, tools = value("agent_runs_total", mode="live", outcome="ok"), value("tool_calls_total", mode="live", tool="list_events", outcome="ok")
    model = ScriptedModel(script=[
        AIMessage(content="", tool_calls=[call("list_events", {"start_date": DAY, "end_date": DAY}, "a")]),
        AIMessage(content="You have three meetings."),
    ])
    agent = build_agent(sched, model, checkpointer=InMemorySaver())
    agent.invoke({"messages": [{"role": "user", "content": "today?"}]}, {"configurable": {"thread_id": "m1"}})
    assert value("agent_runs_total", mode="live", outcome="ok") == runs + 1
    assert value("tool_calls_total", mode="live", tool="list_events", outcome="ok") == tools + 1


def test_pause_for_confirmation_is_not_an_error(sched):
    paused = value("agent_runs_total", mode="live", outcome="paused") + value("agent_runs_total", mode="live", outcome="ok")
    errors = value("agent_runs_total", mode="live", outcome="error")
    model = ScriptedModel(script=[AIMessage(content="", tool_calls=[call("book_meeting", {
        "start": f"{DAY}T10:00", "attendee_name": "Jo", "attendee_email": "jo@acme.com"}, "b")])])
    agent = build_agent(sched, model, checkpointer=InMemorySaver())
    agent.invoke({"messages": [{"role": "user", "content": "book"}]}, {"configurable": {"thread_id": "m2"}})
    assert value("agent_runs_total", mode="live", outcome="error") == errors
    assert value("agent_runs_total", mode="live", outcome="paused") + value("agent_runs_total", mode="live", outcome="ok") == paused + 1


def test_cal_com_requests_are_measured_with_templated_endpoints(monkeypatch):
    monkeypatch.setenv("CAL_API_BASE", "http://localhost:8099/v2")
    before = value("calcom_requests_total", method="POST", endpoint="/bookings/{uid}/cancel", status="200")
    span = SimpleNamespace(start_time=None, is_recording=lambda: False)
    req = SimpleNamespace(method=b"POST", url=httpx.URL("http://localhost:8099/v2/bookings/abc123/cancel"), extensions={})
    telemetry._on_request(span, req)
    telemetry._on_response(span, req, SimpleNamespace(status_code=200))
    # Other hosts (e.g. the model provider) are ignored.
    telemetry._on_response(span, SimpleNamespace(method=b"POST", url=httpx.URL("https://api.openai.com/v1/x"), extensions={}),
                           SimpleNamespace(status_code=200))
    assert value("calcom_requests_total", method="POST", endpoint="/bookings/{uid}/cancel", status="200") == before + 1


def test_only_cal_calls_made_by_the_agent_go_to_langfuse():
    def span(scope, trace_id, attrs):
        return SimpleNamespace(instrumentation_scope=SimpleNamespace(name=scope), context=SimpleNamespace(trace_id=trace_id),
                               attributes=attrs, name="x", resource=SimpleNamespace(attributes={}))
    tracker, httpx_scope = telemetry._AgentTraceTracker(), "opentelemetry.instrumentation.httpx"
    tracker.on_start(span("langfuse-sdk", 1, {}))  # an agent run in trace 1
    assert telemetry._export_to_langfuse(span(httpx_scope, 1, {"calcom.endpoint": "/slots"}))
    assert not telemetry._export_to_langfuse(span(httpx_scope, 2, {"calcom.endpoint": "/bookings"}))  # sync, page load
    assert not telemetry._export_to_langfuse(span(httpx_scope, 1, {}))  # not cal.com


def test_metrics_and_monitor_endpoints(cal):
    cache = CachedCalClient(cal, Database(), clock=lambda: datetime(2030, 6, 10, tzinfo=UTC))
    cache.sync()
    telemetry.watch_cache(cache)
    app = FastAPI()
    app.include_router(telemetry.router)
    c = TestClient(app)
    text = c.get("/metrics").text
    assert "calendar_cache_bookings" in text and "agent_runs_total" in text
    s = c.get("/api/monitor").json()
    assert s["cache"]["bookings"] == 3 and s["cache"]["sync_age_s"] is not None
    assert "Monitor" in c.get("/monitor").text


def test_test_mode_runs_are_labelled_and_kept_out_of_the_monitor(sched):
    live_before = telemetry.summary()["agent"]["runs"]
    test_before = value("agent_runs_total", mode="test", outcome="ok")
    agent = build_agent(sched, ScriptedModel(script=[AIMessage(content="Hi.")]), checkpointer=InMemorySaver())
    agent.invoke({"messages": [{"role": "user", "content": "hi"}]},
                 {"configurable": {"thread_id": "t"}, "metadata": {"cal_mode": "test"}})
    assert value("agent_runs_total", mode="test", outcome="ok") == test_before + 1
    s = telemetry.summary()
    assert s["agent"]["runs"] == live_before and s["test_mode_runs"] >= 1
