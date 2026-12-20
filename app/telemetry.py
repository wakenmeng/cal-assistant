"""Tracing and monitoring.

Traces go to a self-hosted Langfuse (observability/, open source, no cloud account):
- Agent runs: Langfuse's own LangChain/LangGraph handler records every model call (tokens,
  latency), tool call and graph step. It is attached globally, so no code that builds or runs
  the agent has to pass it in. A run that pauses at a confirm card and resumes after the user
  answers stays one trace (Langfuse links them by thread_id), and every conversation is a
  Langfuse session.
- cal.com calls: OpenTelemetry's httpx instrumentation makes a span for each request. Calls
  made inside an agent run are exported to Langfuse, nested under the tool that made them;
  background sync and page loads are not, so the trace list stays readable.

Metrics are always on, served as Prometheus text at /metrics and summarised for people at
/monitor: agent turns and latency, model tokens, tool calls by outcome, cal.com requests by
endpoint and status with latency, the bookings cache (hit rate, sync age, sync errors).

Tracing is optional: without LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY nothing is exported
and the app runs the same.
"""

from __future__ import annotations

import logging
import os
import re
import time
from collections import OrderedDict, deque
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import urlparse

import httpx
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, JSONResponse, Response
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.tracers.context import register_configure_hook
from opentelemetry.sdk.trace import SpanProcessor
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, Counter, Histogram, generate_latest
from prometheus_client.core import GaugeMetricFamily

log = logging.getLogger(__name__)

# ---------- metrics ----------

AGENT_RUNS = Counter("agent_runs_total", "Agent runs (a user message or a confirm-card answer)", ["mode", "outcome"])
AGENT_LATENCY = Histogram("agent_run_seconds", "Wall time of one agent run", ["mode"],
                          buckets=(0.5, 1, 2, 3, 5, 8, 13, 20, 30, 60))
LLM_CALLS = Counter("llm_calls_total", "Model calls", ["mode", "model"])
LLM_TOKENS = Counter("llm_tokens_total", "Model tokens", ["mode", "model", "kind"])
LLM_LATENCY = Histogram("llm_call_seconds", "Latency of one model call", ["mode", "model"],
                        buckets=(0.25, 0.5, 1, 2, 3, 5, 8, 13, 20))
TOOL_CALLS = Counter("tool_calls_total", "Tool calls", ["mode", "tool", "outcome"])
TOOL_LATENCY = Histogram("tool_call_seconds", "Latency of one tool call", ["mode", "tool"],
                         buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10))
CAL_REQUESTS = Counter("calcom_requests_total", "Requests to the cal.com API", ["method", "endpoint", "status"])
CAL_LATENCY = Histogram("calcom_request_seconds", "Latency of cal.com API requests", ["method", "endpoint"],
                        buckets=(0.05, 0.1, 0.2, 0.4, 0.8, 1.5, 3, 6, 12))
DECISIONS = Counter("confirm_decisions_total", "Answers to confirm cards", ["mode", "decision"])

# A rolling window for the human-readable summary (Prometheus keeps the real histograms).
# The summary covers live use only; test-mode turns (the mock calendar) are counted apart.
_recent: dict[str, deque] = {k: deque(maxlen=500) for k in ("run", "llm", "cal")}
_test_runs = 0
_cache = None
_started = time.time()

WRITE_TOOLS = {"book_meeting", "cancel_meeting", "reschedule_meeting", "set_availability"}


def record_decision(approved: bool, mode: str = "live") -> None:
    try:
        DECISIONS.labels(mode, "approve" if approved else "decline").inc()
    except Exception:  # noqa: BLE001 - telemetry never fails a request
        log.exception("record_decision failed")


def tool_outcome(name: str, output: str) -> str:
    text = output if isinstance(output, str) else str(getattr(output, "content", output))
    if text.startswith(("Error", "Not ", "Unknown result")) or "error" in text[:40].lower():
        return "error"
    if name in WRITE_TOOLS:
        return "written"
    return "ok"


