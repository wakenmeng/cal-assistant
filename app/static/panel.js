// The panel on the right. It shows one scene at a time: {name, params, data}, built by app/display.py.
// The agent's tools push scenes while a turn runs; browsing by hand asks /api/scene for one.
// All times are wall-clock strings in the owner's zone ("2026-06-18T16:30"), never Date-converted.
import { post } from "./api.js";
import { Calendar } from "./calendar.js";
import { computePosition, flip, offset, shift as slide } from "./calendar.bundle.js";
import { Editor, change } from "./edit.js";

export const el = (tag, cls = "", text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };
export function icon(name) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"), u = document.createElementNS("http://www.w3.org/2000/svg", "use");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("class", "i"); s.setAttribute("aria-hidden", "true"); u.setAttribute("href", "#i-" + name); s.append(u); return s;
}
const asDate = (day) => new Date(day + "T12:00:00Z");
const iso = (d) => d.toISOString().slice(0, 10);
export const shift = (day, n) => { const d = asDate(day); d.setUTCDate(d.getUTCDate() + n); return iso(d); };
const say = (day, opts) => asDate(day).toLocaleDateString("en-US", { timeZone: "UTC", ...opts });
export const dayOf = (t) => t.slice(0, 10);
export const fmtDay = (t) => say(dayOf(t), { weekday: "short", month: "short", day: "numeric" });
const longDay = (t) => say(dayOf(t), { weekday: "long", month: "long", day: "numeric" });
export const fmtTime = (t) => { const [h, m] = t.slice(11, 16).split(":").map(Number); return `${h % 12 || 12}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}`; };
const range = (e) => { const a = fmtTime(e.start), b = fmtTime(e.end); return `${a.slice(-2) === b.slice(-2) ? a.slice(0, -3) : a} – ${b}`; };
export const CALENDAR = ["day", "week", "month", "year"]; // the views of the switcher
const sunday = (day) => shift(day, -asDate(day).getUTCDay());
const monthEnd = (month) => { const d = asDate(month + "-01"); d.setUTCMonth(d.getUTCMonth() + 1, 0); return iso(d); };
const shiftMonth = (month, n) => { const d = asDate(month + "-01"); d.setUTCMonth(d.getUTCMonth() + n); return iso(d).slice(0, 7); };
const inDay = (t, day) => (dayOf(t) < day ? 0 : dayOf(t) > day ? 1440 : +t.slice(11, 13) * 60 + +t.slice(14, 16)); // minutes since midnight
const firstName = (p) => p.name.split(" ")[0];

export function button(cls, label, fn, ic) { const b = el("button", cls); if (ic) b.append(icon(ic)); b.append(label); b.onclick = fn; return b; }

export function avatar(p) {
  const a = el("span", "avatar", p.name.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase());
  a.style.setProperty("--hue", [...p.email].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7)); a.setAttribute("aria-hidden", "true");
  return a;
}

function contactLines(p) {
  const box = el("div", "lines");
  box.append(el("span", "", p.email)); if (p.phone) box.append(el("span", "", p.phone));
  return box;
}

export class Panel {
  constructor(root, actions) {
    this.root = root; this.act = actions; this.trail = []; this.previews = []; this.error = ""; this.asked = 0;
    this.focus = null; // the date the views share, so switching between them stays around it
    this.sheet = el("div", "view sheet"); this.sheetHead = el("div");
    this.cal = new Calendar({
      now: () => this.now(), open: (e, at) => this.peek(e, at), move: (...a) => this.moved(...a), slot: (t) => this.act.ask(`${fmtDay(t)} at ${fmtTime(t)}`), day: (d) => this.view("day", d), month: (d) => this.view("month", this.today().startsWith(d.slice(0, 7)) ? this.today() : d),
      empty: (t) => { if (t >= this.now()) this.act.prefill(`Book 30 minutes on ${fmtDay(t)} at ${fmtTime(t)} with `); },
    });
    this.sheet.append(this.sheetHead, this.cal.node);
    document.addEventListener("click", (e) => { if (this.pop && !e.composedPath().includes(this.pop)) this.unpeek(); });
  }

