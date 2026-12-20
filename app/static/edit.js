// The edit page of a meeting, laid out like Google Calendar's: when, where, who, and a message to the guests.
// It owns its inputs, so nothing typed here is lost while the chat goes on. Saving is the user's own
// confirmation: it writes right away, through the same scheduling rules as the assistant (Scheduler.edit).
import { post } from "./api.js";
import { avatar, button, dayOf, el, fmtDay, fmtTime, icon } from "./panel.js";

const guestNames = (people) => new Intl.ListFormat("en").format(people.map((p) => p.name));
const isLink = (s) => /^https:\/\//i.test(s);

// Sends a change. `unknown` means the answer got lost, so the change may have been made.
export async function change(path, body) {
  let r;
  try { r = await post("meeting/" + path, body); } catch { return { error: "The connection dropped.", unknown: true }; }
  const out = await r.json().catch(() => ({}));
  return r.ok ? out : { error: out.detail || "The change could not be saved.", unknown: r.status >= 500 };
}

export class Editor {
  // done({uid, text, told, error}) after a save; close() to leave without one.
  constructor({ event, people, today, thread, done, close }) {
    Object.assign(this, { event, today, thread, done, close });
    this.guests = people.filter((p) => !p.you); this.added = [];
    this.date = dayOf(event.start); this.start = event.start; this.asked = 0;
    const place = event.location || ""; this.place = place.startsWith("integrations:") ? "" : place; this.where = this.place;
    this.node = el("div", "view editor enter"); this.node.setAttribute("role", "form"); this.node.setAttribute("aria-label", `Edit ${event.title}`);
    this.build(); this.times();
  }

  get changes() {
    const c = {};
    if (this.start && this.start !== this.event.start) c.start = this.start;
    if (this.where.trim() && this.where.trim() !== this.place) c.location = this.where.trim();
    if (this.added.length) c.guests = this.added.map(({ name, email }) => ({ name, email }));
    return c;
  }
  get dirty() { return !!Object.keys(this.changes).length || this.date !== dayOf(this.event.start) || !!this.note?.value.trim() || !!this.email?.value.trim(); }

