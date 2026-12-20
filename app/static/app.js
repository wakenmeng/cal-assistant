import { CALENDAR, Panel, fmtDay, fmtTime, icon, el } from "./panel.js";
import { markdown } from "./markdown.bundle.js";
import { Voice } from "./voice.js";
import { api, mode, post } from "./api.js";

const $ = (id) => document.getElementById(id);
const STEPS = {
  list_events: "Looking at your calendar…", show_calendar: "Opening your calendar…", find_free_slots: "Checking availability…", lookup_contact: "Looking up the contact…", list_contacts: "Looking through your contacts…",
  find_common_slots: "Comparing both calendars…", show_meeting: "Opening the meeting…", show_person: "Looking them up…", show_canvas: "Putting the numbers together…",
  set_working_hours: "Updating your meeting hours…",
  save_contact: "Saving the contact…", remember: "Saving that…", forget: "Updating your notes…",
  book_meeting: "Booking the meeting…", cancel_meeting: "Cancelling the meeting…", reschedule_meeting: "Moving the meeting…",
};
// Only short, exact phrases answer a confirm card. Anything longer goes to the assistant as a new instruction.
const YES = /^(yes |ok |okay )?(confirm( it)?|yes|yep|yeah|sure|ok|okay|go ahead|do it|确认|确定|好的?|可以|是的?)( please)?$/i;
const YES_CANCEL = /^((yes|yeah|yep|sure|ok|okay) )?(please )?cancel( it| (the |this |that )?meeting)?( please)?$/i; // on a card that cancels
const NO = /^(never ?mind|no|no thanks|don'?t|stop|算了|不用了?|不要|取消操作)$/i;
const END = /^(end (the )?(conversation|voice)|stop listening|结束对话)$/i;
const EXAMPLES = ["What's on my calendar tomorrow?", "Book 30 minutes with Ava on Thursday afternoon", "Move my next meeting to later that day"];

const CONFIRM_HOLD = 1200; // after a spoken "confirm", leave time for "…wait, make it five"
const IDLE = { mode: "type", busy: false, pending: null, cut: [], // cut: cards answered in words, struck out later if it wasn't a yes
  draft: "", recording: false, queue: [], changes: 0,
  turn: null, // the message being answered: {text, node}. More words before the answer arrives are added to it.
  talking: false, held: "", holdTimer: 0 };
const state = { ...IDLE, queue: [], cut: [] };
let runs = 0;
let threadId = localStorage.thread || newId();
let info = { timezone: undefined, calendar: "" };

function newId() { return (localStorage.thread = crypto.randomUUID()); }
const isYes = (said) => YES.test(said) || (state.pending?.actions.every((a) => a.preview.kind === "cancel") && YES_CANCEL.test(said));
const clean = (s) => s.replace(/[.!?。！？,，]+/gu, " ").replace(/\s+/g, " ").trim();

/* ---------- the panel on the right ---------- */
const narrow = matchMedia("(max-width: 860px)"); // there the panel is below the chat
const toChat = () => { if (narrow.matches) $("talk").scrollIntoView({ behavior: "smooth" }); };
const panel = new Panel($("cal"), {
  ask: (text) => { toChat(); submit(text); },
  thread: () => threadId,
  discuss: (event) => { toChat(); submit("Reschedule this meeting", event); },
  prefill: (text) => { toChat(); state.draft = text; setMode("type"); },
});

// After a button, typing goes on in the message box. Not on phones, where it would open the keyboard.
const toInput = () => { if (state.mode === "type" && !narrow.matches) $("input")?.focus({ preventScroll: true }); };

/* ---------- conversation ---------- */
function open() {
  if (!$("dock").hidden) return;
  $("welcome").hidden = true; $("conversation").hidden = $("dock").hidden = false; renderDock();
}

function rich(text) { const box = el("div", "text cal"); box.innerHTML = markdown(text); return box; } // markdown() never lets HTML through

function add(node) {
  const log = $("log");
  log.querySelectorAll(".turn.now").forEach((n) => n.classList.remove("now"));
  log.append(node); log.scrollTop = log.scrollHeight;
  return node;
}

function turn(role, text, about) {
  const t = el("div", "turn" + (role === "user" ? "" : " now"));
  t.append(el("div", "who", role === "user" ? "You" : "Cal"), role === "user" ? el("div", "text", text) : rich(text));
  if (about) t.append(eventCard(about));
  return add(t);
}

// A meeting sent to the chat. Opens its details.
function eventCard(e) {
  const b = el("button", "event-card"), t = el("span"), who = e.attendees.filter((a) => !a.you).map((a) => a.name || a.email).join(", ");
  t.append(el("b", "", e.title), el("span", "", `${fmtDay(e.start)}, ${fmtTime(e.start)} – ${fmtTime(e.end)}`)); if (who) t.append(el("small", "", who));
  b.append(icon("cal"), t); b.onclick = () => openMeeting(e.id); return b;
}
const openMeeting = async (id) => { if (await panel.open(id) && narrow.matches) $("scene").scrollIntoView({ behavior: "smooth" }); };

function doneLine({ text, tool, uid }) {
  const t = el("div", "turn"), d = el("div", "done-line"), k = el("span", "tick");
  k.append(icon("check")); d.append(k, el("span", "", text)); t.append(d);
  if (uid && tool !== "cancel_meeting") { const b = el("button", "link", "View"); b.onclick = () => openMeeting(uid); d.append(b); }
  return add(t);
}

function notice(text, label, action) {
  const t = el("div", "turn"), n = el("div", "notice"); n.append(el("span", "", text));
  if (label) { const b = el("button", "secondary", label); b.onclick = () => { t.remove(); action(); }; n.append(b); }
  t.append(n); return add(t);
}

// Times the assistant offers, checked by the server, become buttons. A click says the day too.
function choices(node, times = [], text = "") {
  if (!times.length) return;
  const lang = /\p{Script=Han}/u.test(text) ? "zh-CN" : "en-US", day = times[0].slice(0, 10);
  const label = (t, opts) => new Date(t.slice(0, 16) + "Z").toLocaleString(lang, { timeZone: "UTC", hour: "numeric", minute: "2-digit", hour12: true, ...opts });
  const full = { weekday: "short", month: "short", day: "numeric" };
  const box = el("div", "choices");
  times.forEach((t) => {
    const b = el("button", "choice", label(t, times.every((x) => x.startsWith(day)) ? {} : full));
    b.onclick = () => { b.classList.add("picked"); submit(label(t, full)); };
    box.append(b);
  });
  node.append(box); $("log").scrollTop = $("log").scrollHeight;
}

function rate(node, runId) {
  if (!runId) return;
  const r = el("div", "rate");
  [["Helpful", 1], ["Not helpful", 0]].forEach(([label, score]) => {
    const b = el("button", "", label);
    b.onclick = async () => {
      const ok = await post("feedback", { run_id: runId, score }).then((x) => x.ok, () => false);
      r.classList.add("sent"); r.textContent = ok ? "Thanks for the feedback." : "Couldn't save the feedback.";
    };
    r.append(b);
  });
  node.append(r);
}

/* ---------- confirm card ---------- */
const tell = (p) => (p.notify === "" ? "" : ` and notify ${p.notify || (p.notice || "").split(" will ")[0]}`); // "" = only the owner is in it
function question({ tool, preview: p }) {
  if (p.kind === "hours") return p.question;
  if (p.kind === "book") return `Book ${p.title} on ${fmtDay(p.start)} at ${fmtTime(p.start)}?`;
  if (p.kind === "cancel") return `Cancel ${p.title} on ${fmtDay(p.start)} at ${fmtTime(p.start)}${tell(p) && "," + tell(p)}?`;
  if (p.kind === "reschedule") {
    const day = p.from.slice(0, 10) === p.start.slice(0, 10) ? "" : fmtDay(p.start) + " at ";
    return `Move ${p.title} to ${day}${fmtTime(p.start)}${tell(p)}?`;
  }
  return `Run ${tool}?`;
}

function fact(ic, ...kids) { const f = el("div", "fact"); f.append(icon(ic), ...kids); return f; }

function confirmCard(pending) {
  const card = el("div", "confirm"); card.dataset.id = pending.id;
  const kinds = pending.actions.map((a) => a.preview.kind);
  pending.actions.forEach(({ preview: p }) => {
    const a = el("div", "action"); a.append(el("h3", "", p.title || ""));
    if (p.kind === "reschedule") {
      const when = el("span"); when.append(el("s", "", (p.from.slice(0, 10) === p.start.slice(0, 10) ? "" : fmtDay(p.from) + ", ") + fmtTime(p.from)), " → ", el("b", "", fmtTime(p.start)));
      a.append(fact("cal", fmtDay(p.start)), fact("clock", when));
    } else if (p.kind === "hours") {
      const when = el("span"); when.append(el("s", "", p.was), " → ", el("b", "", p.hours));
      a.append(fact("cal", p.day), fact("clock", when));
    } else if (p.start) a.append(fact("cal", fmtDay(p.start)), fact("clock", `${fmtTime(p.start)} – ${fmtTime(p.end)}`));
    if (p.attendee) a.append(fact("user", `${p.attendee.name} · ${p.attendee.email}`));
    if (p.topic) a.append(fact("keys", p.topic));
    if (p.notice) a.append(fact("bell", p.notice));
    card.append(a);
  });
  const buttons = el("div", "buttons");
  const allCancel = kinds.every((k) => k === "cancel");
  const no = el("button", "secondary", allCancel ? (kinds.length > 1 ? "Keep all" : "Keep meeting") : "Not now");
  const yes = el("button", allCancel ? "danger" : "primary",
    allCancel ? (kinds.length > 1 ? `Cancel ${kinds.length} meetings` : "Cancel meeting") : kinds.length > 1 ? `Confirm all ${kinds.length}` : "Confirm");
  no.onclick = () => decide(false); yes.onclick = () => decide(true);
  buttons.append(no, yes); card.append(buttons);
  return card;
}

// An answered card goes away; what it asked stays in the log, struck out unless it ran. Answered in words
// (approved is undefined), only the result tells which, so it and the calendar stay as they are until then.
function settleCards(approved) {
  $("log").querySelectorAll(".confirm").forEach((c) => { if (approved === false) c.parentElement.classList.add("cut"); else if (!approved) state.cut.push(c.parentElement); c.remove(); });
  $("log").querySelectorAll(".choice").forEach((b) => (b.disabled = true));
}

function showPending(pending) {
  state.pending = pending;
  panel.preview(pending ? pending.actions.map((a) => a.preview) : []);
  if (!pending) return "";
  const q = pending.actions.map(question).join(" ");
  turn("assistant", q).append(confirmCard(pending));
  $("log").scrollTop = $("log").scrollHeight;
  return q;
}

/* ---------- talking to the server ---------- */
async function stream(body, onStep, onScene) {
  const res = await post("stream", { thread_id: threadId, ...body });
  if (!res.ok) throw new Error("http " + res.status);
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) throw new Error("connection closed");
    buf += value;
    let i;
    while ((i = buf.indexOf("\n")) >= 0) {
      const item = JSON.parse(buf.slice(0, i)); buf = buf.slice(i + 1);
      if (item.step) onStep(item.step); else if (item.scene) onScene(item.scene); else if (item.cancelled) return null; else if (item.result) return item.result; else throw new Error(item.error);
    }
  }
}

