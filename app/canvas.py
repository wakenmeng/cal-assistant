"""The page the model composes itself, in A2UI (a2ui.org), Google's format for UI written by agents.

Nothing here draws or defines components. The model writes A2UI using the official basic catalog and
the official Vega chart catalog, so any Vega-Lite chart works. The A2UI SDK describes the catalogs to
the model and checks what it wrote, Altair checks the charts against the Vega-Lite schema, and the
A2UI web renderer draws the result (web/a2ui.js).

What this file adds is the data. The model never gets to write numbers: it points at the tables and
values below, which are made from the calendar and the saved contacts, and the chart library does the adding up.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import altair
from a2ui.catalog_transformers import ComponentPruningTransformer, FunctionPruningTransformer
from a2ui.core.basic_catalog import BasicCatalog
from a2ui.core.exceptions import A2uiError
from a2ui.core.schema import ProtocolVersion
from a2ui.inference_formats import to_message_dicts
from a2ui.parser import A2uiPart
from a2ui.processor import A2uiRequestProcessor, CatalogConfig
from jsonschema import ValidationError
from pydantic import BaseModel, Field

from app.scheduling import GuardError

# Left out: form fields, which have nothing to submit to, and everything that loads or opens a URL.
COMPONENTS = ["Text", "Row", "Column", "List", "Card", "Tabs", "Divider", "Button"]
FUNCTIONS = ["formatString", "formatNumber", "formatDate", "pluralize"]

_processor = A2uiRequestProcessor([
    CatalogConfig(BasicCatalog(ProtocolVersion.V1_0), transformers=[
        ComponentPruningTransformer(COMPONENTS), FunctionPruningTransformer(FUNCTIONS)]).transformed_catalog,
    CatalogConfig.from_path(str(Path(__file__).with_name("vegachart_catalog.json"))).transformed_catalog,
])

TABLES = {
    "meetings": ["title", "person", "role", "group", "date", "day", "start", "end", "start_hour", "end_hour", "hours", "when"],
    "open_time": ["date", "day", "start", "end", "start_hour", "end_hour", "hours", "when"],
    "contacts": ["name", "role", "company", "group"],
}
NEEDS_DATES = re.compile(r"\$\{?/(meetings|open_time|meeting_count|total_hours|longest_open)\b")

GUIDE = """Compose a page on the panel about the saved contacts, or about the meetings between two dates
(start_date and end_date, YYYY-MM-DD, inclusive, at most 31 days; leave them out for a page only about contacts). Use it when no other tool shows the answer, or when the user asks for a chart. Any chart
Vega-Lite can draw works: pie, donut, bar, stacked bar, line, area, heatmap, timeline.

`ui` is one A2UI Express block, as described below. It goes in this argument, never in a reply:
the user would see the code instead of the page.

Data, already in the surface's data model. Point at it, and never type a number, a total or a meeting yourself:
- $/meeting_count, $/total_hours (numbers), $/longest_open/day, /when, /hours (the longest open stretch)
- $/contact_count (number of saved contacts)
- $/meetings, $/open_time and $/contacts, lists for templates. The same three are the charts' tables: set the spec's
  data to {name: "meetings"}, {name: "open_time"} or {name: "contacts"}. No other data is allowed. Let Vega-Lite
  aggregate: to count contacts by role, use {aggregate: "count"} with the field role.