  init(tz) { this.tz = tz; this.place = (tz || "").split("/").pop().replaceAll("_", " "); }
  now() { return new Intl.DateTimeFormat("sv-SE", { timeZone: this.tz, dateStyle: "short", timeStyle: "short" }).format(new Date()).replace(" ", "T"); }
  today() { return dayOf(this.now()); }

  /* ---------- moving between scenes ---------- */
  home() { this.editor = this.later = null; this.trail = []; this.previews = []; return this.load("day", { date: this.today() }, { back: false }); }

  // A scene that has its data. Same kind of scene replaces, a different kind can be gone back from.
  show(scene, { back = true } = {}) {
    if (this.editor?.dirty || this.editor?.busy) { this.later = [scene, { back }]; return; } // what is being typed comes first
    this.editor = null;
    this.asked++; this.error = "";
    const both = [scene, this.scene].every((s) => CALENDAR.includes(s?.name)); // the switcher goes between these
    if (back && this.scene && this.scene.name !== scene.name && !both) this.trail = [...this.trail, this.scene].slice(-8);
    const moved = JSON.stringify(scene.params) !== JSON.stringify(this.scene?.params) || scene.name !== this.scene?.name;
    this.scene = scene;
    const span = this.span(); if (span && !(this.focus >= span[0] && this.focus <= span[1])) this.focus = this.today() >= span[0] && this.today() <= span[1] ? this.today() : span[0];
    this.render(moved);
  }

  span() { // first and last date of a calendar view
    const { name, params: p } = this.scene || {};
    return { day: () => [p.date, p.date], compare: () => [p.date, p.date], week: () => [p.start, p.end], month: () => [p.month + "-01", monthEnd(p.month)], year: () => [p.year + "-01-01", p.year + "-12-31"] }[name]?.();
  }

  // Switch view around the same date. Open times stay on the views that can draw them.
  view(name, day = this.focus || this.today()) {
    this.focus = day;
    const { minutes, move } = this.scene?.params || {}, keep = CALENDAR.includes(this.scene?.name) ? { minutes, move } : {};
    return this.load(name, { day: { ...keep, date: day }, week: { ...keep, start: sunday(day), end: shift(sunday(day), 6) }, month: { month: day.slice(0, 7) }, year: { year: +day.slice(0, 4) } }[name], { back: false });
  }

  // Today in the view you're in: this day, week, month or year. Always answers visibly, even if it's already showing.
  async goToday() {
    const name = this.scene.name;
    if (!(await this.view(name, this.today())) || this.scene.name !== name) return;
    this.cal.scroll(this.now().slice(11)); if (name === "year") this.toMonth();
  }
  step(n) {
    const { name, params: p } = this.scene;
    if (name === "day") return this.load("day", { ...p, date: shift(p.date, n), fresh: undefined }, { back: false });
    if (name === "week") return this.load("week", { ...p, start: shift(p.start, n * 7), end: shift(p.end, n * 7) }, { back: false });
    if (name === "month") return this.load("month", { month: shiftMonth(p.month, n) }, { back: false });
    if (name === "year") return this.load("year", { year: p.year + n }, { back: false });
  }

  // Google Calendar's keys, while nothing is being typed.
  key(k) {
    if (!CALENDAR.includes(this.scene?.name) || this.error || this.pop || this.editor) return;
    const to = { d: "day", w: "week", m: "month", y: "year" }[k];
    if (to) this.view(to); else if (k === "t") this.goToday();
    else if (k === "j" || k === "n") this.step(1); else if (k === "k" || k === "p") this.step(-1);
  }

  async load(name, params, opts) {
    const ask = ++this.asked;
    try {
      const r = await post("scene", { name, params });
      if (!r.ok) throw new Error("http " + r.status);
      const scene = await r.json(); if (ask === this.asked) this.show(scene, opts);
      return true;
    } catch {
      if (ask !== this.asked) return false;
      if (!this.scene) this.scene = { name: "day", params: { date: this.today() }, data: { events: [] } };
      this.error = name === "day" ? "Couldn't load this day." : "Couldn't load this view."; this.retry = () => this.load(name, params, opts);
      this.render(); return false;
    }
  }