function waiting(label) {
  $("log").querySelector(".waiting")?.remove();
  const wait = el("div", "turn waiting"), line = el("div", "thinking"), dots = el("span", "dots"), what = el("span", "", label);
  dots.append(el("i"), el("i"), el("i")); line.append(dots, what); wait.append(el("div", "who", "Cal"), line);
  return [add(wait), what];
}

async function run(body, label) {
  const me = ++runs, stale = () => me !== runs; // a fuller message or a new conversation took over
  state.busy = true; settleCards(body.approve); renderDock();
  const [wait, what] = waiting(label);
  let moved = false; // did the panel change in this turn?
  const many = body.approve && body.count > 1; // several changes: keep the view and reload it once at the end
  try {
    const out = await stream(body, (s) => { if (STEPS[s] && !stale()) what.textContent = STEPS[s]; },
      (scene) => { if (stale() || many) return; moved = true; panel.previews = []; panel.show(scene, { back: !body.approve }); });
    // Don't answer over someone who is still talking: their next words may change the question.
    while (body.message && state.talking && !stale()) await new Promise((r) => setTimeout(r, 50));
    if (stale()) return;
    wait.remove();
    if (out) await show(out, moved); else await restore();
  } catch (e) {
    if (stale()) return;
    wait.remove(); console.error(e);
    await recover(body);
  } finally {
    if (!stale()) { state.busy = false; state.turn = null; renderDock(); const next = state.queue.shift(); if (next) submit(...next); }
  }
}