- contacts, one row each: name, role ("Investor"), company, group. Role and company are "Unknown" if not saved.
- meetings, one row each: title, person (the guests), role (the first guest's, from contacts), group, date, day ("Mon Dec 21"), start, end (date-times),
  start_hour, end_hour (decimals, 14.5 is 2:30 PM), hours (length), when (readable day and time).
- open_time, one row per open stretch on a weekday inside meeting hours: the same columns without title, person, role, group.
- `group` comes from the `groups` argument: your own categories, each with words found in its meetings' titles or
  its contacts' roles. Everything else is "Other", so it also folds many small slices into one.

Style: the page already shows the title and dates, so don't repeat them. Use 1-4 pieces: the key number in a
"# " heading with a short caption under it, then a chart. Give charts axis and legend titles a person would write,
or title: null. Use sort: null to keep days in order. A pie needs theta and color; prefer bars above six parts,
unless the user asked for a pie. A pie can only be read with few parts: if there may be more than 7, keep the 6
largest and fold the rest into "Other" with this transform, then color by slice (for hours, the first op is
{op: "sum", field: "hours", as: "n"}). The legend explains it, so don't mention it in a caption:
transform: [{joinaggregate: [{op: "count", as: "n"}], groupby: ["role"]}, {window: [{op: "dense_rank", as: "rank"}], sort: [{field: "n", order: "descending"}, {field: "role"}]}, {calculate: "datum.rank <= 6 ? datum.role : 'Other'", as: "slice"}]
color: {field: "slice", type: "nominal", sort: {field: "rank", op: "min"}, title: null}, order: {field: "rank", aggregate: "min"}
End with a Button only if there is an obvious next step: its Event("ask", userMessage="...") is sent as the user's
message. The app returns the numbers it calculated, so you can talk about them.

Example:
<a2ui>
surface("page")
total = Text(formatString("# ${/total_hours} hours"))
share = VegaChart({data: {name: "meetings"}, mark: {type: "arc", innerRadius: 60}, encoding: {theta: {field: "hours", aggregate: "sum", title: "Hours"}, color: {field: "person", type: "nominal", title: null}}}, 280)
root = Column([total, Text("in meetings this week", "caption"), share])
</a2ui>

""" + _processor.prompt_snippet


class Group(BaseModel):
    label: str = Field(max_length=40)
    title_contains: list[str] = Field(description="Words found in the titles of this group's meetings, or the roles of its contacts")


def compose(ui: str, data: dict[str, Any]) -> list[dict]:
    """The A2UI messages that draw `ui` with `data`. Raises GuardError, worded for the model, if it can't be drawn."""
    if "<a2ui>" not in ui:
        ui = f"<a2ui>\n{ui}\n</a2ui>"
    try:
        parts = [p for p in _processor.parse_response(ui) if isinstance(p, A2uiPart)]
    except A2uiError as e:
        raise GuardError(f"This is not valid A2UI: {e}") from e
    made = [m["createSurface"] for p in parts for m in to_message_dicts(p.a2ui) if "createSurface" in m]
    if len(made) != 1:
        raise GuardError("Write exactly one surface, with a root.")
    for c in made[0]["components"]:
        if c["component"] == "VegaChart":
            c["spec"] = _chart(c["spec"], data)
    # Ours replaces any data the model wrote.
    return [{"version": "1.0", "createSurface": made[0] | {"dataModel": data}}]


def _chart(spec: Any, data: dict[str, Any]) -> dict:
    if not isinstance(spec, dict):
        raise GuardError("A VegaChart's spec must be a Vega-Lite object.")
    spec = {k: v for k, v in spec.items() if k not in ("$schema", "usermeta", "datasets")}
    used, fields, made = set(), set(), {"key", "value"}  # key and value: what fold calls its columns
    for key, value in _walk(spec):
        if key == "data":
            if not (isinstance(value, dict) and list(value) == ["name"] and value["name"] in TABLES):
                raise GuardError(f'Chart data must be {{name: "meetings"}}, {{name: "open_time"}} or {{name: "contacts"}}, '
                                 f"not {str(value)[:200]}. If those tables don't have it, say so in words.")
            if value["name"] not in data:
                raise GuardError(f"Give start_date and end_date to use {value['name']}.")
            used.add(value["name"])
        elif key in ("url", "href") or (key in ("mark", "type") and value == "image"):
            raise GuardError("Charts can't link to or load anything.")
        elif key == "field" and isinstance(value, str):
            fields.add(value)
        elif key == "as":
            made |= {value} if isinstance(value, str) else set(value)
    if not used:
        raise GuardError('The chart has no data. Set data: {name: "meetings"}, {name: "open_time"} or {name: "contacts"}.')
    if unknown := fields - made - {f for t in used for f in TABLES[t]}:
        raise GuardError(f"No column {', '.join(sorted(unknown))}. Columns: "
                         + "; ".join(f"{t}: {', '.join(TABLES[t])}" for t in sorted(used)))
    try:
        altair.Chart.from_dict(spec)
    except ValidationError as e:
        at = ".".join(str(p) for p in e.absolute_path)
        raise GuardError(f"Not a valid Vega-Lite chart{f' at {at}' if at else ''}: {e.message[:300]}") from e
    return spec | {"datasets": {t: data[t] for t in sorted(used)}}


def _walk(node: Any):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k, v
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def row(start: datetime, end: datetime) -> dict:
    """The time columns both tables share, in the owner's wall-clock time."""
    clock = lambda t: t.strftime("%Y-%m-%dT%H:%M")  # noqa: E731
    say = lambda t: t.strftime("%-I:%M %p")  # noqa: E731
    midnight = start.replace(hour=0, minute=0)
    hour = lambda t: round((t.replace(tzinfo=None) - midnight.replace(tzinfo=None)).total_seconds() / 3600, 2)  # noqa: E731
    return {"date": clock(midnight), "day": start.strftime("%a %b %-d"), "start": clock(start), "end": clock(end),
            "start_hour": hour(start), "end_hour": hour(end), "hours": round((end - start).total_seconds() / 3600, 2),
            "when": f"{start.strftime('%a %b %-d')}, {say(start)} – {say(end)}"}


def about(text: str | None) -> tuple[str, str]:
    """(role, company) from how a contact is described: "investor at Elm Capital", "Investor, Elm Capital"."""
    m = re.match(r"(.+?)(?: at |, (?=[A-Z]))(.+)", text or "")
    role, company = m.groups() if m else (text or "", "")
    role = role.split(",")[0].strip()  # "designer, contractor" is a designer
    return role[:1].upper() + role[1:] or "Unknown", company or "Unknown"


def summary(data: dict[str, Any]) -> str:
    """The numbers behind the page, so the model can talk about what it just drew."""
    lines = []
    if "contacts" in data:
        lines.append(f"{data['contact_count']} saved contacts")
        for col in ("role", "company", "group"):
            top = Counter(r[col] for r in data["contacts"] if r[col]).most_common(12)
            if top:
                lines.append(f"contacts by {col}: " + ", ".join(f"{k} {n}" for k, n in top))
    if "meetings" not in data:
        return "Shown. " + "\n".join(lines)
    lines.append(f"{data['meeting_count']} meetings, {data['total_hours']:g} hours in total")
    for col in ("person", "role", "title", "group", "day"):
        totals: dict[str, float] = {}
        for r in data["meetings"]:
            if r.get(col):
                totals[r[col]] = totals.get(r[col], 0) + r["hours"]
        if totals:
            top = list(totals.items()) if col == "day" else sorted(totals.items(), key=lambda x: -x[1])[:12]
            lines.append(f"hours by {col}: " + ", ".join(f"{k} {v:g}" for k, v in top))
    if data["longest_open"]["hours"]:
        lines.append(f"longest open stretch: {data['longest_open']['when']} ({data['longest_open']['hours']:g} hours)")
    return "Shown. " + "\n".join(lines)
