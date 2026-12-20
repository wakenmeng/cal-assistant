// The panel on the right. It shows one scene at a time: {name, params, data}, built by app/display.py.
// The agent's tools push scenes while a turn runs; browsing by hand asks /api/scene for one.
// All times are wall-clock strings in the owner's zone ("2026-06-18T16:30"), never Date-converted.
import { post } from "./api.js";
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
const HOUR = 58; // px, same as --hour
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
    this.root = root; this.act = actions; this.trail = []; this.previews = []; this.pick = null; this.error = ""; this.asked = 0;
    this.focus = null; // the date the views share, so switching between them stays around it
    let height = 0; // how many meetings fit in a month cell depends on the height
    new ResizeObserver(() => { if (root.clientHeight !== height) { height = root.clientHeight; if (this.scene?.name === "month" && !this.pop) this.render(); } }).observe(root);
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
    this.asked++; this.pick = null; this.error = "";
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
    const at = this.root.querySelector(".clock, .num-btn.today, .mini .today") || this.root.querySelector(".lane-head.today, h2"); if (!at) return;
    const box = at.closest(".day, .year"); // scrolls the calendar, never the page
    if (box) box.scrollTop += at.getBoundingClientRect().top - box.getBoundingClientRect().top - box.clientHeight / 2;
    at.classList.add("ping");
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
    if (!CALENDAR.includes(this.scene?.name) || this.error || this.pick || this.pop || this.editor) return;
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

  close() { if (this.editor) this.editor.leave(); else if (this.pop) this.unpeek(); else if (this.pick) { this.pick = null; this.render(); } else if (this.scene && !CALENDAR.includes(this.scene.name)) this.back(); }

  /* ---------- drawing ---------- */
  render(moved) {
    if (!this.scene) return;
    if (this.editor) { if (!this.editor.node.isConnected) this.root.replaceChildren(this.editor.node); this.pop = null; return; }
    const held = this.root.contains(document.activeElement) && document.activeElement.dataset.k; this.pop = null;
    const body = el("div", "view" + (moved ? " enter" : ""));
    body.append(...(this.pick ? this.pickView() : this.error ? this.errorView() : this[this.scene.name + "View"](this.scene.data, this.scene.params)));
    this.root.replaceChildren(body); if (this.said) this.root.append(this.said);
    if (held) this.root.querySelector(`[data-k="${held}"]`)?.focus();
    if (this.previews.length && !this.previewVisible() && !this.pick) {
      const p = this.previews[0], bar = el("div", "waiting-bar");
      bar.append(el("span", "", `Waiting for your answer: ${p.title}`), button("link", "Show", () => this.showPreview())); this.root.append(bar);
    }
    const year = this.root.querySelector(".year"), at = year?.children[+this.focus.slice(5, 7) - 1];
    if (at) year.scrollTop = at.offsetTop - year.offsetTop + at.offsetHeight - year.clientHeight + 24; // only scrolls if it's below
    const d = this.root.querySelector(".day"), t = this.root.querySelector(".ev.preview, .ev.fresh, .ev.going, .slot") || this.root.querySelector(".ev");
    if (t && d && t.offsetTop + t.offsetHeight > d.clientHeight) d.scrollTop = t.offsetTop - d.clientHeight / 2;
  }

  head(title, sub, { step, onTitle, extra } = {}) {
    const h = el("div", "card-head");
    if (this.trail.length || (this.scene && !this.pick && !this.error && !CALENDAR.includes(this.scene.name))) { const b = button("icon-btn back-btn", "", () => this.back(), "left"); b.setAttribute("aria-label", "Back"); b.title = "Back"; h.append(b); }
    const t = el(onTitle ? "button" : "div", "title"); t.append(el("h2", "", title)); if (sub) t.append(el("div", "sub", sub));
    if (onTitle) t.onclick = onTitle;
    h.append(t); if (extra) h.append(extra);
    if (step) {
      const n = el("div", "nav");
      [["left", -1, "Previous"], ["right", 1, "Next"]].forEach(([ic, by, label]) => { const b = button("icon-btn", "", () => step(by), ic); b.setAttribute("aria-label", label); b.dataset.k = label; n.append(b); });
      h.append(n);
    }
    return h;
  }

  // The head of the four calendar views: title and arrows, then the switcher and Today.
  calHead(title, sub, onTitle) {
    const tools = el("div", "tools"), seg = el("div", "seg"), now = this.scene.name; seg.setAttribute("role", "group"); seg.setAttribute("aria-label", "View");
    CALENDAR.forEach((v) => { const b = button("", v[0].toUpperCase() + v.slice(1), () => this.view(v)); b.setAttribute("aria-pressed", v === now); b.title = `${v[0].toUpperCase() + v.slice(1)} view (${v[0].toUpperCase()})`; b.dataset.k = v; seg.append(b); });
    const t = button("today-btn", "Today", () => this.goToday()); t.title = { day: "Go to today", week: "Go to this week", month: "Go to this month", year: "Go to this year" }[now] + " (T)"; t.dataset.k = "today";
    tools.append(seg, t);
    return [this.head(title, sub, { step: (n) => this.step(n), onTitle }), tools];
  }

  pickDate(day) { this.pick = day.slice(0, 7); this.render(); }

  errorView() { return [this.head("Calendar"), this.empty(this.error, "Check the connection and try again.", "Retry", () => this.retry())]; }

  empty(title, text, label, fn) {
    const e = el("div", "empty"); e.append(icon("cal"), el("h3", "", title), el("p", "", text)); if (label) e.append(button("primary", label, fn)); return e;
  }

  dayView({ events, open }, p) {
    const rel = { [this.today()]: "Today", [shift(this.today(), 1)]: "Tomorrow", [shift(this.today(), -1)]: "Yesterday" }[p.date];
    const head = this.calHead(longDay(p.date), [rel, open && `${p.minutes} min open times`, this.place].filter(Boolean).join(" · "), () => this.pickDate(p.date));
    const items = this.items(events, p.date);
    if (!items.length && !open?.length) {
      const past = p.date < this.today();
      return [...head, open ? this.empty("No open times", "Nothing fits on this day.") :
        this.empty("No events", "This day is clear.", past ? "" : "Book a meeting", () => this.act.prefill(`Book 30 minutes on ${fmtDay(p.date)} with `))];
    }
    return [...head, this.grid([{ day: p.date, items, slots: open }], p.minutes)];
  }

  weekView({ events, open }, p) {
    const days = this.days(), n = days.length;
    const month = (d) => say(d, { month: "short", day: "numeric" });
    const head = this.calHead(`${month(p.start)} – ${month(p.end)}`, `${events.length} meeting${events.length === 1 ? "" : "s"}${open ? ` · ${p.minutes} min open times` : ""}`, () => this.pickDate(p.start));
    const lanes = days.map((day) => {
      const h = button("lane-head" + (day === this.today() ? " today" : ""), "", () => this.view("day", day)); h.append(el("small", "", say(day, { weekday: "short" })), el("b", "", String(+day.slice(8)))); h.title = longDay(day);
      return { day, head: h, items: this.items(events.filter((e) => dayOf(e.start) === day), day), slots: open?.filter((s) => dayOf(s) === day) };
    });
    return [...head, this.grid(lanes, p.minutes, n > 2 ? "tight" : "")];
  }

  monthView({ start, end, events }, { month }) {
    const weeks = Math.round((asDate(end) - asDate(start)) / 864e5 + 1) / 7;
    const fit = Math.max(1, Math.floor(((this.root.clientHeight - 178) / weeks - 30) / 21)); // chips per cell
    const mine = events.filter((e) => e.start.startsWith(month)).length;
    const rank = (i) => ({ preview: 0, old: 1, going: 1 }[i.kind] ?? 2); // what a confirm card asks about never hides behind "+N more"
    const g = el("div", "cells"), names = el("div", "cell-names");
    "Sun Mon Tue Wed Thu Fri Sat".split(" ").forEach((d) => names.append(el("span", "", d)));
    g.style.gridTemplateRows = `repeat(${weeks}, minmax(0, 1fr))`;
    for (const day of this.days()) {
      const list = this.items(events.filter((e) => dayOf(e.start) === day), day).sort((a, b) => rank(a) - rank(b) || (a.start < b.start ? -1 : 1));
      const c = el("div", "cell" + (day.startsWith(month) ? "" : " other")), open = () => this.view("day", day);
      c.onclick = (e) => { if (e.target === c) open(); };
      const num = button("num-btn" + (day === this.today() ? " today" : ""), String(+day.slice(8)), open); num.setAttribute("aria-label", `${longDay(day)}, ${list.length} meeting${list.length === 1 ? "" : "s"}`); c.append(num);
      const shown = list.length > fit ? list.slice(0, fit - 1) : list;
      shown.forEach((i) => {
        const b = el(i.id ? "button" : "div", `chip ${i.kind}`, i.title); b.title = `${i.title}, ${range(i)}`; if (i.id) b.onclick = (e) => { e.stopPropagation(); this.peek(i, b); }; c.append(b);
      });
      if (list.length > shown.length) { const m = button("more", `+${list.length - shown.length}`, open); m.append(el("span", "", " more")); c.append(m); }
      g.append(c);
    }
    return [...this.calHead(say(month + "-01", { month: "long", year: "numeric" }), `${mine} meeting${mine === 1 ? "" : "s"}`, () => this.view("year")), names, g];
  }

  yearView({ days }, { year }) {
    const total = Object.values(days).reduce((a, b) => a + b, 0), box = el("div", "year");
    for (let m = 1; m <= 12; m++) {
      const month = `${year}-${String(m).padStart(2, "0")}`, name = button("", say(month + "-01", { month: "long" }), () => this.view("month", this.today().startsWith(month) ? this.today() : month + "-01"));
      const s = el("section"), g = el("div", "mini"); s.append(name, g);
      for (let i = 0; i < asDate(month + "-01").getUTCDay(); i++) g.append(el("i"));
      for (let d = month + "-01"; d <= monthEnd(month); d = shift(d, 1)) {
        const n = days[d] || 0, b = button((n ? `n${Math.min(3, n)}` : "") + (d === this.today() ? " today" : ""), String(+d.slice(8)), () => this.view("day", d));
        b.tabIndex = -1; b.title = `${longDay(d)}${n ? `, ${n} meeting${n === 1 ? "" : "s"}` : ""}`; g.append(b); // the keyboard goes through the month names
      }
      box.append(s);
    }
    return [...this.calHead(String(year), `${total} meeting${total === 1 ? "" : "s"}`), box];
  }

  compareView({ events, open, person, busy, lengths }, p) {
    const go = (date) => this.load("compare", { ...p, date }, { back: false });
    const head = this.head(longDay(p.date), `You and ${person.name} · ${p.minutes} min`, { step: (n) => go(shift(p.date, n)) });
    const out = [head];
    if (lengths.length > 1) {
      const seg = el("div", "seg"); seg.setAttribute("role", "group"); seg.setAttribute("aria-label", "Length");
      lengths.forEach((m) => { const b = button("", m + " min", () => this.act.ask(`Make it ${m} minutes`)); b.setAttribute("aria-pressed", m === p.minutes); seg.append(b); }); out.push(seg);
    }
    const me = el("div", "lane-head who-head"); me.append(el("b", "", "You"));
    const them = el("div", "lane-head who-head"); them.append(avatar(person), el("b", "", firstName(person)));
    const right = { day: p.date, head: them, items: busy.map((b) => ({ ...b, title: "Unavailable", kind: "busy" })) };
    if (!person.shared) right.note = `${person.unread ? `Couldn't check ${firstName(person)}'s calendar just now.` : `${firstName(person)} hasn't shared a calendar.`} These are only your open times.`;
    const grid = this.grid([{ day: p.date, head: me, items: this.items(events, p.date), slots: person.shared ? null : open }, right], p.minutes, "two", person.shared ? open : null);
    if (!open.length) out.push(el("p", "none", person.shared ? "No time works for you both on this day." : "You have no open time on this day."));
    return [...out, grid];
  }

  // Hours down the side, one lane per day or person. `shared` slots run across all lanes.
  grid(lanes, minutes, cls = "", shared = null) {
    const spans = lanes.flatMap((l) => [...l.items.map((i) => [inDay(i.start, l.day), inDay(i.end, l.day)]), ...(l.slots || shared || []).map((s) => [inDay(s, l.day), inDay(s, l.day) + minutes])]);
    const from = Math.min(9, ...spans.map((s) => Math.floor(s[0] / 60))), to = Math.max(18, ...spans.map((s) => Math.ceil(s[1] / 60)));
    const px = (m) => ((m - from * 60) / 60) * HOUR;
    const wrap = el("div", "grid " + cls), body = el("div", "day"), box = el("div", "hours"), row = el("div", "lanes");
    if (lanes.some((l) => l.head)) { const heads = el("div", "heads"); lanes.forEach((l) => heads.append(l.head)); wrap.append(heads); }
    for (let h = from; h <= to; h++) { const r = el("div", "hour"); r.append(el("span", "", `${h % 12 || 12} ${h % 24 < 12 ? "am" : "pm"}`)); box.append(r); }
    const slots = (list, day, into) => list.forEach((s, i) => {
      const top = inDay(s, day), next = list[i + 1] ? inDay(list[i + 1], day) : 1440, height = px(from * 60 + Math.min(minutes, next - top)) - 3;
      const b = button("slot" + (height < 20 ? " thin" : ""), fmtTime(s).replace(cls === "tight" ? /:00| [AP]M/g : /^$/, ""), () => this.act.ask(`${fmtDay(s)} at ${fmtTime(s)}`));
      b.title = `${fmtDay(s)}, ${fmtTime(s)}`; b.setAttribute("aria-label", b.title); Object.assign(b.style, { top: px(top) + 1 + "px", height: height + "px" }); into.append(b);
    });
    for (const l of lanes) {
      const lane = el("div", "lane"); this.columns(l.items);
      for (const i of l.items) {
        const top = px(inDay(i.start, l.day)), full = px(inDay(i.end, l.day)) - top - 2, height = Math.max(i.kind === "busy" ? 0 : 22, full);
        const n = el(i.id ? "button" : "div", `ev ${i.kind}${height < 42 ? " short" : ""}`);
        Object.assign(n.style, { top: top + 1 + "px", height: height + "px", left: `${(100 * i.col) / i.cols}%`, width: `calc(${100 / i.cols}% - 2px)` });
        n.append(el("b", "", i.title)); if (i.kind !== "busy") n.append(el("div", "when", range(i)));
        if (i.kind === "preview" && !cls) n.append(el("span", "badge", "Preview"));
        n.title = `${i.title}, ${range(i)}`;
        if (i.id) n.onclick = (e) => { e.stopPropagation(); this.peek(i, n); };
        lane.append(n);
      }
      if (l.slots) slots(l.slots, l.day, lane);
      if (l.note) lane.append(el("p", "lane-note", l.note));
      if (l.day === this.today()) { const m = inDay(this.now(), l.day); if (m >= from * 60 && m <= to * 60) { const c = el("div", "clock"); c.style.top = px(m) + "px"; lane.append(c); } }
      row.append(lane);
    }
    if (shared) { const over = el("div", "lane over"); slots(shared, lanes[0].day, over); row.append(over); }
    box.append(row); body.append(box); wrap.append(body);
    return wrap;
  }

  columns(items) { // side by side where events overlap
    items.sort((a, b) => (a.start < b.start ? -1 : a.start > b.start ? 1 : 0));
    let group = [], end = "";
    const flush = () => { const n = Math.max(0, ...group.map((i) => i.col)) + 1; group.forEach((i) => (i.cols = n)); group = []; };
    for (const i of items) { if (i.start >= end) { flush(); end = ""; } const used = group.filter((g) => g.end > i.start).map((g) => g.col); i.col = 0; while (used.includes(i.col)) i.col++; group.push(i); if (i.end > end) end = i.end; }
    flush();
  }

  items(events, day) {
    const changed = new Map(this.previews.filter((p) => p.uid).map((p) => [p.uid, p.kind])), { fresh, move } = this.scene.params;
    const items = events.map((e) => ({ ...e, kind: { cancel: "going", reschedule: "old" }[changed.get(e.id)] || (e.id === fresh ? "fresh" : e.id === move ? "old" : "") }));
    for (const p of this.previews) if (p.kind !== "cancel" && dayOf(p.start) === day) items.push({ title: p.title, start: p.start, end: p.end, kind: "preview" });
    return items;
  }

  /* ---------- meeting details, opened next to the meeting like in Google Calendar ---------- */
  async peek(e, from) {
    this.unpeek();
    const pop = el("div", "pop"), draw = (people, event) => { const x = button("icon-btn", "", () => this.unpeek(), "x"); x.setAttribute("aria-label", "Close"); pop.replaceChildren(x, ...this.details(event, people)); place(); };
    const place = () => { // below the meeting if it fits, else above, else wherever there is room
      const r = from.getBoundingClientRect(), c = this.root.getBoundingClientRect(), z = c.width / this.root.offsetWidth || 1, top = (r.top - c.top) / z, h = pop.offsetHeight, max = this.root.clientHeight - h - 12;
      const under = top + r.height / z + 6; pop.style.top = Math.max(12, under <= max ? under : top - h - 6 >= 12 ? top - h - 6 : max) + "px";
      pop.style.left = Math.max(12, Math.min((r.left - c.left) / z, this.root.clientWidth - pop.offsetWidth - 12)) + "px";
    };
    pop.setAttribute("role", "dialog"); pop.setAttribute("aria-label", e.title); pop.from = from; this.root.append(pop); this.pop = pop; this.place_ = () => { if (this.pop === pop) place(); }; from.classList.add("open");
    draw(e.attendees.map((a) => ({ ...a, name: a.name || a.email })), e); pop.querySelector("button").focus({ preventScroll: true });
    const wait = pop.querySelector(".red"); if (wait) wait.disabled = true; // cancelling says who gets an email, so it needs the details
    try { // roles and notes come a moment later
      const r = await post("scene", { name: "meeting", params: { booking_id: e.id } });
      if (!r.ok) return; const { data } = await r.json(); if (this.pop !== pop) return;
      const at = [...pop.querySelectorAll("button, a")].indexOf(document.activeElement); draw(data.people, data.event); if (at >= 0) pop.querySelectorAll("button, a")[at]?.focus({ preventScroll: true });
    } catch { /* what the calendar already knew stays */ } finally { if (wait) wait.disabled = false; }
  }
  unpeek() { const p = this.pop; this.pop = null; if (!p) return; const inside = p.contains(document.activeElement); p.remove(); p.from.classList.remove("open"); if (inside) p.from.focus({ preventScroll: true }); }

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

  pickView() {
    const step = (n) => { this.pick = shiftMonth(this.pick, n); this.render(); };
    const g = el("div", "month"); "Su Mo Tu We Th Fr Sa".split(" ").forEach((d) => g.append(el("span", "", d)));
    const d = asDate(this.pick + "-01"), shown = this.days(); for (let i = 0; i < d.getUTCDay(); i++) g.append(el("div"));
    while (iso(d).startsWith(this.pick)) {
      const day = iso(d), b = button(shown.includes(day) ? "sel" : day === this.today() ? "today" : "", String(d.getUTCDate()), () => this.view(this.scene.name === "week" ? "week" : "day", day)); b.setAttribute("aria-label", longDay(day));
      g.append(b); d.setUTCDate(d.getUTCDate() + 1);
    }
    return [this.head(say(this.pick + "-01", { month: "long", year: "numeric" }), "", { step }), g];
  }

  peopleView({ people }, { query }) {
    const list = el("div", "people");
    people.forEach((p) => {
      const twin = people.some((q) => q !== p && q.name === p.name);
      const b = button("person", "", () => this.act.ask(twin ? `${p.name}, ${p.email}` : p.name)), t = el("div", "who-lines");
      t.append(el("b", "", p.name)); if (p.role) t.append(el("span", "role", p.role)); t.append(contactLines(p));
      if (p.last_met) t.append(el("span", "met", "Last met " + fmtDay(p.last_met)));
      b.append(avatar(p), t, icon("right")); list.append(b);
    });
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

  /* The page the model composed. Its words are only ever set as text, and its numbers come from the server. */
  canvasView({ blocks }, p) {
    const box = el("div", "scroll canvas");
    const draw = {
      stat: (b) => { const n = el("div", "stat"); n.append(el("b", "", b.value), el("span", "", b.label || { total_hours: "in meetings", meeting_count: "in this period" }[b.metric] || "")); return n; },
      bars: (b) => {
        const n = el("div", "bars"), max = Math.max(1, ...b.rows.map((r) => r.value));
        b.rows.forEach((r) => { const w = el("span", "track"), f = el("i"); f.style.width = (100 * r.value) / max + "%"; w.append(f); n.append(el("span", "name", r.label), w, el("span", "num", r.text)); });
        return b.rows.length ? n : el("p", "none", "No meetings in this period.");
      },
      days: (b) => {
        const n = el("div", "strips"), [lo, hi] = b.hours, at = (t) => Math.min(100, Math.max(0, ((inDay(t, dayOf(t)) / 60 - lo) / (hi - lo)) * 100));
        b.rows.forEach((r) => {
          const s = button("strip", "", () => this.load("day", { date: r.date })), w = el("span", "track");
          const part = (cls, a, z) => { const i = el("i", cls); i.style.left = at(a) + "%"; i.style.width = at(z) - at(a) + "%"; w.append(i); };
          part("gap", ...r.gap); r.events.forEach((e) => part("", e.start, e.end));
          s.append(el("span", "name", say(r.date, { weekday: "short", day: "numeric" })), w, el("span", "num", r.text)); n.append(s);
        });
        return n;
      },
      meetings: (b) => { const n = el("div", "rows"); n.append(...b.events.map((e) => this.row(e))); if (b.more) n.append(el("p", "none", `and ${b.more} more`)); if (!b.events.length) n.append(el("p", "none", "No meetings match.")); return n; },
      note: (b) => el("p", "note", b.text),
      action: (b) => button("secondary", b.label, () => this.act.ask(b.message)),
    };
    const caption = { bars: (b) => `${b.measure === "hours" ? "Hours" : "Meetings"} by ${{ person: "person", title: "meeting", day: "day", custom: "type" }[b.group_by]}`, days: () => "Longest open stretch each day", meetings: () => "Meetings" };
    blocks.forEach((b) => {
      if (!Object.hasOwn(draw, b.type)) return;
      const n = draw[b.type](b); if (!caption[b.type]) return box.append(n);
      const s = el("section"); s.append(el("h3", "", caption[b.type](b)), n); box.append(s);
    });
    return [this.head(p.title, p.start === p.end ? longDay(p.start) : `${fmtDay(p.start)} – ${fmtDay(p.end)}`), box];
  }
}