  back() { const s = this.trail.pop(); if (s) this.load(s.name, s.params, { back: false }); else this.view("day"); }

  refresh() { if (this.editor) return; const { name, params } = this.scene || { name: "day", params: { date: this.today() } }; return this.load(name, { ...params, fresh: undefined }, { back: false }); }

  // After a reload: the last thing the conversation showed, unless that day is over.
  restore(scene) {
    const day = scene?.params.end || scene?.params.date;
    return !scene || (day && day < this.today()) ? this.home() : this.load(scene.name, { ...scene.params, fresh: undefined }).then((ok) => ok || this.home());
  }

  // The changes an open confirm card asks about. They stay on the calendar until the card is answered.
  async preview(list) {
    this.previews = list.filter((p) => p.start);
    if (this.previews.length && (this.scene?.name === "month" || !this.previewVisible())) return this.showPreview();
    if (this.scene) this.render();
  }
  previewVisible() { const days = this.days(); return !this.error && this.previews.every((p) => days.includes(dayOf(p.start))); }
  showPreview() {
    const days = this.previews.map((p) => dayOf(p.start)).sort(), [a, b] = [days[0], days.at(-1)];
    return a !== b && shift(a, 6) >= b ? this.load("week", { start: a, end: b }) : this.load("day", { date: a });
  }

  days() { // the dates the current scene draws as a calendar
    const { name, params: p } = this.scene || {};
    if (name === "day" || name === "compare") return [p.date];
    if (name !== "week" && name !== "month") return [];
    const { start, end } = name === "week" ? p : this.scene.data;
    const out = []; for (let d = start; d <= end; d = shift(d, 1)) out.push(d); return out;
  }

  // A confirmed change went through. Several at once: stay here and reload; one: its tool already sent the day.
  async applied(reload) { this.previews = []; this.trail = []; if (reload) await this.refresh(); else this.render(); }

  close() { if (this.editor) this.editor.leave(); else if (this.pop) this.unpeek(); else if (this.scene && !CALENDAR.includes(this.scene.name)) this.back(); }

  /* ---------- drawing ---------- */
  render(moved) {
    if (!this.scene) return;
    this.unpeek();
    if (this.editor) { if (!this.editor.node.isConnected) this.root.replaceChildren(this.editor.node); return; }
    const held = this.root.contains(document.activeElement) && document.activeElement.dataset.k;
    const { name, data, params } = this.scene;
    if (!this.error && [...CALENDAR, "compare"].includes(name)) this.calendar(moved);
    else {
      const body = el("div", "view" + (moved ? " enter" : ""));
      body.append(...(this.error ? this.errorView() : this[name + "View"](data, params))); this.root.replaceChildren(body);
    }
    if (this.said) this.root.append(this.said);
    if (held) this.root.querySelector(`[data-k="${held}"]`)?.focus();
    if (this.previews.length && !this.previewVisible()) {
      const p = this.previews[0], bar = el("div", "waiting-bar");
      bar.append(el("span", "", `Waiting for your answer: ${p.title}`), button("link", "Show", () => this.showPreview())); this.root.append(bar);
    }
  }

  // The four calendar views and the two-person day. FullCalendar draws them and stays in place, so it keeps its scroll.
  calendar(moved) {
    const { name, data, params: p } = this.scene, back = this.sheet.parentNode !== this.root;
    const scene = this[name + "Scene"](data, p);
    this.sheetHead.replaceChildren(...scene.head); this.sheet.dataset.view = name;
    if (back) this.root.replaceChildren(this.sheet); else [...this.root.children].forEach((n) => n === this.sheet || n.remove()); // moving the node would lose its scroll
    this.cal.draw({ view: name, ...scene });
    if (name === "year") { if (moved || back) this.toMonth(); return; }
    const first = (list) => list.map((x) => x.slice(11)).sort()[0], items = scene.items || [];
    const key = first(items.filter((i) => ["preview", "fresh", "going", "old"].includes(i.kind)).map((i) => i.start)) || first((scene.slots || []).map((s) => s.start));
    if (key && (moved || back || this.previews.length)) this.cal.scroll(key); else if (moved || back) this.cal.scroll([first(items.map((i) => i.start)) || "09:00", "09:00"].sort()[0]);
  }
  toMonth() { const m = this.cal.node.querySelector(`[data-date="${this.focus.slice(0, 7)}"]`); m?.scrollIntoView({ block: "nearest" }); }