async function show(out, moved) {
  const did = (out.done || []).filter((d) => d.ok);
  state.pending = null;
  if (!did.some((d) => d.tool === "cancel_meeting")) state.cut.forEach((n) => n.classList.add("cut"));
  state.cut = [];
  if (did.length) {
    state.changes += did.length;
    did.forEach(doneLine);
    await panel.applied(!moved);
  }
  if (out.reply) { const t = turn("assistant", out.reply); choices(t, out.times, out.reply); rate(t, out.run_id); }
  const q = showPending(out.pending);
  if (out.stale) await restore();
  if (moved && narrow.matches && !out.pending) notice("The details are below the chat.", "Show", () => $("scene").scrollIntoView({ behavior: "smooth" }));
  if (!did.length && !moved && !out.pending && CALENDAR.includes(panel.scene?.name)) panel.refresh();
  speak([out.reply, q].filter(Boolean).join(" "));
}

// The answer never arrived. The write may still have happened, so ask the server what is true before offering a retry.
async function recover(body) {
  offline("Reconnecting…");
  for (let fails = 0; fails < 6;) {
    try {
      const t = await getThread();
      if (t.busy) { offline("Finishing…"); await new Promise((r) => setTimeout(r, 1500)); continue; }
      offline(""); renderThread(t); if (!t.pending) await panel.restore(t.scene);
      const said = t.items.some((x) => x.role === "user" && x.text === body.message);
      if (body.message && !said) { state.draft = body.message; notice("That message didn't go through. It's back in the text box."); setMode("type"); }
      else if (t.items.at(-1)?.role === "assistant" || t.pending) notice("The connection dropped for a moment. This is up to date.");
      else notice("That didn't finish. The calendar shows what is true now.", body.message ? "Try again" : null, () => submit(body.message));
      return;
    } catch { fails++; await new Promise((r) => setTimeout(r, 1500)); }
  }
  offline("Offline");
  notice(body.approve ? "The result is unknown. Check your calendar before trying again." : "Can't reach the assistant.", "Reconnect", () => recover(body));
}