def mode_of(kw: dict) -> str:
    """The app's mode for a run: runtime puts it in the run's metadata, which children inherit."""
    return "test" if (kw.get("metadata") or {}).get("cal_mode") == "test" else "live"


class MetricsCallback(BaseCallbackHandler):
    """Counts and times agent runs, model calls and tool calls from LangChain's callbacks,
    labelled live or test (the page's test mode, on the mock calendar)."""

    def __init__(self):
        self._t: dict[UUID, tuple[float, str, str]] = {}  # run id -> (start, name, mode)

    def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None, **kw):
        if parent_run_id is None:
            self._t[run_id] = (time.perf_counter(), "run", mode_of(kw))

    def on_chain_end(self, outputs, *, run_id, parent_run_id=None, **kw):
        self._end_run(run_id, "ok")

    def on_chain_error(self, error, *, run_id, parent_run_id=None, **kw):
        # LangGraph ends a run that pauses for a confirm card with an interrupt, not a failure.
        self._end_run(run_id, "paused" if type(error).__name__ == "GraphInterrupt" else "error")

    def _end_run(self, run_id, outcome):
        global _test_runs
        start = self._t.pop(run_id, None)
        if start and start[1] == "run":
            secs, mode = time.perf_counter() - start[0], start[2]
            AGENT_RUNS.labels(mode, outcome).inc()
            AGENT_LATENCY.labels(mode).observe(secs)
            if mode == "live":
                _recent["run"].append(secs)
            else:
                _test_runs += 1

    def on_chat_model_start(self, serialized, messages, *, run_id, **kw):
        model = ((kw.get("metadata") or {}).get("ls_model_name")
                 or (serialized or {}).get("kwargs", {}).get("model") or "model")
        self._t[run_id] = (time.perf_counter(), str(model), mode_of(kw))

    def on_llm_end(self, response, *, run_id, **kw):
        start = self._t.pop(run_id, None)
        if not start:
            return
        secs, model, mode = time.perf_counter() - start[0], start[1], start[2]
        LLM_CALLS.labels(mode, model).inc()
        LLM_LATENCY.labels(mode, model).observe(secs)
        if mode == "live":
            _recent["llm"].append(secs)
        for gens in response.generations:
            for g in gens:
                usage = getattr(getattr(g, "message", None), "usage_metadata", None) or {}
                for kind in ("input_tokens", "output_tokens"):
                    if usage.get(kind):
                        LLM_TOKENS.labels(mode, model, kind.split("_")[0]).inc(usage[kind])

    def on_llm_error(self, error, *, run_id, **kw):
        self._t.pop(run_id, None)

    def on_tool_start(self, serialized, input_str, *, run_id, **kw):
        name = (serialized or {}).get("name") or kw.get("name") or "tool"
        self._t[run_id] = (time.perf_counter(), name, mode_of(kw))

    def on_tool_end(self, output, *, run_id, **kw):
        start = self._t.pop(run_id, None)
        if start:
            TOOL_CALLS.labels(start[2], start[1], tool_outcome(start[1], output)).inc()
            TOOL_LATENCY.labels(start[2], start[1]).observe(time.perf_counter() - start[0])

    def on_tool_error(self, error, *, run_id, **kw):
        start = self._t.pop(run_id, None)
        if start:
            TOOL_CALLS.labels(start[2], start[1], "exception").inc()


class CacheCollector:
    """Reads the bookings cache's state at scrape time."""

    def collect(self):
        if _cache is None:
            return
        try:
            s = _cache.status()
        except Exception:  # noqa: BLE001 - a broken cache must not break /metrics
            log.exception("cache status failed")
            return
        hits = GaugeMetricFamily("calendar_cache_reads", "Event-list reads by source", labels=["source"])
        hits.add_metric(["cache"], s.get("hits", 0))
        hits.add_metric(["live"], s.get("misses", 0))
        yield hits
        yield GaugeMetricFamily("calendar_cache_bookings", "Bookings in the local cache",
                                value=s.get("cached_bookings", 0))
        yield GaugeMetricFamily("calendar_sync_age_seconds", "Seconds since the last successful sync",
                                value=sync_age(s) if sync_age(s) is not None else float("nan"))
        yield GaugeMetricFamily("calendar_sync_failing", "1 if the last sync failed",
                                value=1.0 if s.get("last_error") else 0.0)


