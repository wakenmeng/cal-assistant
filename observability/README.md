# Observability

Everything here runs locally. No cloud account is needed.

| What | Where | Built on |
|---|---|---|
| Agent traces: every model call, tool call and graph step, with tokens and latency; one session per conversation; the user's thumbs up/down as a score | Langfuse UI, http://localhost:3100 | [Langfuse](https://github.com/langfuse/langfuse) (MIT), self-hosted with its official compose file |
| cal.com calls inside each trace (method, endpoint, status, latency) | Same trace, nested under the tool that made the call | OpenTelemetry httpx instrumentation |
| Metrics for alerting and dashboards | `GET /metrics` (Prometheus text) | prometheus-client |
| A one-page health view | `GET /monitor` | `app/monitor.html` |

## Start Langfuse

`compose.langfuse.yaml` adds Langfuse to the app's own `compose.yaml`:

```bash
observability/langfuse-env.sh   # once: writes langfuse.env with random local secrets and project keys
# from the project root: app on :8000, Langfuse on :3100
docker compose -f compose.yaml -f compose.langfuse.yaml up --build
```

Inside compose the app sends traces to `http://langfuse-web:3000`. When the app runs outside Docker, `.env`'s `LANGFUSE_BASE_URL=http://localhost:3100` is used instead.

- **First start:** it pulls the images (Langfuse web and worker, Postgres, ClickHouse, Redis, MinIO) and takes a few minutes.
- **Project and user:** created on first boot from `LANGFUSE_INIT_*` in `langfuse.env`, so nothing has to be clicked in the UI.
- **Signing in:** the login email and password are in `langfuse.env` (`LANGFUSE_INIT_USER_*`).
- **App keys:** copy `LANGFUSE_INIT_PROJECT_PUBLIC_KEY` / `_SECRET_KEY` into the app's `.env` as `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY`, with `LANGFUSE_BASE_URL=http://localhost:3100`.

`langfuse-compose.yml` is Langfuse's own `docker-compose.yml`, unchanged. `langfuse.override.yml` makes two changes: the UI runs on port 3100 instead of 3000, and object storage binds to localhost only.

Stop it with the same files and `down`; add `-v` to delete the stored traces.

## What gets traced

- **Agent runs**: Langfuse's LangChain handler is registered globally in `app/telemetry.py`, so the agent code doesn't change.
  - A run that pauses for a confirm card and resumes after the user answers is one trace; Langfuse links them by `thread_id`.
  - Every conversation is a Langfuse session.
- **cal.com requests**: each one gets an OpenTelemetry span. Only requests made inside an agent run are sent to Langfuse. Background sync and calendar page loads would flood the trace list, so they are counted in metrics instead.
- **User feedback**: thumbs up/down from the UI becomes a `user_feedback` score on the conversation.

Without the Langfuse keys, nothing is exported and the app runs the same.

## Metrics (`/metrics`)

| Metric | Labels | Use |
|---|---|---|
| `agent_runs_total`, `agent_run_seconds` | mode: live or test (the page's test mode), outcome: ok, paused (waiting for a confirm), error | Turn volume, latency SLO |
| `llm_calls_total`, `llm_call_seconds`, `llm_tokens_total` | mode, model, kind | Cost and model latency |
| `tool_calls_total`, `tool_call_seconds` | mode, tool, outcome: ok, written, error, exception | Failing tools, guard refusals |
| `confirm_decisions_total` | mode, decision: approve, decline | How often people decline what the agent proposes |
| `calcom_requests_total`, `calcom_request_seconds` | method, endpoint (uids templated), status | cal.com errors, 429s, latency |
| `calendar_cache_reads`, `calendar_cache_bookings`, `calendar_sync_age_seconds`, `calendar_sync_failing` | source | Cache hit rate; alert if sync is stale or failing |

Test-mode turns (mock calendar) carry `mode="test"`. `/monitor` shows live use only, plus how many test turns it left out. cal.com request metrics never include them, since the mock is not cal.com.

Suggested alerts:
- `calendar_sync_age_seconds > 300`
- `calendar_sync_failing == 1` for 5 minutes
- the 5xx/429 rate of `calcom_requests_total` above 5%
- p95 of `agent_run_seconds` above 15 s