function renderThread(t) {
  $("log").replaceChildren();
  t.items.forEach((x, i) => {
    if (x.role === "done") return doneLine(x);
    if (x.role === "asked") { const q = turn("assistant", x.actions.map(question).join(" ")); q.classList.toggle("cut", !x.approved); return; }
    const n = turn(x.role, x.text, x.about);
    if (x.role === "assistant" && i === t.items.length - 1 && !t.pending) choices(n, x.times, x.text);
  });
  if (t.items.length || t.pending) open();
  showPending(t.pending);
}

const getThread = () => api("thread?thread_id=" + threadId).then((r) => { if (!r.ok) throw 0; return r.json(); });

async function restore() {
  const me = runs, stale = () => me !== runs; // a new conversation took over
  let followed = false;
  try {
    let t = await getThread(); if (stale()) return;
    if (t.busy) { // the page was reloaded while a turn was running: wait for its answer
      followed = state.busy = true; open(); renderThread({ ...t, pending: null }); waiting("Finishing…"); renderDock();
      if (!panel.scene) panel.home();
      while (t.busy) { await new Promise((r) => setTimeout(r, 1000)); t = await getThread(); if (stale()) return; }
      state.busy = false;
    }
    renderThread(t); renderDock(); if (!t.pending) await panel.restore(t.scene); offline("");
    if (followed && !state.busy) { const next = state.queue.shift(); if (next) submit(...next); }
  }
  catch { if (stale()) return; if (followed) { state.busy = false; $("log").querySelector(".waiting")?.remove(); renderDock(); } offline("Offline"); notice("Can't reach the assistant.", "Reconnect", restore); }
}

// about: a meeting attached from the panel.
function submit(raw, about) {
  const text = raw.trim(); if (!text) return;
  open(); voice.hush(); dropPartial(); toInput();
  if (state.busy && !state.turn) { state.queue.push([text, about]); return; } // a confirmed change is running: let it finish
  if (state.busy) { // the answer isn't out yet, so this belongs to the same message
    state.turn.text += " " + text; state.turn.node.querySelector(".text").textContent = state.turn.text;
    if (about && !state.turn.about) { state.turn.about = about; state.turn.node.append(eventCard(about)); }
    return run({ message: state.turn.text, amend: true, about: state.turn.about?.id }, "Thinking…");
  }
  const said = clean(text), node = turn("user", text, about);
  if (state.pending && (isYes(said) || NO.test(said))) return decide(isYes(said));
  state.pending = null; state.turn = { text, node, about };
  run({ message: text, about: about?.id }, "Thinking…");
}