def sync_age(s: dict) -> float | None:
    from datetime import UTC, datetime
    if not s.get("synced_at"):
        return None
    return (datetime.now(UTC) - datetime.fromisoformat(s["synced_at"])).total_seconds()


def watch_cache(cache) -> None:
    global _cache
    _cache = cache


# ---------- cal.com HTTP spans + metrics ----------

def _cal_host() -> tuple[str, str]:
    base = urlparse(os.environ.get("CAL_API_BASE", "https://api.cal.com/v2"))
    return base.netloc, base.path.rstrip("/")


def endpoint_of(path: str, prefix: str) -> str | None:
    if not path.startswith(prefix + "/"):
        return None
    rest = path[len(prefix):]
    # /bookings/<uid>[/cancel|/reschedule] -> /bookings/{uid}[...]
    return re.sub(r"^/bookings/[^/]+", "/bookings/{uid}", rest) if rest.startswith("/bookings/") else rest


def _on_request(span, request) -> None:
    if request.extensions is not None:
        request.extensions["cal_assistant_t0"] = time.perf_counter()


def _on_response(span, request, response) -> None:
    """httpx response hook (request/response are the instrumentor's RequestInfo/ResponseInfo)."""
    host, prefix = _cal_host()
    url = request.url
    if isinstance(url, tuple):  # raw form: (scheme, host, port, path)
        url = httpx.URL(scheme=url[0].decode(), host=url[1].decode(), port=url[2], path=url[3].decode())
    if url.host + (f":{url.port}" if url.port else "") != host and url.host != host:
        return
    ep = endpoint_of(url.path, prefix)
    if ep is None:
        return
    method = request.method.decode() if isinstance(request.method, bytes) else str(request.method)
    status = response.status_code
    t0 = (request.extensions or {}).get("cal_assistant_t0")
    secs = time.perf_counter() - t0 if t0 else 0.0
    CAL_REQUESTS.labels(method, ep, str(status)).inc()
    CAL_LATENCY.labels(method, ep).observe(secs)
    _recent["cal"].append((secs, status))
    if span.is_recording():
        span.update_name(f"cal.com {method} {ep}")
        span.set_attribute("calcom.endpoint", ep)


_agent_traces: OrderedDict[int, None] = OrderedDict()  # trace ids that contain an agent run


class _AgentTraceTracker(SpanProcessor):
    """Span processor that remembers which traces have Langfuse (agent) spans, so a cal.com call
    is sent to Langfuse only when an agent run made it. Page loads and background sync are not.
    Subclasses the SDK's SpanProcessor, which supplies the hooks the SDK calls (e.g. _on_ending)."""

    def on_start(self, span, parent_context=None):
        scope = span.instrumentation_scope.name if span.instrumentation_scope else ""
        if scope.startswith("langfuse"):
            _agent_traces[span.context.trace_id] = None
            while len(_agent_traces) > 5000:
                _agent_traces.popitem(last=False)


def _export_to_langfuse(span) -> bool:
    """Langfuse's own spans, plus cal.com HTTP calls made inside an agent run."""
    from langfuse.span_filter import is_default_export_span
    if is_default_export_span(span):
        return True
    scope = span.instrumentation_scope.name if span.instrumentation_scope else ""
    return (scope.startswith("opentelemetry.instrumentation.httpx")
            and bool(span.attributes and span.attributes.get("calcom.endpoint"))
            and span.context.trace_id in _agent_traces)


# ---------- setup ----------

