// The calendar views are FullCalendar's. This file hands it our meetings and reports what was clicked or dragged.
// FullCalendar runs in "UTC" so the owner's wall-clock strings ("2026-06-18T16:30") are shown exactly as they are.
import { Calendar as FullCalendar, plugins } from "./calendar.bundle.js";

const LOOK = { // background and text colour by kind
  "": ["#1a73e8", "#ffffff"], past: ["#d2e3fc", "#33527e"], fresh: ["#0b8043", "#ffffff"], preview: ["#e8f0fe", "#174ea6"], old: ["#f1f3f4", "#5f6368"],
  going: ["#fbe9e9", "#b3261e"], busy: ["#ececee", "#5d5f62"], slot: ["#ffffff", "#0b8043"],
};
const TYPE = { day: "timeGrid", week: "timeGrid", compare: "timeGrid", month: "dayGridMonth", year: "multiMonthYear" };
const wall = (d) => d.toISOString().slice(0, 16);
const date = (d) => d.toISOString().slice(0, 10);

export class Calendar {
  // on: {now(), open(meeting, el), move(meeting, start, el, undo), slot(start), day(date), month(date), empty(start)}
  constructor(on) {
    this.node = document.createElement("div"); this.node.className = "cal-box";
    this.scene = {};
    const kind = (i) => i.event.extendedProps.kind || "", timed = () => this.cal.view.type === "timeGrid";
    this.cal = new FullCalendar(this.node, {
      plugins, timeZone: "UTC", locale: "en", now: on.now, headerToolbar: false, height: "100%", nowIndicator: true, scrollTimeReset: false,
      allDaySlot: false, slotDuration: "00:30", snapDuration: "00:15", slotEventOverlap: false, eventMinHeight: 18, eventShortHeight: 40,
      fixedWeekCount: false, dayMaxEvents: true, multiMonthMaxColumns: 3, singleMonthMinWidth: 140, aspectRatio: .9, eventDisplay: "block", eventOrder: "rank,start,-duration,title",
      eventTimeFormat: { hour: "numeric", minute: "2-digit", omitZeroMinute: true, meridiem: "short" }, slotHeaderFormat: { hour: "numeric", meridiem: "short" },
      eventClass: (i) => `cal-ev ${kind(i)}`, eventTimeClass: (i) => (["slot", "busy"].includes(kind(i)) ? "gone" : ""),
      dayHeaders: true, dayHeaderFormat: { weekday: "short", day: "numeric", omitCommas: true },
      dayCellClass: (i) => { const n = this.scene.counts?.[date(i.date)]; return n && !i.isOther ? `busy-${Math.min(3, n)}` : ""; },
      eventDidMount: (i) => { i.el.dataset.booking = i.event.id; i.el.title = i.event.extendedProps.slot ? `${i.event.title}, open` : i.event.title; },
      eventDurationEditable: false, dragRevertDuration: 150, eventDragMinDistance: 5,
      eventAllow: (to) => wall(to.start) >= on.now(),
      eventClick: (i) => { const { item, slot } = i.event.extendedProps; i.jsEvent.stopPropagation(); if (slot) on.slot(slot); else if (item) on.open(item, i.el); },
      eventDrop: (i) => on.move(i.event.extendedProps.item, wall(i.event.start), () => this.find(i.event.id), () => i.revert()),
      datesSet: (i) => { if (this.scene.view === "year" && i.view.type === "dayGridMonth") on.month(date(i.view.currentStart)); }, // a month's name in the year view
      navLinks: true, moreLinkClick: (i) => { on.day(date(i.date)); }, navLinkDayClick: (d) => on.day(date(d)),
      dateClick: (i) => { if (this.scene.lanes) return; if (timed()) on.empty(wall(i.date)); else on.day(date(i.date)); },
    });
  }

  find(id) { return this.node.querySelector(`[data-booking="${CSS.escape(id)}"]`); }

  // scene: {view, start, end, items, slots, minutes, counts, lanes}. Dates are inclusive.
  draw(scene) {
    const { view, start, end, items = [], slots = [], minutes, lanes } = this.scene = scene, next = (day) => { const d = new Date(day + "T00:00Z"); d.setUTCDate(d.getUTCDate() + 1); return date(d); };
    const events = items.map((i, n) => ({ id: i.id || `x${n}`, title: i.title, start: i.start, end: i.end, editable: !!i.drag, interactive: !!i.id, ...this.look(i.kind), extendedProps: { item: i.id ? i : null, kind: i.kind, rank: { preview: 0, old: 1, going: 1 }[i.kind] ?? 2 } }));
    slots.forEach((s, n) => { // open times can start before the last one ends, so each is drawn up to the next
      const till = wall(new Date(Date.parse(s.at + "Z") + minutes * 6e4)), after = slots.slice(n + 1).find((x) => x.at > s.at && x.at < till);
      events.push({ id: `s${n}`, title: s.label, start: s.at, end: after?.at || till, interactive: true, ...this.look("slot"), extendedProps: { slot: s.start, kind: "slot", rank: 3 } });
    });
    this.cal.batchRendering(() => {
      this.cal.changeView(TYPE[view], TYPE[view] === "timeGrid" ? { start, end: next(end) } : start);
      this.cal.setOption("dayHeaders", view !== "day"); this.cal.setOption("dayHeaderContent", lanes && ((i) => ({ domNodes: [lanes[date(i.date) === start ? 0 : 1]()] }))); this.cal.setOption("navLinks", !lanes); this.cal.setOption("editable", items.some((i) => i.drag)); this.cal.setOption("events", events);
    });
    if (!this.drawn) { this.drawn = true; this.cal.render(); }
  }
  look(kind = "") { const [color, contrastColor] = LOOK[kind] || LOOK[""]; return { color, contrastColor }; }

  // Brings the time that matters into view, with an hour above it. Again after layout: a view that just changed has new row heights.
  scroll(time) {
    const to = `${String(Math.max(0, +time.slice(0, 2) - 1)).padStart(2, "0")}:${time.slice(3, 5)}`, scene = this.scene, go = () => { if (this.scene === scene) this.cal.scrollToTime(to); };
    go(); requestAnimationFrame(() => requestAnimationFrame(go));
  }
}