// A finished spoken sentence. "" means the microphone picked up noise, not words.
function spoken(text) {
  dropPartial(); state.talking = false;
  const held = state.held; state.held = ""; clearTimeout(state.holdTimer);
  if (!text && !held) return;
  if (END.test(clean(text))) return endVoice();
  const all = !text ? held : held && isYes(clean(text)) ? text : (held + " " + text).trim();
  // The next words may have started before this transcript arrived ("Confirm." "Wait…"): take them together.
  if (voice.hearing) { state.held = all; state.talking = true; return showPartial(all); }
  if (text && state.pending && !state.busy && isYes(clean(all))) {
    state.held = all; showPartial(all); state.holdTimer = setTimeout(() => spoken(""), CONFIRM_HOLD);
    return;
  }
  submit(all);
}

function decide(approve) {
  if (!state.pending || state.busy) return;
  const { id, actions } = state.pending; state.pending = null;
  if (!approve) panel.preview([]);
  toInput();
  run({ approve, pending_id: id, count: actions.length }, approve ? STEPS[actions[0].tool] : "OK…");
}

/* ---------- voice ---------- */
function showPartial(text) {
  let p = $("partial");
  if (!p) { p = turn("user", ""); p.id = "partial"; p.classList.add("live"); }
  p.querySelector(".text").textContent = text; $("log").scrollTop = $("log").scrollHeight;
}

const voice = new Voice({
  started() { // a held "confirm" waits for what comes next; the words arrive once the sentence is finished
    clearTimeout(state.holdTimer);
    if (!state.recording) showPartial((state.held + " …").trim());
  },
  partial(text) {
    if (state.recording) { const d = $("draft-text"); d.textContent = (state.draft + " " + text).trim(); delete d.dataset.empty; return; }
    state.talking = true; showPartial((state.held + " " + text).trim());
  },
  sentence(text) {
    if (!state.recording) return spoken(text);
    state.draft = (state.draft + " " + text).trim(); $("draft-text").textContent = state.draft || "Speak your message…";
  },
  interrupted() { const last = [...$("log").querySelectorAll(".turn.now")].pop(); if (last?.querySelector(".text").textContent.match(/[?？]/) && !last.querySelector(".confirm")) last.classList.add("cut"); },
  change: renderDock,
  error(kind) { state.recording = state.talking = false; dropPartial(); setMode("type"); micProblem(kind); },
});
const dropPartial = () => $("partial")?.remove();

function speak(text) { if (state.mode === "voice" && voice.on && $("speak").checked && text) voice.say(rich(text).textContent.trim()); }

function micProblem(kind) {
  const text = { nokey: "Live voice needs an OpenAI key on the server. You can type here instead.", nomic: "No microphone found. You can type here instead.",
    network: "The voice connection dropped. You can type here, or try again.", blocked: "Microphone blocked. Allow it in the browser's address bar, then try again.",
    quiet: "Live voice turned off after 3 quiet minutes." }[kind] || "Voice could not start. You can type here instead.";
  notice(text, kind === "nokey" ? null : kind === "quiet" ? "Resume voice" : "Try again", () => setMode("voice"));
}

async function setMode(mode) {
  $("mode-menu").hidden = true; open();
  state.mode = mode; state.recording = mode === "dictate"; state.talking = false; state.held = ""; clearTimeout(state.holdTimer);
  if (mode === "type") { if (voice.on || voice.connecting) voice.stop(); dropPartial(); renderDock(); $("input")?.focus(); return; }
  state.draft = "";
  if (voice.on || voice.connecting) return renderDock();
  try { await voice.start(); }
  catch (e) { if (e.message === "stopped") return; state.recording = false; state.mode = "type"; renderDock(); micProblem(e.message); }
}

function endVoice() {
  setMode("type");
  const n = state.changes;
  notice(`Voice session ended. ${n ? n + (n === 1 ? " change made." : " changes made.") : "No changes made."}`, "Resume voice", () => setMode("voice"));
  state.changes = 0;
}