  head(title, sub, { step, pick, extra } = {}) {
    const h = el("div", "card-head");
    if (this.trail.length || (this.scene && !this.error && !CALENDAR.includes(this.scene.name))) { const b = button("icon-btn back-btn", "", () => this.back(), "left"); b.setAttribute("aria-label", "Back"); b.title = "Back"; h.append(b); }
    const t = el("div", "title"), h2 = el("h2", "", title); t.append(h2); if (sub) t.append(el("div", "sub", sub));
    if (pick) { // the title opens the browser's own date picker
      const day = el("input"), box = el("label", "pick-date"); Object.assign(day, { type: "date", value: pick }); day.setAttribute("aria-label", "Go to date"); day.dataset.k = "pick"; h2.replaceWith(box); box.append(h2, icon("down"), day);
      day.onclick = () => { try { day.showPicker(); } catch { /* typing the date still works */ } };
      day.onchange = () => { if (day.value) this.view(this.scene.name, day.value); };
    }
    h.append(t); if (extra) h.append(extra);
    if (step) {
      const n = el("div", "nav");
      [["left", -1, "Previous"], ["right", 1, "Next"]].forEach(([ic, by, label]) => { const b = button("icon-btn", "", () => step(by), ic); b.setAttribute("aria-label", label); b.dataset.k = label; n.append(b); });
      h.append(n);
    }
    return h;
  }

  // The head of the four calendar views, in Google Calendar's order: Today, arrows, title, switcher.
  calHead(title, sub, pick) {
    const seg = el("div", "seg"), now = this.scene.name; seg.setAttribute("role", "group"); seg.setAttribute("aria-label", "View");
    CALENDAR.forEach((v) => { const b = button("", v[0].toUpperCase() + v.slice(1), () => this.view(v)); b.setAttribute("aria-pressed", v === now); b.title = `${v[0].toUpperCase() + v.slice(1)} view (${v[0].toUpperCase()})`; b.dataset.k = v; seg.append(b); });
    const t = button("today-btn", "Today", () => this.goToday()); t.title = { day: "Go to today", week: "Go to this week", month: "Go to this month", year: "Go to this year" }[now] + " (T)"; t.dataset.k = "today";
    const h = this.head(title, sub, { step: (n) => this.step(n), pick }), bar = el("div", "cal-head"); bar.append(t, h.querySelector(".nav"), h.querySelector(".title"), seg);
    return [bar];
  }

  errorView() { return [this.head("Calendar"), this.empty(this.error, "Check the connection and try again.", "Retry", () => this.retry())]; }

  empty(title, text, label, fn) {
    const e = el("div", "empty"); e.append(icon("cal"), el("h3", "", title), el("p", "", text)); if (label) e.append(button("primary", label, fn)); return e;
  }

  dayScene({ events, open }, p) {
    const rel = { [this.today()]: "Today", [shift(this.today(), 1)]: "Tomorrow", [shift(this.today(), -1)]: "Yesterday" }[p.date];
    const none = open ? !open.length && `No open times for ${p.minutes} min` : !events.length && "No events";
    return { head: this.calHead(longDay(p.date), [rel, none || (open && `${p.minutes} min open times`), this.place].filter(Boolean).join(" · "), p.date), start: p.date, end: p.date, items: this.items(events), slots: this.slots(open), minutes: p.minutes };
  }

  weekScene({ events, open }, p) {
    const month = (d) => say(d, { month: "short", day: "numeric" });
    return { head: this.calHead(`${month(p.start)} – ${month(p.end)}`, `${events.length} meeting${events.length === 1 ? "" : "s"}${open ? ` · ${open.length ? "" : "no "}${p.minutes} min open times` : ""}`, this.focus),
      start: p.start, end: p.end, items: this.items(events), slots: this.slots(open, true), minutes: p.minutes };
  }

