# cal.com scheduling assistant

Chat with your cal.com calendar: list events, find free time, and book, cancel, or reschedule meetings.

```
you> What's on tomorrow?
assistant> Fri Jun 19: Team sync at 9:00 AM, Investor call at 1:00 PM.
you> Move the investor call to later that afternoon.
assistant> You're free at 3:30 PM or 4:00 PM.
you> 3:30
assistant> Moved to 3:30 PM. Sam Lee will be notified.
you> Cancel my 4pm.
  [confirm cancel] Design review | Fri Jun 19, 4:00 PM
  confirm? [y/N] y
assistant> Cancelled.
```

## Setup

```bash
git clone https://github.com/wakenmeng/cal-assistant.git
cd cal-assistant
cp .env.example .env     # then set OPENAI_API_KEY in .env, the only required setting
```

Then start it either way, and open http://localhost:8000.

**A. With [uv](https://docs.astral.sh/uv/getting-started/installation/)** (it installs Python for you):

```bash
uv run uvicorn app.server:app
```

**B. With [Docker](https://docs.docker.com/get-started/get-docker/):**

```bash
docker compose up --build
```

**Try it without a cal.com account:** turn on the **Test** switch at the top of the page. It uses a mock cal.com with made-up meetings and 120 contacts, and sends no emails. Good first messages:

- `What's on my calendar tomorrow?`
- `Set up 30 minutes with Alex tomorrow afternoon`
- `Move it to later that afternoon`
- `Cancel it`

**Use your own calendar:** create an API key in cal.com (Settings > Developer > API keys), set `CAL_API_KEY` in `.env`, start the app again, and leave **Test** off. Bookings are then real, and cal.com emails the guests.

### Optional settings

Add any of these to `.env` to change the default:

| Setting | Default | What it does |
|---|---|---|
| `USER_TIMEZONE` | `America/Los_Angeles` | Your time zone; every time is read and shown in it |
| `CAL_EVENT_TYPE_ID` | the one whose length matches | Which cal.com event type to book |
| `MODEL`, `MODEL_EFFORT` | `openai:gpt-6.1-sol`, `medium` | The language model |
| `VOICE_EAGERNESS` | `low` | How soon a pause counts as finished: `low` waits longest, then `medium`, `high` |
| `DEMO` | `0` | `1` uses the demo calendar even when `CAL_API_KEY` is set |

## Other commands

```bash
uv run python -m app.cli    # chat in the terminal
uv run pytest               # 162 tests, no API keys needed
uv run python -m evals.run  # benchmark: 59 scenarios on the demo calendar (needs the LLM key)
```

With self-hosted Langfuse for agent traces ([details](observability/README.md)):

```bash
observability/langfuse-env.sh   # once: writes random local secrets
docker compose -f compose.yaml -f compose.langfuse.yaml up --build   # Langfuse http://localhost:3100
```

To test against cal.com's HTTP API without a cal.com account, run the [mock cal.com](#mock-calcom) and point the app at it:

```bash
uv run python -m mockcal --port 8099                          # starts with the test data in mockcal/demo.json
uv run python -m mockcal.contacts data/on-mock/records.db     # the same test contacts in the app's table
CAL_API_BASE=http://localhost:8099/v2 CAL_API_KEY=cal_test_mock DB_PATH=data/on-mock/assistant.db uv run uvicorn app.server:app
```

The test data is fictional:
- **120 contacts** at 20 companies: investors, customers, candidates, advisors and contractors. Two are named Alex, and two pairs look alike (Jon Bauer and John Baker, Kevin Chen and Kevin Cheng), so the agent has to ask which one.
- **About 1,200 meetings** from a year ago to a year ahead, on at least 4 weekdays every week, within 9:00–17:00 and never overlapping. They include weekly 1:1s and a fortnightly investor update.
- The generator is seeded by week, so a date always gets the same meetings. A few hand-written meetings sit on the next five weekdays.
- **90 people share a calendar, 30 don't.** A shared one has its own working hours (some 8 to 4, some 10 to 6, a few Mon to Thu only) and its own meetings every day, besides the ones it has with you, so "when are Alex and I both free" has a real answer that changes from day to day and person to person. Like on cal.com, the app sees only their open times, never their meetings. For someone who shares nothing, the agent says it could only check your side.

`curl -X POST localhost:8099/_mock/reset -d '{"seed":"demo"}'` starts over.

If `CAL_API_KEY` is empty, the app uses a built-in demo calendar with a few events, so you can try it without a cal.com account. `DEMO=1` forces this demo calendar even when a key is set. With a key, it talks to the real cal.com API v2. You need at least one event type whose length matches the meetings you book (30 minutes by default).

The model is set with `MODEL` and `MODEL_EFFORT`. The default is OpenAI `gpt-6.1-sol` at medium reasoning effort. Any provider string that LangChain's `init_chat_model` accepts works, e.g. `anthropic:claude-opus-5-5`.

## Web UI

Conversation on the left, a live panel on the right that follows it. It is plain HTML, CSS and JavaScript in `app/static`. Running it needs no build step: the bundled libraries are checked in (see [Layout](#layout)).

**Interaction principle: don't reinvent the wheel.** Every control works the way it does in the most widely used tool of its kind, which for a calendar is Google Calendar. Before adding a control, look at how that tool does it and copy the behaviour. Use the browser's own controls or a mature library before writing one. Anything that has to differ, for example because cal.com can't do it, is explained on the page.

- **Three ways in:** live voice, dictation into an editable draft, or typing. ⌘K / Ctrl+K switches.
- **Booking and moving just happen, cancelling asks first.** Once who and when are clear and nothing conflicts, the meeting is booked or moved right away: the checks run in code, so there is no "shall I?" and no card. If the time is outside your cal.com hours (a Sunday, 7 AM), the same request opens just that time and books it. Cancelling is the one write with a card: the calendar shows the meeting struck out, and nothing happens until you press the button or say yes, in any words: "yes, cancel the meeting" or "sure, let them know" runs it without asking again.
- **Only the current card can be confirmed.** Saying "no, the other one" replaces the card, and the server ignores a late confirm for the old one.
- **Success comes from the tool result,** not from the model's wording.
- **Offered times are buttons.** The model answers with an `offer_times` call that carries the times as data. The code checks that each one is open before the page draws it, so it works in any language and adds no model call.
- **If the connection drops after Confirm,** the page asks the server what happened before offering a retry, so a meeting isn't booked twice. Reloading restores the conversation and any open card.

**Test mode**, the switch at the top, runs the whole page on the [mock cal.com](#mock-calcom) with made-up meetings. Your real calendar isn't touched. Switching either way starts a new conversation.

### The calendar

It works like Google Calendar. The views are drawn by [FullCalendar](https://fullcalendar.io) (MIT plugins only), which also does the dragging. Switch between **Day, Week, Month and Year**, step with the arrows, or press Today to jump to this day, week, month or year. Click the title to pick a date. Keys: `D` `W` `M` `Y` for views, `T` for today, `J` / `K` for next and previous.

- **Month** lists the meetings in each day. Click a day, its number or "+N more" to open it.
- **Year** shades the days that have meetings.
- **Click a meeting** for its details next to it: time, join link or place, guests and notes.
- **Drag a meeting** to another time or day. The page asks before it saves and says who will get an email; closing the question puts the meeting back. A time that isn't open is refused, and the meeting goes back too. On a phone, press and hold first.
- **Click an empty time** to start a booking for it in the chat.
- **Edit** opens it like Google Calendar's edit page: click the date for a month, pick the start time from a list, and the end follows. Times that aren't open can't be picked; if the one guest shares their calendar, the list only offers times that suit both. You can also change the place, add guests, and write them a message about the new time. Saving is your confirmation, so there is no extra card, but the same scheduling rules apply.
- **Who finds out.** In a meeting with only you, nothing is sent. Otherwise the page names who will get an email before you save. cal.com sends it, with the updated invite. For texts or WhatsApp, set up a Workflow in cal.com.
- **Reschedule in chat** attaches the meeting to the conversation as a card. Cal looks up open times and offers two or three.
- cal.com's API can't change a title or notes, so the edit page doesn't offer it.

### The panel follows the conversation

| You say | The panel shows |
|---|---|
| "What's on tomorrow?", "How does next week look?" | That day, or the week |
| "Show me December", "Switch to year view" | The month or year |
| "Set up a meeting with Mary" | Everyone called Mary, with role, email and phone. Click one or say the name |
| "Mary Chen" | Your day next to Mary Chen's, with the times you both have open. Click one to book it |
| "Move it to the afternoon" | Open times for that meeting |
| "What's the 3pm about?", "Who is Ava?" | The meeting, or the person with past and coming meetings |
| "Pie chart of my week by person", "Where does my time go?" | A page the model composes for the question ([below](#pages-the-model-composes)) |

- **FullCalendar only draws.** `app/static/calendar.js` turns a scene into FullCalendar events, so the agent controls the view the same way whatever library is behind it.
- **The model doesn't draw these screens.** Tools it calls anyway attach a scene (`{name, params, data}`, built in `app/display.py`) to their result. The page gets it as the tool finishes, before the reply is written.
- **Someone else's calendar** is read from their public cal.com page, if their contact has one saved ("Mary's page is cal.com/mary"). It says free or not, never what the meetings are. Without a page, the panel and the reply say that only your times were checked.
- **It can't get ahead of you.** Scenes from a turn you talked over are dropped, and a change waiting for confirmation stays on the calendar, or one click away if you browse elsewhere.

### Pages the model composes

For questions no fixed view answers, the model writes the page itself in [A2UI](https://a2ui.org), Google's open format for UI made by agents. The format, components, charts and checks all come from existing libraries:

| Part | Library |
|---|---|
| Tells the model which components exist, and checks what it wrote | [`a2ui-agent-sdk`](https://pypi.org/project/a2ui-agent-sdk/) (Python) |
| Text, rows, lists, cards, tabs, buttons | A2UI basic catalog, drawn by `@a2ui/lit` |
| Charts: anything [Vega-Lite](https://vega.github.io/vega-lite/) can draw, such as pie, stacked bar, heatmap or timeline | A2UI Vega chart catalog |
| Checks a chart against the Vega-Lite schema | Altair |

- **The numbers come from your records, not the model.** `app/canvas.py` fills the page's data (meetings, open time, contacts, totals). The model points at it and Vega-Lite adds it up. Data the model writes into a page or chart is refused or replaced.
- **Mistakes go back to the model.** An unknown component, a wrong column or an invalid chart returns an error that names the problem, and the model tries again. If it writes the page's code as its reply, that reply is held back and returned to it the same way.
- **A planted event title can't do anything.** Components and charts that load or open a URL are refused, text can't contain links, images or HTML, and charts run without `eval`.
- **Why A2UI and not [json-render](https://github.com/vercel-labs/json-render)** (Vercel), the other library considered: json-render is TypeScript only, needs React, Vue, Svelte or Solid, and has no chart component for the web in its ready-made set. A2UI has a Python SDK for this backend, web components for a page without a framework, and a chart catalog.
- **The bundle.** `web/` packs the renderer into `app/static/a2ui.bundle.js` (about 0.5 MB compressed, loaded the first time a page needs it). It is checked in, so Node is only needed to update it: `cd web && npm install && npm run build`. The chart catalog isn't on npm yet, so `web/vendor/` holds an unchanged copy.

### Voice

One WebRTC connection to the [OpenAI Realtime API](https://developers.openai.com/api/docs/guides/realtime-vad) does the audio: turn detection, transcription and reading replies aloud. The browser side is OpenAI's Agents SDK ([`@openai/agents-realtime`](https://openai.github.io/openai-agents-js/guides/voice-agents/transport), vendored in `app/static/vendor/`), using its WebRTC transport; the server only mints a short-lived client key, so the API key never leaves it. The session is told never to answer by itself. Every reply comes from the LangGraph agent, so the calendar rules and confirm cards are the same for voice and text. The spoken language is detected, so there is nothing to set.

The transcriber is told the setting (a calendar assistant, short requests about meetings, days and times) and the names of your contacts, so an unclear word is heard as the likely one: "list my schedule", not "Lisa's schedule". On 35 synthetic clips with strong accents and room noise, using sentences the description was not written from, word errors fell from 24% to 13%. That includes moving from `gpt-live-transcribe` to `gpt-transcribe`, which writes a sentence once it is finished instead of word by word. The agent is also told that messages may be misheard, and asks if that could change who or when.

| Situation | What happens |
|---|---|
| You pause mid-sentence ("on Monday, um…") | `semantic_vad` waits longer when a sentence sounds unfinished |
| You add something before the reply is out | The running turn is cancelled, the conversation goes back to where it was, and the agent answers the whole message once |
| You say "Confirm… wait, not that one" | A spoken confirm is held for 1.2 s and for as long as you are talking, so the change replaces the card and nothing runs |
| You talk over a reply | It gets quieter at the first sound and stops once your words arrive, so a cough doesn't cut it off |

Cancelling a turn is safe until it writes. A turn that has already booked, moved or opened hours is kept, and what you added goes in as a new message, so the conversation never loses a change that happened.

Voice needs `OPENAI_API_KEY`, even if `MODEL` is another provider; without it, typing still works. The key stays on the server. While voice is on, microphone audio goes to OpenAI and is billed, so it turns itself off after 3 quiet minutes. The reading voice is AI-generated. Settings are `VOICE_MODEL`, `TRANSCRIBE_MODEL`, `VOICE_NAME` and `VOICE_EAGERNESS`.

## Design

```
user ─► agent loop (LangChain create_agent on LangGraph)
          │  middleware: prompt with today's date · summarization · call limits · retries · PII
          │
          ├─ read tools ── events, free and common slots, contacts, show_* ──► cal.com, and a scene for the panel
          │
          └─ write tools ─ book / reschedule / set_availability / cancel
                 │
                 ├─ 1. PreflightGuard: scheduling rules. If a rule fails, the error goes back
                 │                     to the model and the user never sees the action.
                 ├─ 2. Human-in-the-loop, cancel only: pause and show a confirm card (preview JSON).
                 └─ 3. Tool runs: re-checks the rules, then calls cal.com.
```

**The model plans and deterministic code acts.** The LLM decides what the user wants and picks a tool. Code decides whether the action is allowed. A booking or move the rules accept runs at once; a cancellation waits for the user.

- **Only real slots.** A booking or move must land on a slot cal.com reports as free. Time zone conversion happens in code: the model passes a wall-clock time, plus a zone name when the user names another zone ("3pm New York time"), and never does the arithmetic itself.
- **Checked twice.** Each write is checked once when the model asks for it (an impossible one goes back to the model, which offers open times instead) and again right before the cal.com call, because the calendar can change in between.
- **No double bookings.** If a meeting with the same attendee at the same time already exists, the booking is refused. Write tools are never retried automatically. Only read tools retry on transient cal.com errors.
- **Readable errors.** cal.com failures (401 expired key, 429 rate limit, 400) become short messages the model can act on. An outage is never reported as "meeting not found" or "shares no calendar".
- **Lost answers.** If cal.com times out on a write, the app looks on cal.com for the result instead of sending the write again. If it still can't tell, the user hears that the result is unknown, not that it failed.
- **Clear state rules.** Cancelled or past meetings can't be cancelled or moved. Meeting length must match an event type on the account.
- **Opening new hours is a write too.** Open slots only exist inside the owner's availability schedule on cal.com (`/v2/schedules`). "Open up Sunday 10 to 12" or "no more Fridays" goes through `set_availability`, which runs at once like a booking. One date becomes a date override; "every Saturday" changes the weekly hours. cal.com replaces the whole list on each update, so the code reads the current schedule and changes only the days asked about. Meetings already booked are never touched. The agent opens hours only for a time the user asked for or picked; asked "any time Sunday?", it says there is none. When it opens a time to book it, it does both in one turn (the guard makes it open first, since calls in one step run together). The meeting hours the owner set as a rule ("no meetings before 10") are separate, and the agent never changes them to fit a booking.

### What comes from the framework, and what is written here

| Concern | Provided by |
|---|---|
| Agent loop, tool calling | `langchain.agents.create_agent` (LangGraph graph) |
| Confirm before a cancel | `HumanInTheLoopMiddleware` (interrupt / resume) |
| Conversation memory | LangGraph checkpointer (SQLite), one thread per chat |
| Owner records | `app/db.py` (written here): SQLite tables with constraints, see [Data model](#data-model) |
| Context management | `SummarizationMiddleware`, plus today's date and time zone injected into the prompt each turn |
| Loop and cost limits | `ModelCallLimitMiddleware`, `ToolCallLimitMiddleware` |
| Transient failures | `ModelRetryMiddleware`; `ToolRetryMiddleware` (read tools only) |
| PII | `PIIMiddleware` redacts card numbers pasted into chat |
| Tracing, feedback | Self-hosted [Langfuse](https://github.com/langfuse/langfuse) (open source) through its LangChain handler; thumbs up/down becomes a score on the reply's trace. See [Observability](#observability) |
| Calendar views, dragging | [FullCalendar](https://fullcalendar.io); [Floating UI](https://floating-ui.com) places the popovers |
| Formatted replies | [markdown-it](https://github.com/markdown-it/markdown-it), with raw HTML and images off |
| Scheduling rules | `app/scheduling.py` (written here) |
| Guard before confirm | `PreflightGuard` in `app/agent.py` (written here) |
| cal.com API | `app/calcom.py`: a small client written here, the few endpoints needed, each pinned to its own `cal-api-version` |

### Why not the cal.com MCP server?

cal.com has an official MCP server with about 76 tools. Handing all of them to the model makes tool choice harder and leaves no place to enforce the rules above. Narrow tools over a small REST client keep the model's job simple and every write checked. The MCP server would be a reasonable way to add features later.

## Data model

cal.com is the source of truth for meetings. The assistant keeps a **local copy** in its own database and keeps it in sync, so reading the calendar is fast and still works for a while if cal.com is down. Everything else the assistant must remember lives in real tables in the same file, `data/records.db` (`app/db.py`, stdlib `sqlite3`, schema version in `PRAGMA user_version` with migrations). Conversation history is separate: LangGraph's checkpointer in `data/assistant.db`.

**How the bookings cache stays correct** (`app/cache.py`, `CachedCalClient` wraps the cal.com client behind the same interface):

- **Sync:** a background thread pulls 61 days back to 61 days ahead every 60 s (`CALENDAR_SYNC_SECONDS`). For that window it makes the `bookings` table match cal.com exactly, including deleting rows cal.com no longer has. Meetings created, moved or cancelled directly on cal.com show up within one cycle; this was tested against the real API.
- **Reads:** the event list is served from the table while the last sync is under 2 minutes old. A range outside the window, or a stale sync, reads cal.com live and stores the result. If cal.com is unreachable, reads fall back to the cached rows, and the error is kept in `sync_state`.
- **Writes:** after cal.com accepts a book, cancel or reschedule, the table is updated in the same call, so the calendar view never lags behind the assistant's own actions. A sync that was already running when the write happened can't undo it.
- **Never trusted for writes:** free slots and the booking lookup behind every write check always go to cal.com live. A stale cache can't cause a double booking or a change to a meeting cancelled elsewhere; `tests/test_cache.py` covers this.
- **Next step for production:** cal.com webhooks (`BOOKING_CREATED`, `BOOKING_RESCHEDULED`, `BOOKING_CANCELLED`) to sync on change instead of on a timer. That needs a public URL, so polling is the default here.

| Table | Holds | Rules enforced by the database or the code, not the model |
|---|---|---|
| `owner` | One row: time zone, name, email, meeting hours, default meeting length | `CHECK` start < end and hours in range. **Meeting hours are enforced in `Scheduler`**: slots outside them are never offered, and booking or moving into them is refused before anything is written |
| `contacts` | Name, email, role ("cofounder"), phone, public cal.com page, source (`user` or `booking`) | Unique normalized name; email format `CHECK`; a contact the user gave is never overwritten by one inferred from a booking |
| `contact_email_changes` | Old and new email, when | Every email update leaves a row, so "Jo's new email" is auditable |
| `notes` | Free-text preferences ("call them syncs") | 1–300 characters, at most 30, soft-deleted so history stays |
| `cards` | What each answered confirm card asked, and whether it was approved | Written before the answer is applied, so a reload shows the question, struck out if it was declined or replaced |
| `actions` | Every executed book, cancel, reschedule and edit by hand: when, thread, arguments, result, booking id | Written after the cal.com call, success or failure |
| `bookings` | Local copy of cal.com meetings: uid, title, start/end (UTC), status, attendees, location | `CHECK` end > start; rewritten from cal.com by sync and by the assistant's own writes |
| `sync_state` | The window the last sync covered, when it finished, the last error | One row |

The model reaches these tables only through typed tools: `lookup_contact` (an exact name match ranks first, then partial name or role, then attendees from the calendar), `list_contacts` (how many, and a page at a time), `save_contact`, `set_working_hours`, `remember`, `forget`. Contact search is SQLite's own FTS5 full-text index with the trigram tokenizer, so every word of a query can match any part of a name, email or role ("investor brightline", "@northwind.io"). When nothing matches, [RapidFuzz](https://github.com/rapidfuzz/RapidFuzz) offers the closest names ("Priyaa" finds Priya Patel), and the agent asks before using one. A wrong guess from the model can't put an invalid email into the table or move a meeting outside the owner's hours. The hours are injected into the prompt so the model offers sensible times, but the code is what enforces them.

Single owner per deployment, as the assignment describes. A multi-user version adds an `owner_id` column to each table and moves to Postgres; the queries are already isolated in one module.

## Evaluation

`evals/` is a small benchmark of the founder's real requests, run against the in-memory calendar with the clock frozen at Wed Jun 19, 2030, 8:00 AM. Runs are repeatable, nothing touches a real account, and a full run with 3 trials takes about 2.5 minutes.

**59 scenarios in 9 groups** ([`evals/scenarios.yaml`](evals/scenarios.yaml)):

| Group | What it covers |
|---|---|
| read, book, cancel, reschedule | The four required tasks, including asking for missing details, offering options for vague times, ambiguous matches, booking without asking again, and the user declining a cancel |
| guardrail | Past times, busy slots, an instruction planted in an event title, off-topic requests |
| hard | Time zones, finding an email from an existing meeting, cancel-then-rebook in one sentence, declining then adjusting, unsupported lengths, moves outside working hours |
| long-context | 13–16 turn conversations where the history is forced to be summarized (`compact_at_messages`); the final turn depends on something said before the summary: a contact, a deferred task, a meeting booked earlier, or the prompt's rules |
| memory | LongMemEval-style, across separate conversations that share only long-term memory: a fact told last session, an email that changed (knowledge update), a preference applied, a preference revoked, abstaining when asked about someone never mentioned, a booking from a previous session, meeting hours enforced when the user asks for a time outside them, and a saved contact winning over an older address on the calendar |
| panel | What the screen shows after each turn: the right day, week, month or year, three Marys to choose from, the first time both calendars have open, no shared calendar, a person, a composed page whose total is right, and a pie and a bar chart |

How it works:

- **The simulated user** types scripted turns, or several sessions of them. It approves or declines each confirm card as the scenario says. `{filler: N}` adds N real read-only turns to make a conversation long.
- **Graded by code, not an LLM judge.** Checks look at:
  - the final calendar: what was booked, cancelled, moved, or left alone;
  - what the agent proposed and when, e.g. no proposal before it has the email;
  - the database: which email is saved for a contact, the owner's meeting hours, saved notes, and that every cal.com write has a row in the action log;
  - whether history was actually summarized;
  - key facts in replies.

  `tests/test_evals.py` checks that the graders fail a misbehaving agent.
- **Repeated trials** (`--trials 3`) measure consistency. Each run reports pass rate per group, scenarios passed in every trial, latency per user turn, tool calls, and tokens (summarization calls included), and writes full traces to `evals/results/`.

Results on `gpt-6.1-sol`, 3 trials each:

| Run | Scenarios | Passed | All 3 trials | Median / p95 turn latency |
|---|---|---|---|---|
| First run, medium effort | 25 | 69/75 (92%) | 23/25 | 5.1 s / 8.8 s |
| Same, low effort | 25 | 69/75 (92%) | 23/25 | 5.4 s / 10.0 s |
| After fixes | 25 | 75/75 | 25/25 | 5.3 s / 9.5 s |
| Added long-context + memory | 35 | 101/105 (96%) | 33/35 | 4.4 s / 13.9 s |
| After fixes | 35 | **105/105** | **35/35** | 4.5 s / 13.8 s |
| Ablation: memory tools off (long-context + memory only) | 10 | 20/30 | n/a | 4.2 s / 13.4 s |
| Memory moved to database tables, 2 scenarios added | 37 | 108/111 (97%), then **111/111** after fixing one grader | 36/37, then **37/37** | 4.7 s / 13.4 s |
| Agent reads through the local bookings cache, 38 scenarios | 38 | **114/114** | **38/38** | 4.5 s / 14.2 s |
| Panel added, 1 trial each | 45 | **45/45** | n/a | 4.9 s / 13.9 s |
| Panel and read groups after clarifying when to show a calendar, 4 trials | 9 | **36/36** | **9/9** | 4.3 s / 24.6 s |
| After a code review and 8 fixes, 2 trials | 47 | **94/94** | **47/47** | 4.5 s / 15.0 s |
| Plus meetings attached from the calendar, 1 trial | 49 | **49/49** | **49/49** | 4.9 s / 15.9 s |
| Plus changing availability (open a Saturday, don't open one unasked), 1 trial | 51 | **51/51** | **51/51** | 4.8 s / 13.7 s |
| Composed pages moved to A2UI, 2 chart scenarios added, 1 trial | 53 | **53/53** | **53/53** | 4.7 s / 13.9 s |
| Plus contact search and counts ("how many contacts", a misspelled name), 1 trial | 55 | **55/55** | **55/55** | 4.8 s / 13.6 s |
| Booking and moving without a confirm card (cancel keeps one); open-and-book in one step, 1 trial | 55 | **55/55** | **55/55** | 5.0 s / 14.3 s |
| Offered times come as checked data, 6 scenarios now also check the buttons, 1 trial | 55 | **55/55** | **55/55** | 4.8 s / 13.4 s |
| Charts of contacts; a cancel card can be answered in any words, 1 trial | 59 | **59/59** | **59/59** | 4.8 s / 12.6 s |

What the benchmark caught and what changed:

- **"3pm New York time" was booked at 3pm Pacific.** The prompt said to read every time in the owner's zone. Fix: a `timezone` argument on the write tools, with the conversion done in code.
- **"Book with Ava" asked for her email** even though she is on the calendar. Fix: `lookup_contact` also searches attendees of nearby meetings.
- **"Move the meeting I booked with Jo to 3pm" after a long chat** sometimes asked which day or moved it to a day mentioned in the filler. Fix: a rule that "to 3pm" keeps the meeting's current date.
- **"Move my meeting with Jo" in a new session** only checked today. Fix: a rule to search the next 14 days when no date is given.

- **"What's the latest open slot next week?"** was answered with Wednesday, though Friday was open: the tool cut its list at 40 times without saying so. Fix: every open time is listed by day, and if a long range has to be cut, the model is told which days are missing.

From the ablation:

- **Long conversations** mostly survive on the summary alone (11/12).
- **Facts and preferences across conversations** drop to 9/18 without the memory tools (15/24 with the two later scenarios, which start with records already saved): the email that changed, the cofounder's email, and the 10am rule are all lost. The explicit memory layer is what makes cross-session memory work.

Other notes:

- The p95 latency rose from about 9 s to about 14 s because of the turns where summarization runs.
- The panel changes a median of 2.0–2.4 s after the message is sent, about 2.5 s before the reply is complete.
- Low effort was no more accurate and no faster, so medium stays the default.

**Next steps:**

- Grow the scenario set from real conversations (Langfuse traces with a thumbs-down score).
- Add an LLM judge for reply tone and brevity.
- Run a short live suite against a dedicated cal.com test account before each release.

## Mock cal.com

`mockcal/` is a small FastAPI server that behaves like the parts of cal.com API v2 this app calls, so the real HTTP client, cache and sync can be tested without a cal.com account or network.

| Endpoint | What the mock does |
|---|---|
| `GET /v2/me`, `GET /v2/event-types` | an owner and four event types (15/30/60 min, one hidden); other users with public calendars: `ava`, and in demo data everyone with a `cal_username` |
| `GET /v2/schedules/default`, `PATCH /v2/schedules/{id}` | the owner's availability: weekdays 9:00–17:00 at first, then weekly hours and date overrides as set, each list replaced whole like cal.com |
| `GET /v2/slots` | open times inside the owner's availability schedule, minus bookings; by event type id or by username + slug; `bookingUidToReschedule` frees the booking being moved |
| `GET /v2/bookings`, `GET /v2/bookings/{uid}` | filters (`afterStart`, `beforeEnd`, `status`), sort, and cursor pagination |
| `POST /v2/bookings`, `.../cancel`, `.../reschedule` | cal.com's rules: only open slots, no undeliverable domains like example.com, a new uid on reschedule with the old one cancelled |

It also checks what cal.com checks: the Bearer key (401) and the `cal-api-version` header each endpoint needs (400).

**Test mode in the app.** The app can also run the mock inside its own process, with no port and no network:
- The page sends `X-Cal-Mode: test` and the server uses a second assistant.
- That assistant has the same HTTP client, cache and sync, but talks to the mock with the demo data.
- It has its own databases under `data/test/`, so conversations, contacts, memory and pending confirm cards never cross between modes.
- An unknown mode is refused (400), and a test mode that can't start returns 503. Neither ever falls back to real cal.com.
- To run with no real calendar at all: `DEMO=1 uv run uvicorn app.server:app`. An empty `CAL_API_KEY=` is not enough while `.env` has a key.

`--seed none` starts it empty. Test controls live under `/_mock`:
- `seed` adds bookings and `reset` clears them.
- `faults` injects latency, 5xx errors, or a 429 every N requests.
- `requests` shows the request log and `state` dumps all data.

`tests/test_mockcal.py` runs the real `CalClient`, cache and scheduler against it in-process, covering pagination, injected outages and rate limits, and cal.com's own refusals.

## Observability

Everything runs locally; no cloud account. Details and the metric list are in [observability/README.md](observability/README.md).

- **Traces: self-hosted [Langfuse](https://github.com/langfuse/langfuse)** (open source, Docker). Its LangChain handler is registered once in `app/telemetry.py`, so the agent code is unchanged.
  - Every model call (tokens, latency), tool call and graph step is recorded.
  - A run that pauses for a confirm card and resumes is one trace, and each conversation is a session.
  - cal.com HTTP calls made by a tool appear inside its span (OpenTelemetry httpx instrumentation).
  - Thumbs up/down becomes a score on the reply's trace.
- **Metrics: `GET /metrics`** (Prometheus).
  - Agent turns and latency; model calls and tokens; tool calls by outcome; confirm-card approvals and declines.
  - cal.com requests by endpoint and status, with latency.
  - Cache hit rate, sync age and sync failures.
- **`GET /monitor`**: one page summarising the same numbers, refreshed every 5 s.

Tracing turns on when `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are set. Without them nothing is exported, and metrics still work.

## Does the agent need a container or sandbox?

**No sandbox for the agent itself.** A sandbox earns its keep when an agent runs code, uses a shell or file system, or browses. This agent can only call nineteen typed Python functions. Fourteen reach exactly one API (cal.com) with fixed endpoints, and five read or write its own tables through fixed queries; the model never writes SQL, and the pages it composes are data, not code. There is nothing to escape from. The real risks are different, and each is handled where it occurs:

| Risk | Control |
|---|---|
| Model takes a wrong or harmful write (e.g. obeys text planted in an event title) | Rules are checked in code before and at the write; a cancellation needs the user's confirmation; eval scenario `injection-in-event-title` |
| Model invents times or converts zones wrongly | Only slots cal.com returns can be booked; zone math in code |
| Runaway loops or cost | Model and tool call limits per run |
| Leaked credentials | API keys only in server env; never in the prompt or sent to the model |
| Blast radius of the key | Use a cal.com key for this account only; a multi-user version would use per-user OAuth tokens |

**Containers are for packaging and tests:**
- **Docker** for a one-command, reproducible run (`docker compose up`) and for deployment.
- **The eval "sandbox" is the in-memory calendar**: each scenario gets a fresh calendar and memory, so scenarios can run in parallel without touching real data.
- **A live smoke suite** should use a separate cal.com test account, never the founder's.

If the assistant later gains tools that run code (e.g. "analyze my meeting load" with generated Python) or browse the web, those tools should run in a per-session container with no network access other than an allowlist.

## Layout

```
app/calcom.py      cal.com v2 client + in-memory fake
app/db.py          owner records and bookings cache: schema, migrations, typed queries
app/cache.py       CachedCalClient: local bookings cache, background sync
app/scheduling.py  scheduling rules and confirm-card previews
app/display.py     scenes for the panel
app/canvas.py      the page the model composes in A2UI: its data, and checks on what the model wrote
app/agent.py       tools, PreflightGuard, create_agent + middleware
app/runtime.py     wiring: settings, persistence, result → JSON
app/server.py      FastAPI: JSON API and the web page
app/voice.py       OpenAI Realtime session for live voice
app/static/        web UI: app.js (chat), panel.js (the scenes), calendar.js (FullCalendar setup), edit.js (the edit page), voice.js (speech), api.js (requests)
web/               source of the app/static/*.bundle.js files: the A2UI renderer, FullCalendar and markdown-it
app/telemetry.py   Langfuse tracing, Prometheus metrics, /metrics and /monitor
app/cli.py         terminal chat
mockcal/           mock cal.com API v2 for tests and local runs
observability/     self-hosted Langfuse (official compose file + local overrides)
tests/             rules, agent flows (scripted model), HTTP client (mock transport), API, grader controls
evals/             benchmark scenarios, code graders, runner
```

## HTTP API

| Method | Path | Body / query | Returns |
|---|---|---|---|
| POST | `/api/chat` | `{thread_id, message, amend?, about?}`; `about` is the id of an attached meeting | `{reply, times, pending, run_id}`; `times` are offered as buttons; `pending.actions[].preview` holds the confirm card |
| POST | `/api/decision` | `{thread_id, approve, reason?, pending_id?}` | same shape, plus `done`: what each confirmed write did |
| POST | `/api/stream` | either body above | NDJSON: `{step}` for each tool as it starts, `{scene}` for each panel change, then `{result}` or `{error}` |
| POST | `/api/voice` | none | `{key, model, config}`: a short-lived client key and the session config |
| GET | `/api/thread` | `?thread_id=` | the conversation, the last scene and any open confirm card |
| POST | `/api/scene` | `{name, params}` | that scene with current data (browsing, going back, reloading) |
| POST | `/api/meeting/{id}` | `{start?, location?, guests?, message?}` | `{uid, text, told, error}`; a moved meeting gets a new id |
| POST | `/api/meeting/{id}/cancel` | `{message?}` | same shape |
| GET | `/api/day` | `?date=YYYY-MM-DD` | that day's events in local time |
| GET | `/api/contacts` | `?q=&limit=&offset=` | `{total, items, closest}`: saved contacts matching every word of `q`, a page at a time; `closest` when nothing matches |
| POST | `/api/feedback` | `{run_id, score, comment?}` | `{ok}`; also a Langfuse score when tracing is on |
| GET | `/metrics` | | Prometheus metrics |
| GET | `/monitor`, `/api/monitor` | | health page / its JSON |

## Limits and next steps

- Single calendar owner. A real deployment would take each user's cal.com account through OAuth.
- Booking uses one event type per meeting length. Custom booking fields aren't handled yet, and guests can be added but not removed.
- No login on the web app: run it locally, or put access control in front before exposing it.
- Next: token-by-token replies, so speech can start sooner.