/* ---------- the dock at the bottom ---------- */
function btn(cls, ic, label, fn, title) { const b = el("button", cls); if (ic) b.append(icon(ic)); if (label) b.append(label); if (title) { b.title = title; b.setAttribute("aria-label", title); } b.onclick = fn; return b; }
function wave() { const w = el("div", "wave"); w.setAttribute("aria-hidden", "true"); for (let i = 0; i < 17; i++) w.append(el("i")); return w; }
let down = ""; // why we can't reach the server, if we can't
function offline(text) { down = text; status(); }
function status() {
  $("status").className = down ? "bad" : "on";
  $("status").textContent = down || (voice.on ? "Live voice" : mode === "test" ? "Mock calendar" : info.calendar === "demo" ? "Demo calendar" : "Connected");
}

function renderDock() {
  status();
  const dock = $("dock"); if (dock.hidden) return;
  const focused = document.activeElement?.id === "input";
  const modeBtn = (ic) => { const b = btn("mode-btn", ic, "", (e) => { e.stopPropagation(); modeMenu(); }, "Change input (⌘K)"); b.append(icon("down")); return b; };
  if (state.mode !== "type" && voice.connecting) {
    const bar = el("div", "bar muted"); bar.append(wave(), el("span", "label", "Connecting…"), btn("secondary", "", "Cancel", () => setMode("type"))); dock.replaceChildren(bar);
  } else if (state.mode === "voice" && voice.on) {
    const bar = el("div", "bar" + (voice.speaking ? " speaking" : "") + (voice.muted ? " muted" : ""));
    const label = voice.muted ? "Mic is muted" : voice.speaking ? "Speaking…" : state.busy ? "Working…" : "Listening…";
    bar.append(wave(), el("span", "label", label),
      btn("icon-btn", voice.muted ? "micoff" : "mic", "", () => voice.mute(!voice.muted), voice.muted ? "Unmute" : "Mute"),
      voice.muted ? btn("primary", "", "Resume mic", () => voice.mute(false)) : btn("primary", "", "End", endVoice));
    const hint = voice.muted ? "Resume to keep talking." : voice.speaking ? "Speak to interrupt." : state.pending ? "Say “yes” to go ahead, or tell me what to change." : "Press ⌘K to type instead.";
    dock.replaceChildren(bar, el("p", "hint", hint));
  } else if (state.mode === "dictate" && state.recording) {
    const bar = el("div", "bar draft"), top = el("div", "row"), t = el("span", "label", state.draft || "Speak your message…"); t.id = "draft-text"; if (!state.draft) t.dataset.empty = 1; top.style.margin = 0; top.append(wave(), t);
    const b = el("div", "buttons");
    b.append(btn("secondary", "trash", "Discard", () => { state.draft = ""; setMode("type"); }), btn("primary", "stop", "Stop", () => { state.draft = $("draft-text").dataset.empty ? "" : $("draft-text").textContent; setMode("type"); }));
    bar.append(top, b); dock.replaceChildren(bar);
  } else {
    const typing = focused && dock.querySelector("#input");
    if (typing) { // keep the field, so the cursor isn't disturbed
      if (typing.value !== state.draft) { typing.value = state.draft; typing.dispatchEvent(new Event("input")); }
      $("send").disabled = state.busy && !state.turn; return;
    }
    const bar = el("div", "bar type"), input = el("textarea"); input.id = "input"; input.rows = 1; input.value = state.draft;
    input.placeholder = "Message Cal…"; input.setAttribute("aria-label", "Message");
    const fit = () => { input.style.height = "auto"; input.style.height = input.scrollHeight + "px"; };
    const go = () => { if ((state.busy && !state.turn) || !input.value.trim()) return; const t = input.value; input.value = state.draft = ""; fit(); submit(t); };
    input.oninput = () => { state.draft = input.value; fit(); };
    input.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); go(); } };
    const send = btn("primary square", "send", "", go, "Send"); send.id = "send"; send.disabled = state.busy && !state.turn;
    bar.append(modeBtn("keys"), input, btn("icon-btn square", "wave", "", () => setMode("voice"), "Start live voice"), send);
    dock.replaceChildren(bar); fit();
    if (focused) input.focus();
  }
}