  monthScene({ events }, { month }) {
    const mine = events.filter((e) => e.start.startsWith(month)).length;
    return { head: this.calHead(say(month + "-01", { month: "long", year: "numeric" }), `${mine} meeting${mine === 1 ? "" : "s"}`, this.focus), start: month + "-01", items: this.items(events) };
  }

  yearScene({ days }, { year }) {
    const total = Object.values(days).reduce((a, b) => a + b, 0);
    return { head: this.calHead(String(year), `${total} meeting${total === 1 ? "" : "s"}`), start: year + "-01-01", counts: days };
  }

  // One day for two people: two columns of the same calendar. Theirs is drawn as the day after.
  compareScene({ events, open, person, busy, lengths }, p) {
    const go = (date) => this.load("compare", { ...p, date }, { back: false }), next = (t) => shift(dayOf(t), 1) + t.slice(10);
    const head = [this.head(longDay(p.date), `You and ${person.name} · ${p.minutes} min`, { step: (n) => go(shift(p.date, n)) })];
    if (lengths.length > 1) {
      const seg = el("div", "seg"); seg.setAttribute("role", "group"); seg.setAttribute("aria-label", "Length");
      lengths.forEach((m) => { const b = button("", m + " min", () => this.act.ask(`Make it ${m} minutes`)); b.setAttribute("aria-pressed", m === p.minutes); seg.append(b); }); head.push(seg);
    }
    if (!person.shared) head.push(el("p", "none", `${person.unread ? `Couldn't check ${firstName(person)}'s calendar just now.` : `${firstName(person)} hasn't shared a calendar.`} These are only your open times.`));
    if (!open.length) head.push(el("p", "none", person.shared ? "No time works for you both on this day." : "You have no open time on this day."));
    const mine = this.slots(open), who = (name, face) => () => { const h = el("div", "who-head"); if (face) h.append(face); h.append(el("b", "", name)); return h; };
    return { head, start: p.date, end: shift(p.date, 1), minutes: p.minutes, lanes: [who("You"), who(firstName(person), avatar(person))],
      items: [...this.items(events).map((i) => ({ ...i, drag: false })), ...busy.map((b) => ({ title: "Unavailable", start: next(b.start), end: next(b.end), kind: "busy" }))],
      slots: person.shared ? [...mine, ...mine.map((s) => ({ ...s, at: next(s.at) }))] : mine };
  }

  slots(open, tight) { return (this.previews.length ? [] : open || []).map((t) => ({ start: t, at: t, label: tight ? fmtTime(t).replace(/:00| [AP]M/g, "") : fmtTime(t) })); }

  items(events) {
    const changed = new Map(this.previews.filter((p) => p.uid).map((p) => [p.uid, p.kind])), { fresh, move } = this.scene.params, now = this.now();
    const items = events.map((e) => ({ ...e, kind: { cancel: "going", reschedule: "old" }[changed.get(e.id)] || (e.id === fresh ? "fresh" : e.id === move ? "old" : e.end <= now ? "past" : "") }));
    items.forEach((i) => { i.drag = !this.previews.length && i.start > now; }); // a change is waiting for an answer: one at a time
    for (const p of this.previews) if (p.kind !== "cancel") items.push({ title: p.title, start: p.start, end: p.end, kind: "preview" });
    return items;
  }

  /* ---------- meeting details, opened next to the meeting like in Google Calendar ---------- */
  async peek(e, from) {
    this.unpeek();
    const pop = this.float(e.title, from), place = this.place_, draw = (people, event) => { const x = button("icon-btn", "", () => this.unpeek(), "x"); x.setAttribute("aria-label", "Close"); pop.replaceChildren(x, ...this.details(event, people)); place(); };
    draw(e.attendees.map((a) => ({ ...a, name: a.name || a.email })), e); pop.querySelector("button").focus({ preventScroll: true });
    const wait = pop.querySelector(".red"); if (wait) wait.disabled = true; // cancelling says who gets an email, so it needs the details
    try { // roles and notes come a moment later
      const r = await post("scene", { name: "meeting", params: { booking_id: e.id } });
      if (!r.ok) return; const { data } = await r.json(); if (this.pop !== pop) return;
      const at = [...pop.querySelectorAll("button, a")].indexOf(document.activeElement); draw(data.people, data.event); if (at >= 0) pop.querySelectorAll("button, a")[at]?.focus({ preventScroll: true });
    } catch { /* what the calendar already knew stays */ } finally { if (wait) wait.disabled = false; }
  }
  // An empty popover next to `from`, put where there is room by Floating UI.
  float(label, from, onclose) {
    this.unpeek();
    const pop = el("div", "pop"); pop.setAttribute("role", "dialog"); pop.setAttribute("aria-label", label); Object.assign(pop, { from, onclose }); this.root.append(pop); this.pop = pop; from?.classList.add("open");
    this.place_ = async () => {
      if (this.pop !== pop) return;
      const room = { boundary: this.root, padding: 12 }, { x, y } = await computePosition(from?.isConnected ? from : this.root, pop, { placement: "bottom-start", middleware: [offset(6), flip(room), slide({ ...room, crossAxis: true })] });
      Object.assign(pop.style, { left: x + "px", top: y + "px" });
    };
    return pop;
  }
  unpeek() { const p = this.pop; this.pop = null; if (!p) return; const inside = p.contains(document.activeElement); p.remove(); p.from?.classList.remove("open"); if (inside) p.from?.focus({ preventScroll: true }); p.onclose?.(); }

  // A meeting was dragged to another time. Nothing is saved until it is confirmed here; closing this puts it back.
  async moved(e, start, at, undo) {
    await new Promise((r) => setTimeout(r)); // the click that ends the drag must not close this
    let keep = false;
    const pop = this.float(`Move ${e.title}`, at(), () => { if (!keep) undo(); }), who = e.attendees.map((a) => a.name || a.email).join(", ");
    const note = el("input"), bad = el("p", "bad"), b = el("div", "buttons"); bad.setAttribute("role", "alert");
    Object.assign(note, { type: "text", maxLength: 500, placeholder: "Message to guests (optional)" }); note.setAttribute("aria-label", "Message to guests");
    const yes = button("primary", "Move", async () => {
      yes.disabled = no.disabled = true; yes.textContent = "Moving…"; keep = true;
      const out = await change(encodeURIComponent(e.id), { thread_id: this.act.thread(), start, ...(who && note.value.trim() ? { message: note.value.trim() } : {}) });
      if (!out.uid) { undo(); if (this.pop === pop) this.unpeek(); if (out.unknown) this.refresh(); return this.toast(out.error + (out.unknown ? " It may have been moved: check the calendar." : ""), true); }
      if (this.pop === pop) this.unpeek();
      await this.refresh(); this.toast(out.text + (out.told ? ` ${out.told} will get an email.` : "") + (out.error ? ` ${out.error}` : ""), !!out.error);
    }), no = button("secondary", "Put it back", () => this.unpeek());
    b.append(no, yes); const t = el("div", "when-line"); t.append(el("h3", "", e.title), el("p", "", `${fmtDay(e.start)}, ${fmtTime(e.start)} → ${dayOf(start) === dayOf(e.start) ? "" : fmtDay(start) + ", "}${fmtTime(start)}`));
    pop.append(t, el("p", "sub", who ? `${who} will get an email.` : "Only you are in this meeting.")); if (who) pop.append(note); pop.append(bad, b); this.place_(); yes.focus({ preventScroll: true });
  }

  // A short line over the card: what a change by hand did.
  toast(text, bad) {
    this.said?.remove();
    const t = this.said = el("div", "toast" + (bad ? " bad" : "")); t.setAttribute("role", bad ? "alert" : "status"); t.append(icon(bad ? "bell" : "check"), el("span", "", text));
    this.root.append(t); setTimeout(() => { t.remove(); if (this.said === t) this.said = null; }, bad ? 12000 : 6000);
  }

  async edit(e) {
    const ask = ++this.asked; let r, out;
    try { r = await post("scene", { name: "meeting", params: { booking_id: e.id } }); out = await r.json(); } catch { r = null; }
    if (ask !== this.asked) return;
    if (!r?.ok) return this.toast(out?.detail || "Couldn't open this meeting. Try again.", true);
    const closed = () => { this.editor = null; const next = this.later; this.later = null; if (next) this.show(...next); else this.render(); };
    this.unpeek();
    this.editor = new Editor({ event: out.data.event, people: out.data.people, today: this.today(), thread: this.act.thread, close: closed,
      done: async (d) => { this.editor = this.later = null; await this.load("meeting", { booking_id: d.uid }); this.toast(`${d.text}${d.told ? ` ${d.told} will get an email.` : ""}${d.error ? ` ${d.error}` : ""}`, !!d.error); } });
    this.render(); this.editor.day.focus({ preventScroll: true });
  }

  // Asked on the spot, where the button was.
  sure(e, guests, row) {
    const box = el("div", "sure"), b = el("div", "buttons"), who = guests.map((p) => p.name).join(", "), note = el("input"), bad = el("p", "bad"); bad.setAttribute("role", "alert");
    Object.assign(note, { type: "text", maxLength: 500, placeholder: "Message to guests (optional)" }); note.setAttribute("aria-label", "Message to guests");
    const yes = button("danger", "Cancel meeting", async () => {
      yes.disabled = no.disabled = true; yes.textContent = "Cancelling…";
      const out = await change(`${encodeURIComponent(e.id)}/cancel`, { thread_id: this.act.thread(), message: note.value.trim() || null });
      if (!out.uid) { bad.textContent = out.error + (out.unknown ? " It may have been cancelled: check the calendar." : ""); yes.disabled = no.disabled = false; yes.textContent = "Cancel meeting"; return; }
      this.unpeek(); this.trail = [];
      if (CALENDAR.includes(this.scene.name)) await this.refresh(); else await this.view("day", dayOf(e.start));
      this.toast(out.text + (out.told ? ` ${out.told} will get an email.` : ""));
    }), no = button("secondary", "Keep it", () => { box.replaceWith(row); row.lastChild.focus(); });
    b.append(no, yes); box.append(el("p", "", `Cancel this meeting? ${who ? `${who} will get an email.` : "Only you are in it."}`)); if (who) box.append(note); box.append(bad, b);
    row.replaceWith(box); no.focus(); this.place_?.();
  }

  // From the chat: shows a meeting if it is still there under this id.
  async open(id) {
    const r = await post("scene", { name: "meeting", params: { booking_id: id } }).catch(() => null);
    if (r?.ok) { this.show(await r.json()); return true; }
    this.toast(r?.status === 400 ? "That meeting was moved or cancelled since." : "Couldn't open this meeting. Try again.", true); return false;
  }

  details(e, people) {
    const fact = (ic, ...kids) => { const f = el("div", "fact"), d = el("div"); d.append(...kids); f.append(icon(ic), d); return f; }, out = [];
    const mins = (inDay(e.end, dayOf(e.start)) - inDay(e.start, dayOf(e.start))), long = mins < 60 ? `${mins} min` : `${+(mins / 60).toFixed(2)} hour${mins === 60 ? "" : "s"}`;
    const when = el("div", "when-line"); when.append(el("h3", "", e.title), el("p", "", `${longDay(e.start)} · ${range(e)}`), el("small", "", [long, this.place, e.status && e.status !== "accepted" ? "Waiting for approval" : ""].filter(Boolean).join(" · ")));
    out.push(when);
    const place = e.location || "";
    if (/^https:\/\//.test(place)) {
      const a = el("a", "primary"); a.href = place; a.target = "_blank"; a.rel = "noopener"; a.append(icon("video"), "Join meeting"); out.push(a);
    } else if (place && !place.startsWith("integrations:")) out.push(fact("pin", place));
    const guests = people.filter((p) => !p.you);
    if (!guests.length) out.push(fact("user", "Only you"));
    else {
      const list = el("div", "guests"); list.append(el("small", "", `${guests.length} guest${guests.length === 1 ? "" : "s"}`));
      guests.forEach((p) => { const b = button("guest", "", () => this.load("person", { name: p.email })), t = el("span"); t.append(el("b", "", p.name), el("small", "", [p.email, p.role].filter(Boolean).join(" · "))); b.append(avatar(p), t); list.append(b); });
      out.push(fact("user", list));
    }
    if (e.description) out.push(fact("notes", el("p", "about", e.description)));
    if (e.start > this.now()) {
      const b = el("div", "buttons"), rm = button("secondary square red", "", () => this.sure(e, guests, b), "trash"); rm.setAttribute("aria-label", "Cancel meeting"); rm.title = "Cancel meeting";
      b.append(button("primary", "Edit", () => this.edit(e), "pen"), button("secondary", "Reschedule in chat", () => { this.unpeek(); this.act.discuss(e); }, "wave"), rm); out.push(b);
    }
    return out;
  }

  // People who match a name, to pick one; or with `total`, a page of the saved contacts.
  peopleView({ people, total }, p) {
    const { query, limit, offset = 0 } = p;
    const list = el("div", "people");
    people.forEach((p) => {
      const twin = people.some((q) => q !== p && q.name === p.name);
      const b = button("person", "", () => this.act.ask(twin ? `${p.name}, ${p.email}` : p.name)), t = el("div", "who-lines");
      t.append(el("b", "", p.name)); if (p.role) t.append(el("span", "role", p.role)); t.append(contactLines(p));
      if (p.last_met) t.append(el("span", "met", "Last met " + fmtDay(p.last_met)));
      b.append(avatar(p), t, icon("right")); list.append(b);
    });
    if (total !== undefined) {
      const go = (n) => { const to = offset + n * limit; if (to >= 0 && to < total) this.load("people", { ...p, offset: to }, { back: false }); };
      const h = this.head(query ? `Contacts: ${query}` : "Contacts", total > people.length ? `${offset + 1}–${offset + people.length} of ${total}` : `${total} ${total === 1 ? "person" : "people"}`, total > limit ? { step: go } : {});
      const [prev, next] = h.querySelectorAll(".nav button"); if (prev) { prev.disabled = !offset; next.disabled = offset + limit >= total; }
      return [h, list];
    }
    return [this.head(`Which ${query.charAt(0).toUpperCase() + query.slice(1)}?`, `${people.length} people match. Pick one or say the full name.`), list];
  }

  row(e) { const b = button("ev-row", "", () => this.load("meeting", { booking_id: e.id })); b.append(el("b", "", e.title), el("span", "", `${fmtDay(e.start)}, ${fmtTime(e.start)}`)); return b; }

  meetingView({ event, people }) {
    const box = el("div", "scroll full"), [when, ...rest] = this.details(event, people); box.append(...rest);
    return [this.head(event.title, when.querySelector("p").textContent + " · " + when.querySelector("small").textContent), box];
  }

  personView({ person: p, coming, past }) {
    const box = el("div", "scroll"), top = el("div", "person still"), t = el("div", "who-lines");
    t.append(contactLines(p), el("span", "met", p.shared ? "Shares a calendar" : "No shared calendar")); top.append(avatar(p), t); box.append(top);
    [["Coming up", coming], ["Before", past]].forEach(([title, list]) => { if (list.length) box.append(el("h3", "", title), ...list.map((e) => this.row(e))); });
    if (!coming.length && !past.length) box.append(el("p", "none", "No meetings in the last or next 60 days."));
    const b = el("div", "buttons"); b.append(button("primary", "Set up a meeting", () => this.act.ask(`Set up a meeting with ${p.name}`), "cal")); box.append(b);
    return [this.head(p.name, p.role || ""), box];
  }

  /* The page the model composed, in A2UI. The renderer is big, so it loads the first time it is needed. */
  canvasView({ messages }, p) {
    const box = el("div", "scroll canvas"), slow = el("p", "none", "Drawing…");
    box.append(slow);
    import("./a2ui.bundle.js").then(({ renderSurface }) => slow.replaceWith(renderSurface(messages, (text) => this.act.ask(text))))
      .catch((e) => { console.error(e); slow.textContent = "This page could not be drawn."; });
    return [this.head(p.title, !p.start ? "" : p.start === p.end ? longDay(p.start) : `${fmtDay(p.start)} – ${fmtDay(p.end)}`), box];
  }
}