  build() {
    const head = el("div", "card-head"), x = button("icon-btn", "", () => this.leave(), "x"), t = el("div", "title");
    x.setAttribute("aria-label", "Close without saving"); x.title = "Close"; t.append(el("h2", "", this.event.title), el("div", "sub", "cal.com can't change a title or notes")); head.append(x, t);

    const body = el("div", "scroll form");
    const part = (ic, label, ...kids) => { const p = el("section", "part"), d = el("div"); d.append(el("h3", "", label), ...kids); p.append(icon(ic), d); body.append(p); return p; };

    // Like Google Calendar: the date opens a month, the start time opens a list, the end follows. Both are the browser's own controls.
    const when = el("div", "when-row"), date = el("label", "pick"); this.day = el("input"); Object.assign(this.day, { type: "date", min: this.today, value: this.date }); this.day.setAttribute("aria-label", "Date");
    this.dayText = el("span"); date.append(this.dayText, this.day);
    this.day.onclick = () => { try { this.day.showPicker(); } catch { /* typing the date still works */ } };
    this.day.onchange = () => { if (this.day.value >= this.today) this.goto(this.day.value); else this.day.value = this.date; };
    this.from = el("select", "pick"); this.from.setAttribute("aria-label", "Start time"); this.from.onchange = () => { this.start = this.from.value; this.say(""); this.ends(); this.sync(); };
    this.until = el("span", "until"); when.append(date, this.from, this.until);
    this.about = el("p", "sub"); this.about.setAttribute("aria-live", "polite");
    part("clock", "When", when, this.about);

    const where = el("input"); Object.assign(where, { type: "text", value: this.where, placeholder: "Address or https:// link", maxLength: 300 }); where.setAttribute("aria-label", "Location");
    where.oninput = () => { this.where = where.value; this.sync(); };
    part(isLink(this.place) ? "video" : "pin", "Where", where);

    this.people = el("div", "guests"); this.email = el("input"); Object.assign(this.email, { type: "email", placeholder: "Add a guest by email" }); this.email.setAttribute("aria-label", "Add a guest by email");
    const add = button("secondary", "Add", () => this.invite()), row = el("div", "add-row"); row.append(this.email, add);
    this.email.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); this.invite(); } }; this.email.oninput = () => this.sync();
    part("user", "Guests", this.people, row);

    this.note = el("textarea"); Object.assign(this.note, { rows: 2, maxLength: 500, placeholder: "Why it's moving (optional)" }); this.note.setAttribute("aria-label", "Message to guests"); this.note.oninput = () => this.sync();
    this.noteRow = part("notes", "Message to guests", this.note);

    const foot = el("div", "foot"); this.alert = el("p", "bad"); this.alert.setAttribute("role", "alert"); this.tells = el("p", "tells"); this.tells.setAttribute("aria-live", "polite");
    const b = el("div", "buttons"); this.save = button("primary", "Save", () => this.submit()); b.append(button("secondary", "Discard", () => this.close()), this.save);
    foot.append(this.alert, this.tells, b);
    this.node.append(head, body, foot); this.who(); this.sync();
  }

  who() {
    const line = (p, extra) => { const g = el("div", "guest still"), t = el("span"); t.append(el("b", "", p.name), el("small", "", [p.email, p.role].filter(Boolean).join(" · "))); g.append(avatar(p), t); if (extra) g.append(extra); return g; };
    const rows = this.guests.map((p) => line(p));
    this.added.forEach((p) => { const x = button("icon-btn", "", () => { this.added = this.added.filter((q) => q !== p); this.who(); this.sync(); }, "x"); x.setAttribute("aria-label", `Don't add ${p.email}`); rows.push(line(p, x)); });
    this.people.replaceChildren(...(rows.length ? rows : [el("p", "sub", "Only you")]));
  }

  invite() {
    const email = this.email.value.trim(); if (!email) return true;
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) { this.say("Enter a full email address, like jo@acme.com."); this.email.focus(); return false; }
    this.say(""); this.email.value = "";
    if (![...this.guests, ...this.added].some((p) => p.email.toLowerCase() === email.toLowerCase())) this.added.push({ name: email.split("@")[0], email });
    this.who(); this.sync(); return true;
  }

  goto(day) {
    if (day < this.today) return;
    this.date = this.day.value = day; this.start = `${day}T${(this.start || this.event.start).slice(11, 16)}`; // the time of day stays, as long as it is open
    this.say(""); this.times(); this.sync();
  }

  // The day's open times. If the one guest shares their calendar, only times that suit both.
  async times() {
    const ask = ++this.asked, one = this.guests.length === 1 && this.guests[0].shared && this.guests[0], p = { date: this.date, minutes: this.event.minutes, move: this.event.id };
    this.dayText.textContent = fmtDay(this.date); this.about.textContent = "Looking for open times…"; this.from.disabled = this.loading = true; this.sync();
    let open = null, unread = false, why = "Couldn't load the open times.";
    try {
      const r = await post("scene", one ? { name: "compare", params: { person: one.email, ...p } } : { name: "day", params: p }), out = await r.json();
      if (r.ok) { open = out.data.open; unread = !!out.data.person?.unread; } else if (r.status === 400) why = out.detail;
    } catch { /* said below */ }
    if (ask !== this.asked) return;
    this.from.disabled = this.loading = false;
    const at = (m) => `${this.date}T${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
    const ok = new Set([...(dayOf(this.event.start) === this.date ? [this.event.start] : []), ...(open || [])]);
    const list = [...new Set([...Array.from({ length: 21 }, (_, i) => at(480 + i * 30)), ...ok])].sort(), wanted = this.start;
    this.start = ok.has(wanted) ? wanted : "";
    const pick = new Option("Pick a time", ""); pick.hidden = true;
    this.from.replaceChildren(pick, ...list.map((t) => { const o = new Option(fmtTime(t) + (ok.has(t) ? "" : " · not open"), t); o.disabled = !ok.has(t); return o; }));
    this.from.value = this.start; this.ends();
    const whose = unread ? `${one.name}'s calendar couldn't be read, so only your times were checked.` : one ? `Open times suit you and ${one.name}.` : "Only open times can be picked.";
    this.about.textContent = !open ? why : !ok.size ? "No open times on this day." : this.start ? whose : `${fmtTime(wanted)} isn't open on this day. ${whose}`;
    this.sync();
  }
  ends() { // cal.com keeps a meeting's length when it moves
    const [h, m] = (this.start || "T00:00").slice(11).split(":").map(Number), end = h * 60 + m + this.event.minutes;
    this.until.textContent = this.start ? `– ${fmtTime(`${this.date}T${String(Math.floor(end / 60) % 24).padStart(2, "0")}:${String(end % 60).padStart(2, "0")}`)}` : "";
  }

  say(text) { this.alert.textContent = text; }
  sync() {
    const c = this.changes, told = [...this.guests, ...this.added], waiting = this.email?.value.trim();
    if (!this.save) return;
    this.noteRow.hidden = !(c.start && this.guests.length);
    this.save.disabled = this.busy || this.loading || !this.start || !(Object.keys(c).length || waiting);
    this.save.textContent = this.busy ? "Saving…" : told.length ? "Save and notify" : "Save";
    this.tells.textContent = !this.start && !this.loading ? "Pick a time." : told.length ? `${guestNames(told)} will get an email with the change.` : "Only you are in this meeting. Nobody else is notified.";
  }

  async submit() {
    if (this.busy || !this.invite()) return;
    const body = { thread_id: this.thread(), ...this.changes, ...(this.changes.start && this.note.value.trim() ? { message: this.note.value.trim() } : {}) };
    this.busy = true; this.say(""); this.sync();
    const out = await change(encodeURIComponent(this.event.id), body);
    this.busy = false;
    if (out.uid) return this.done(out);
    this.say(out.unknown ? `${out.error} It may have been saved: check the calendar before trying again.` : out.error);
    if (!out.unknown) this.times(); // the time may have just been taken
    this.sync();
  }

  // Leaving with changes asks once.
  leave() {
    if (this.busy) return;
    if (!this.dirty || this.warned) return this.close();
    this.warned = true; this.say("You have unsaved changes. Close again to discard them.");
  }
}