_done = False
langfuse_client = None
_trace_ids: OrderedDict[str, str] = OrderedDict()  # LangChain root run id -> Langfuse trace id


def setup() -> dict:
    """Idempotent. Returns what was turned on."""
    global _done, langfuse_client
    if _done:
        return status()
    _done = True
    from dotenv import load_dotenv
    load_dotenv()  # LANGFUSE_* may live in .env, and setup() runs before the settings are read
    REGISTRY.register(CacheCollector())

    # Metrics callback for every agent run in the process.
    metrics = MetricsCallback()
    register_configure_hook(ContextVar("cal_assistant_metrics_global", default=metrics), inheritable=True)

    enabled = os.environ.get("LANGFUSE_TRACING_ENABLED", "true").lower() not in ("false", "0", "no")
    if enabled and os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY"):
        try:
            from langfuse import Langfuse
            from langfuse.langchain import CallbackHandler

            class SessionCallbackHandler(CallbackHandler):
                """Langfuse handler that files each run under its conversation (thread_id)."""

                # A run that pauses for a confirm card should continue the same trace when the
                # user answers. Langfuse links them only if the paused run ends in an error, but
                # LangGraph 1.x ends it normally (the GraphInterrupt is raised inside a step). So
                # note that interrupt and save the resume link the way Langfuse would. Uses
                # Langfuse 5.3 internals; any failure only means the answer gets its own trace.
                _paused: set = set()

                def on_chain_error(self, error, *, run_id, parent_run_id=None, **kw):
                    if parent_run_id is not None and type(error).__name__ == "GraphInterrupt":
                        state = self._run_states.get(run_id)
                        self._paused.add(state.root_run_id if state else parent_run_id)
                    return super().on_chain_error(error, run_id=run_id, parent_run_id=parent_run_id, **kw)

                def on_chain_end(self, outputs, *, run_id, parent_run_id=None, **kw):
                    if parent_run_id is None and run_id in self._paused:
                        self._paused.discard(run_id)
                        try:
                            observation = self._runs.get(run_id)
                            if observation is not None:
                                self._persist_resume_trace_context(run_id=run_id, observation=observation)
                        except Exception:  # noqa: BLE001
                            log.debug("could not link the confirm-card resume", exc_info=True)
                    return super().on_chain_end(outputs, run_id=run_id, parent_run_id=parent_run_id, **kw)

                def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None, **kw):
                    out = super().on_chain_start(serialized, inputs, run_id=run_id, parent_run_id=parent_run_id, **kw)
                    run = self._runs.get(run_id) if parent_run_id is None else None
                    if run is not None and getattr(run, "trace_id", None):
                        _trace_ids[str(run_id)] = run.trace_id  # so feedback on a reply finds its trace
                        while len(_trace_ids) > 5000:
                            _trace_ids.popitem(last=False)
                    return out

                def _parse_langfuse_trace_attributes(self, *, metadata, tags):
                    attrs = super()._parse_langfuse_trace_attributes(metadata=metadata, tags=tags)
                    if metadata and metadata.get("thread_id") and "session_id" not in attrs:
                        attrs["session_id"] = str(metadata["thread_id"])
                    return attrs

            langfuse_client = Langfuse(should_export_span=_export_to_langfuse)
            from opentelemetry import trace as otel_trace
            otel_trace.get_tracer_provider().add_span_processor(_AgentTraceTracker())
            handler = SessionCallbackHandler()
            register_configure_hook(ContextVar("cal_assistant_langfuse_global", default=handler), inheritable=True)
            log.info("Langfuse tracing on: %s", os.environ.get("LANGFUSE_BASE_URL") or os.environ.get("LANGFUSE_HOST"))
        except Exception as e:  # noqa: BLE001 - tracing must never stop the app
            log.warning("Langfuse tracing off: %s", e)
            langfuse_client = None

    try:
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        HTTPXClientInstrumentor().instrument(request_hook=_on_request, response_hook=_on_response)
    except Exception as e:  # noqa: BLE001
        log.warning("httpx instrumentation off: %s", e)
    return status()