function modeMenu() {
  const m = $("mode-menu"); if (!m.hidden) { m.hidden = true; return; }
  m.replaceChildren(...[["voice", "mic", "Live voice", "Talk naturally with Cal, in real time."], ["dictate", "wave", "Dictate a draft", "Turn your voice into editable text."], ["type", "keys", "Type", "Write and send a message."]].map(([id, ic, name, sub]) => {
    const b = btn("", ic, "", () => setMode(id)); b.setAttribute("role", "menuitemradio"); b.setAttribute("aria-checked", state.mode === id);
    const t = el("span"); t.append(el("b", "", name), el("small", "", sub)); b.append(t);
    if (state.mode === id) { const k = icon("check"); k.classList.add("tickmark"); b.append(k); }
    return b;
  }));
  m.hidden = false; m.querySelector("button").focus();
}

/* ---------- wiring ---------- */
const bars = Array.from({ length: 20 }, () => $("level").appendChild(el("i")));
(function draw() {
  const lv = voice.speaking ? 0.45 + 0.25 * Math.sin(performance.now() / 130) : voice.level;
  document.querySelectorAll(".wave").forEach((w) => [...w.children].forEach((b, i) => {
    const mid = 1 - Math.abs(i - 8) / 9; b.style.height = 4 + 34 * mid * Math.min(1, lv * (0.6 + 0.5 * Math.abs(Math.sin(performance.now() / 170 + i * 1.7)))) + 5 * mid + "px";
  }));
  if (!$("settings").hidden) bars.forEach((b, i) => b.classList.toggle("on", voice.level * 20 > i));
  requestAnimationFrame(draw);
})();

$("new").append(icon("plus")); $("settings-btn").append(icon("gear"));
$("start-voice").append(icon("wave"), "Start live voice", el("kbd", "", "Space"));
$("start-dictate").append(icon("mic"), "Dictate"); $("start-type").append(icon("keys"), "Type");
$("start-voice").onclick = () => setMode("voice"); $("start-dictate").onclick = () => setMode("dictate"); $("start-type").onclick = () => setMode("type");
EXAMPLES.forEach((t) => { const b = el("button", "", t); b.append(icon("right")); b.onclick = () => submit(t); $("examples").append(b); });
$("new").onclick = () => {
  voice.stop(); runs++; clearTimeout(state.holdTimer);
  threadId = newId(); Object.assign(state, IDLE, { queue: [], cut: [] });
  $("log").replaceChildren(); $("conversation").hidden = $("dock").hidden = true; $("welcome").hidden = false; panel.home(); status();
};
// Test mode runs everything on the mock cal.com. Switching starts over, so nothing carries from one calendar to the other.
const switchMode = (m) => { voice.stop(); localStorage.mode = m; newId(); location.reload(); };
$("test").checked = mode === "test"; $("test").onchange = () => switchMode($("test").checked ? "test" : "live");
$("settings-btn").onclick = (e) => { e.stopPropagation(); $("settings").hidden = !$("settings").hidden; };
$("settings").onclick = (e) => e.stopPropagation();
$("speak").checked = localStorage.speak !== "0"; $("speak").onchange = () => { localStorage.speak = $("speak").checked ? "1" : "0"; if (!$("speak").checked) voice.hush(); };
document.addEventListener("click", () => { $("settings").hidden = $("mode-menu").hidden = true; });
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") { $("settings").hidden = $("mode-menu").hidden = true; panel.close(); }
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); if (!$("dock").hidden) modeMenu(); else setMode("type"); }
  if (!e.metaKey && !e.ctrlKey && !e.altKey && !e.target.closest("input, textarea, select")) panel.key(e.key.toLowerCase());
  if (e.key === " " && !$("welcome").hidden && document.activeElement === document.body) { e.preventDefault(); setMode("voice"); }
});
window.addEventListener("offline", () => offline("Offline"));
window.addEventListener("online", () => { offline(""); if (!state.busy) restore(); });

try {
  info = await api("info").then((r) => { if (!r.ok) throw 0; return r.json(); });
  if (info.modes?.includes("test")) $("test-mode").hidden = false;
  else if (mode === "test") switchMode("live"); // this server has no mock: say so by switching off, don't pretend
} catch { $("test-mode").hidden = mode !== "test"; /* restore() reports the rest */ }
panel.init(info.timezone);
await restore();