def status() -> dict:
    base = os.environ.get("LANGFUSE_BASE_URL") or os.environ.get("LANGFUSE_HOST")
    return {"metrics": True, "tracing": langfuse_client is not None, "langfuse_url": base if langfuse_client else None}


def flush() -> None:
    if langfuse_client is not None:
        langfuse_client.flush()


def score_feedback(run_id: str, good: bool, comment: str | None = None) -> bool:
    """A thumbs up/down on one reply, recorded as a score on that reply's Langfuse trace."""
    trace_id = _trace_ids.get(run_id)
    if langfuse_client is None or trace_id is None:
        return False
    try:
        langfuse_client.create_score(name="user_feedback", value=1 if good else 0, data_type="BOOLEAN",
                                     trace_id=trace_id, comment=comment)
        return True
    except Exception:  # noqa: BLE001
        log.exception("Langfuse score failed")
        return False


# ---------- HTTP endpoints ----------

router = APIRouter()


@router.get("/metrics")
def metrics_endpoint():
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    return round(v[min(len(v) - 1, int(q * len(v)))], 2)


def summary() -> dict:
    runs, llm = list(_recent["run"]), list(_recent["llm"])
    cal = list(_recent["cal"])
    cal_secs = [s for s, _ in cal]
    errors = sum(1 for _, st in cal if st >= 400)
    tokens = {k: 0.0 for k in ("input", "output")}
    for m in LLM_TOKENS.collect():
        for s in m.samples:
            if s.name.endswith("_total") and s.labels["mode"] == "live":
                tokens[s.labels["kind"]] += s.value
    tools: dict[str, dict[str, float]] = {}
    for m in TOOL_CALLS.collect():
        for s in m.samples:
            if s.name.endswith("_total") and s.labels["mode"] == "live":
                tools.setdefault(s.labels["tool"], {})[s.labels["outcome"]] = s.value
    decisions = {s.labels["decision"]: s.value for m in DECISIONS.collect() for s in m.samples
                 if s.name.endswith("_total") and s.labels["mode"] == "live"}
    cache = _cache.status() if _cache else {}
    reads = cache.get("hits", 0) + cache.get("misses", 0)
    return {
        "uptime_s": round(time.time() - _started),
        "tracing": status(),
        "scope": "live",  # test-mode turns (mock calendar) are left out; only counted here
        "test_mode_runs": _test_runs,
        "agent": {"runs": len(runs), "p50_s": _pct(runs, .5), "p95_s": _pct(runs, .95)},
        "llm": {"calls": len(llm), "p50_s": _pct(llm, .5), "p95_s": _pct(llm, .95),
                "input_tokens": int(tokens["input"]), "output_tokens": int(tokens["output"])},
        "tools": tools,
        "decisions": decisions,
        "calcom": {"requests": len(cal), "errors": errors,
                   "error_rate": round(errors / len(cal), 3) if cal else None,
                   "p50_s": _pct(cal_secs, .5), "p95_s": _pct(cal_secs, .95)},
        "cache": {"bookings": cache.get("cached_bookings"), "hit_rate": round(cache.get("hits", 0) / reads, 3)
                  if reads else None, "sync_age_s": round(sync_age(cache)) if sync_age(cache) is not None else None,
                  "last_error": _short_error(cache.get("last_error"))},
    }


def _short_error(err: str | None) -> str | None:
    """Error kind only (e.g. 'CalError 503'): /monitor has no login, so no messages or emails."""
    if not err:
        return None
    m = re.search(r"\b([1-5]\d\d)\b", err)
    return f"{err.split(':')[0][:40]}{' ' + m.group(1) if m else ''}"


@router.get("/api/monitor")
def monitor_json():
    return JSONResponse(summary())


@router.get("/monitor")
def monitor_page():
    return HTMLResponse((Path(__file__).parent / "monitor.html").read_text())
