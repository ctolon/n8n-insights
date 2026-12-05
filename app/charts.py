"""Charts for PDF and HTML output, drawn on the server: no browser, no scripts, no extra dependency.

A chart is laid out once as plain shapes (rectangles, lines, text). The shapes are then written as inline SVG
(HTML report) or as a ReportLab drawing (PDF). The input is a dataset Result that is already redacted, so a chart
shows exactly the labels its table shows.

``CHARTS`` repeats, per dataset, the charts the pages declare in ``app/templates`` — keep the two in step.
"""
from __future__ import annotations

import html
import math
import re
from dataclasses import dataclass, field

from .analytics.base import Result

# The light theme of app.css: a report is always printed on white.
COLORS = {"s1": "#257de0", "s2": "#f47230", "s3": "#00b894", "s4": "#f2a600", "good": "#0aac23", "critical": "#dc3c3d",
          "neutral": "#a0a7b2"}
AUTO = ["s1", "s2", "s3", "s4"]  # a fixed order; anything beyond four arrives folded into "other"
INK, INK2, GRID, AXIS = "#161a21", "#566070", "#e5e7eb", "#c5cad3"
WIDTH, HEIGHT = 480, 236
MAX_CATEGORIES = 30  # vertical bars over names (not time): more than this is unreadable on a page


@dataclass(frozen=True)
class Chart:
    title: str
    kind: str  # line | bar | stacked | hbar
    x: str
    series: str  # "key:Label:color,…" as in the templates, or "auto" to take meta.series
    fmt: str = "int"
    top: int = 12  # hbar: how many bars
    sort: str = ""  # order rows by this column, largest first
    prev: str = ""  # "key:Label": a dashed reference line


_RUNS = "success:Successful:good,failed:Failed:critical,other:Other:neutral"
CHARTS: dict[str, list[Chart]] = {
    "time_saved_timeline": [Chart("Time saved", "bar", "bucket", "saved_h:Hours saved:good", fmt="num")],
    "time_saved": [Chart("Workflows that save most", "hbar", "workflow", "saved_h:Hours saved:good", fmt="num", top=10,
                         sort="saved_h")],
    "insights_history": [Chart("Production executions over the long run", "stacked", "bucket",
                               "success:Successful:good,failed:Failed:critical")],
    "timeline": [Chart("Execution timeline", "stacked", "bucket", _RUNS),
                 Chart("Error rate", "line", "bucket", "error_rate:Error rate:critical", fmt="pct",
                       prev="prev_error_rate:Previous period"),
                 Chart("Execution duration", "line", "bucket", "p50_ms:p50:s1,p95_ms:p95:s2", fmt="ms")],
    "by_mode": [Chart("Trigger mix", "hbar", "mode", "total:Executions:s1")],
    "by_status": [Chart("By status", "hbar", "status", "total:Executions:s1")],  # a ring on the page
    "agent_status": [Chart("Runs by state", "hbar", "status", "runs:Runs:s1")],
    "duration_hist": [Chart("Duration distribution", "stacked", "bucket", "ok:Not failed:s1,failed:Failed:critical")],
    "workflow_stats": [Chart("Busiest workflows", "hbar", "workflow", "total:Executions:s1", top=10, sort="total"),
                       Chart("Slowest workflows", "hbar", "workflow", "p95_ms:p95 duration:s2", fmt="ms", top=10,
                             sort="p95_ms")],
    "error_trend": [Chart("Error groups over time", "stacked", "bucket", "auto")],
    "error_categories": [Chart("Failures by category", "hbar", "category", "count:Failures:critical")],
    "error_node_types": [Chart("Failures by node type", "hbar", "node_type", "count:Failures:critical", top=10)],
    "error_workflows": [Chart("Top failing workflows", "hbar", "workflow", "failed:Failures:critical", top=10)],
    "slo": [Chart("Error budget used", "hbar", "workflow", "budget_used:Budget used:critical", fmt="pct", top=10)],
    "recovery": [Chart("Time in incident", "hbar", "workflow", "downtime_ms:Time in incident:critical", fmt="ms", top=10)],
    "reliability": [Chart("Raw vs. effective error rate", "line", "bucket",
                          "error_rate:Raw:critical,eff_error_rate:Effective:s1", fmt="pct"),
                    Chart("Retries and recoveries", "bar", "bucket", "retries:Retry attempts:s1,recovered:Recovered:s3")],
    "node_perf": [Chart("Slowest nodes", "hbar", "label", "p95_ms:p95 per execution:s2", fmt="ms", top=10),
                  Chart("Nodes that fail most", "hbar", "label", "failed:Sampled executions it failed in:critical",
                        top=10, sort="failed")],
    "ai_usage": [Chart("Estimated tokens in range", "hbar", "label", "estimate:Estimated tokens:s1", top=8,
                       sort="estimate")],
    "queue_lag": [Chart("Queue lag", "line", "bucket", "p50_ms:p50:s1,p95_ms:p95:s2,p99_ms:p99:s3", fmt="ms")],
    "concurrency": [Chart("Concurrent executions", "bar", "bucket", "peak:Peak concurrency:s1")],
    "credential_usage": [Chart("Most shared credentials", "hbar", "name", "workflows:Workflows:s1", top=10)],
    "node_usage": [Chart("Most used node types", "hbar", "node_type", "workflows:Workflows:s1", top=10)],
    "agent_timeline": [Chart("Agent runs", "stacked", "bucket", "success:Succeeded:good,failed:Failed:critical,"
                             "other:Other:neutral"),
                       Chart("Tokens", "bar", "bucket", "tokens:Tokens:s1"),
                       Chart("Cost", "bar", "bucket", "cost:Cost:s2", fmt="num")],
    "agents": [Chart("Busiest agents", "hbar", "name", "runs:Runs:s1", top=8)],
    "project_timeline": [Chart("Executions by project", "stacked", "bucket", "auto")],
    "project_stats": [Chart("Executions by project", "hbar", "project", "total:Executions:s1", top=10),
                      Chart("Failures by project", "hbar", "project", "failed:Failures:critical", top=10, sort="failed")],
    "owner_stats": [Chart("Executions by owner", "hbar", "label", "total:Executions:s1", top=10)],
    "editors": [Chart("Versions saved", "hbar", "label", "versions:Versions saved:s1", top=10)],
    "instance_roles": [Chart("Accounts by instance role", "stacked", "role", "active:Active:s1,disabled:Disabled:neutral")],
    "project_access": [Chart("Members by project role", "stacked", "project",
                             "admins:Admins:s1,editors:Editors:s2,viewers:Viewers:s3,other:Other:neutral")],
    "roles": [Chart("Scopes granted per role", "hbar", "name", "scopes:Scopes:s1", top=16, sort="scopes")],
    "resource_projects": [Chart("Resources by project", "stacked", "project", "workflows:Workflows:s1,"
                                "credentials:Credentials:s2,data_tables:Data tables:s3,variables:Variables:s4,"
                                "agents:Agents:neutral")],
    "credential_types": [Chart("Credentials by type", "stacked", "type", "used:In use:s1,unused:Not used:neutral")],
    "license_daily": [Chart("Usage in this period", "line", "bucket", "cumulative:Used so far:s1,projected:Projected:s2",
                            prev="pace:Even pace to the quota"),
                      Chart("Per day", "stacked", "bucket", "counted:Counted:s1,excluded:Not counted:neutral")],
    "license_projects": [Chart("Consumption by project", "hbar", "project", "counted:Counted executions:s1", top=10)],
    "license_workflows": [Chart("Top consuming workflows", "hbar", "workflow", "counted:Counted executions:s1", top=10)],
    "storage_growth": [Chart("New execution data", "bar", "bucket", "bytes:New data:s1", fmt="bytes")],
    "storage_workflows": [Chart("Workflows filling the storage", "hbar", "workflow", "bytes:Execution data:s1",
                                fmt="bytes", top=10)],
}


@dataclass
class Figure:
    """A chart with its data picked out of a Result: everything needed to draw it."""
    title: str
    kind: str
    fmt: str
    labels: list[str]
    series: list[tuple[str, str, list]]  # (label, colour, values)
    prev: tuple[str, list] | None = None
    time_axis: bool = False
    note: str = ""
    shapes: list[tuple] = field(default_factory=list)
    width: int = WIDTH
    height: int = HEIGHT


# ----------------------------------------------------------------------------- data
def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or isinstance(v, float) and not math.isfinite(v):
        return None
    return v


_BUCKET = re.compile(r"^(\d{4})-(\d{2})(?:-(\d{2})(?:[ T](\d{2}):(\d{2}))?)?")
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def bucket_label(value) -> str:
    """"2026-11", "2026-11-27", "2026-11-27 14:00" -> a short axis label."""
    m = _BUCKET.match(str(value))
    if not m or not 1 <= int(m[2]) <= 12:
        return str(value)
    month = _MONTHS[int(m[2]) - 1]
    if not m[3]:
        return f"{month} {m[1]}"
    date = f"{month} {int(m[3])}"
    if not m[4]:
        return date
    return date if (m[4], m[5]) == ("00", "00") else f"{m[4]}:{m[5]}"


def _series(chart: Chart, result: Result) -> list[tuple[str, str, str]]:
    if chart.series == "auto":
        got = result.meta.get("series") or []
        return [(s["key"], str(s["label"]), COLORS["neutral" if s["key"] == "other" else AUTO[i % 4]])
                for i, s in enumerate(got)]
    out = []
    for part in chart.series.split(","):
        key, label, color = (part.split(":") + ["s1"])[:3]
        out.append((key, label, COLORS[color]))
    return out


def figure(chart: Chart, result: Result) -> Figure | None:
    """Pick the chart's data out of a Result; None when there is nothing to draw."""
    series = _series(chart, result)
    rows = result.rows
    if chart.sort:
        rows = sorted((r for r in rows if _num(r.get(chart.sort)) is not None), key=lambda r: -r[chart.sort])
    note = ""
    if chart.kind == "hbar":
        rows = [r for r in rows if any(_num(r.get(key)) for key, _l, _c in series)][:chart.top]
    time_axis = bool(rows) and chart.kind != "hbar" and _BUCKET.match(str(rows[0].get(chart.x))) is not None
    if chart.kind != "hbar" and not time_axis and len(rows) > MAX_CATEGORIES:
        note = f"first {MAX_CATEGORIES} of {len(rows)}"
        rows = rows[:MAX_CATEGORIES]
    data = [(label, color, [_num(r.get(key)) for r in rows]) for key, label, color in series]
    if not rows or not any(v for _l, _c, values in data for v in values):
        return None
    prev = None
    if chart.prev:
        key, _, label = chart.prev.partition(":")
        values = [_num(r.get(key)) for r in rows]
        if any(v is not None for v in values):
            prev = (label or "Previous period", values)
    fig = Figure(chart.title, chart.kind, chart.fmt, [str(r.get(chart.x) if r.get(chart.x) is not None else "—") for r in rows],
                 data, prev, time_axis, note)
    _layout(fig)
    return fig


def figures(name: str, result: Result) -> list[Figure]:
    """Every chart declared for a dataset that has data in this result."""
    if not result.rows:
        return []
    return [f for f in (figure(c, result) for c in CHARTS.get(name, [])) if f is not None]


# ----------------------------------------------------------------------------- layout
def _value(fmt: str, v) -> str:
    from . import exports

    if v is None:
        return "—"
    if fmt == "ms":
        return exports.human_ms(v)
    if fmt == "bytes":
        return exports.human_bytes(v)
    if fmt == "pct":
        return f"{v:,.1f}".rstrip("0").rstrip(".") + "%"
    if fmt == "num":
        return f"{v:,.2f}".rstrip("0").rstrip(".")
    if abs(v) >= 10_000:
        for limit, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
            if abs(v) >= limit:
                return f"{v / limit:.1f}".rstrip("0").rstrip(".") + unit
    return f"{v:,.0f}" if float(v).is_integer() else f"{v:,.1f}"


def _width(text: str, size: float) -> float:
    return len(text) * size * 0.56  # close enough for the sans-serif fonts used in both outputs


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _scale(top: float) -> tuple[float, list[float]]:
    """A round axis maximum and its ticks."""
    if top <= 0:
        return 1.0, [0.0, 1.0]
    raw = top / 4
    power = 10 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw)
    count = math.ceil(top / step - 1e-9)
    return step * count, [step * i for i in range(count + 1)]


def _legend(fig: Figure, y: float) -> float:
    """Draw the legend when there is more than one thing to tell apart; returns the y below it."""
    items = [(label, color, False) for label, color, _v in fig.series]
    if fig.prev:
        items.append((fig.prev[0], COLORS["neutral"], True))
    if len(items) < 2:
        return y
    x = 0.0
    for label, color, dashed in items:
        label = _clip(label, 34)
        w = 13 + _width(label, 8.5) + 12
        if x and x + w > fig.width:
            x, y = 0.0, y + 13
        if dashed:
            fig.shapes.append(("line", x, y + 4, x + 9, y + 4, color, 1.4, "3 2"))
        else:
            fig.shapes.append(("rect", x, y, 8, 8, color))
        fig.shapes.append(("text", x + 13, y + 7.5, label, 8.5, "start", INK2, False))
        x += w
    return y + 16


def _layout(fig: Figure) -> None:
    title = fig.title + (f" ({fig.note})" if fig.note else "")
    fig.shapes.append(("text", 0, 11, title, 10.5, "start", INK, True))
    top = _legend(fig, 20)
    if fig.kind == "hbar":
        _layout_hbar(fig, top)
    else:
        _layout_vertical(fig, top)


def _layout_hbar(fig: Figure, top: float) -> None:
    n = len(fig.labels)
    totals = [sum(max(values[i] or 0, 0) for _l, _c, values in fig.series) for i in range(n)]
    labels = [_clip(label, 30) for label in fig.labels]
    value_text = [_value(fig.fmt, t) for t in totals]
    left = min(max(_width(label, 9) for label in labels) + 8, fig.width * 0.42)
    right = max(_width(t, 8.5) for t in value_text) + 8
    plot = fig.width - left - right
    peak = max(totals) or 1
    row = 20
    fig.shapes.append(("line", left, top, left, top + n * row, AXIS, 1, ""))
    for i in range(n):
        y = top + i * row
        fig.shapes.append(("text", left - 6, y + 13, labels[i], 9, "end", INK2, False))
        x = left
        for _label, color, values in fig.series:
            w = plot * max(values[i] or 0, 0) / peak
            if w > 0:
                fig.shapes.append(("rect", x + 0.5, y + 4, max(w - 1, 0.8), 12, color))
                x += w
        fig.shapes.append(("text", x + 5, y + 13, value_text[i], 8.5, "start", INK, False))
    fig.height = int(top + n * row + 6)


def _layout_vertical(fig: Figure, top: float) -> None:
    n = len(fig.labels)
    stacked = fig.kind == "stacked"
    if stacked:
        peak = max(sum(max(values[i] or 0, 0) for _l, _c, values in fig.series) for i in range(n))
    else:
        peak = max((v for _l, _c, values in fig.series for v in values if v is not None), default=0)
    if fig.prev:
        peak = max(peak, max((v for v in fig.prev[1] if v is not None), default=0))
    limit, ticks = _scale(peak)
    tick_text = [_value(fig.fmt, t) for t in ticks]
    left = max(_width(t, 8.5) for t in tick_text) + 8
    right, bottom = 6, fig.height - 20
    plot_w, plot_h = fig.width - left - right, bottom - top - 4
    y_of = lambda v: bottom - plot_h * v / limit  # noqa: E731
    for t, text in zip(ticks, tick_text, strict=True):
        y = y_of(t)
        fig.shapes.append(("line", left, y, fig.width - right, y, AXIS if t == 0 else GRID, 1, ""))
        fig.shapes.append(("text", left - 5, y + 3, text, 8.5, "end", INK2, False))
    band = plot_w / n
    center = lambda i: left + band * (i + 0.5)  # noqa: E731
    # x labels: as many as fit, evenly spread
    fit = int((band - 6) / (8.5 * 0.56))  # names are cut to their bar's width before any is skipped
    shown = [bucket_label(label) if fig.time_axis else _clip(label, max(6, min(fit, 22))) for label in fig.labels]
    room = max(_width(s, 8.5) for s in shown) + 10
    step = max(1, math.ceil(n / max(1, int(plot_w // room))))
    for i in range(0, n, step):
        fig.shapes.append(("text", center(i), bottom + 12, shown[i], 8.5, "middle", INK2, False))
    if fig.kind == "line":
        for _label, color, values in fig.series:
            _polyline(fig, [(center(i), y_of(v)) for i, v in enumerate(values) if v is not None], color, 1.8, "", n <= 40)
    else:
        k = 1 if stacked else len(fig.series)
        bar = min(band * 0.76 / k, 22)
        for i in range(n):
            x = center(i) - bar * k / 2
            base = 0.0
            for j, (_label, color, values) in enumerate(fig.series):
                v = max(values[i] or 0, 0)
                if not v:
                    continue
                h = plot_h * v / limit
                if stacked:
                    y = y_of(base + v)
                    fig.shapes.append(("rect", x, y, bar, max(h - (1 if h > 3 else 0), 0.6), color))
                    base += v
                else:
                    fig.shapes.append(("rect", x + j * bar + 0.5, y_of(v), max(bar - 1, 0.8), h, color))
    if fig.prev:
        _polyline(fig, [(center(i), y_of(v)) for i, v in enumerate(fig.prev[1]) if v is not None], COLORS["neutral"],
                  1.3, "4 3", False)


def _polyline(fig: Figure, points: list[tuple[float, float]], color: str, width: float, dash: str, dots: bool) -> None:
    if len(points) > 1:
        fig.shapes.append(("poly", points, color, width, dash))
    if dots or len(points) == 1:
        fig.shapes += [("dot", x, y, 2.2, color) for x, y in points]


# ----------------------------------------------------------------------------- output
def svg(fig: Figure) -> str:
    """Inline SVG: shapes and escaped text only."""
    e = html.escape
    f = lambda v: f"{v:.1f}".rstrip("0").rstrip(".")  # noqa: E731
    out = [f'<svg viewBox="0 0 {fig.width} {fig.height}" width="{fig.width}" '
           f'height="{fig.height}" role="img" aria-label="{e(fig.title)}" font-family="-apple-system,Segoe UI,Roboto,'
           'Helvetica,Arial,sans-serif">']
    for s in fig.shapes:
        kind = s[0]
        if kind == "rect":
            out.append(f'<rect x="{f(s[1])}" y="{f(s[2])}" width="{f(s[3])}" height="{f(s[4])}" rx="1.5" fill="{s[5]}"/>')
        elif kind == "line":
            dash = f' stroke-dasharray="{s[7]}"' if s[7] else ""
            out.append(f'<line x1="{f(s[1])}" y1="{f(s[2])}" x2="{f(s[3])}" y2="{f(s[4])}" stroke="{s[5]}" '
                       f'stroke-width="{s[6]}"{dash}/>')
        elif kind == "poly":
            dash = f' stroke-dasharray="{s[4]}"' if s[4] else ""
            points = " ".join(f"{f(x)},{f(y)}" for x, y in s[1])
            out.append(f'<polyline points="{points}" fill="none" stroke="{s[2]}" stroke-width="{s[3]}" '
                       f'stroke-linejoin="round" stroke-linecap="round"{dash}/>')
        elif kind == "dot":
            out.append(f'<circle cx="{f(s[1])}" cy="{f(s[2])}" r="{s[3]}" fill="{s[4]}"/>')
        elif kind == "text":
            weight = ' font-weight="600"' if s[7] else ""
            out.append(f'<text x="{f(s[1])}" y="{f(s[2])}" font-size="{s[4]}" text-anchor="{s[5]}" fill="{s[6]}"{weight}>'
                       f"{e(str(s[3]))}</text>")
    out.append("</svg>")
    return "".join(out)


def drawing(fig: Figure, width: float, font: str, bold: str):
    """The same shapes as a ReportLab drawing, scaled to ``width`` points."""
    from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, Rect, String
    from reportlab.lib.colors import HexColor

    k = width / fig.width
    h = fig.height
    d = Drawing(fig.width * k, h * k)
    d.scale(k, k)
    dashes = lambda spec: [float(x) for x in spec.split()] if spec else None  # noqa: E731
    for s in fig.shapes:
        kind = s[0]
        if kind == "rect":
            d.add(Rect(s[1], h - s[2] - s[4], s[3], s[4], fillColor=HexColor(s[5]), strokeColor=None))
        elif kind == "line":
            d.add(Line(s[1], h - s[2], s[3], h - s[4], strokeColor=HexColor(s[5]), strokeWidth=s[6],
                       strokeDashArray=dashes(s[7])))
        elif kind == "poly":
            flat = [c for x, y in s[1] for c in (x, h - y)]
            d.add(PolyLine(flat, strokeColor=HexColor(s[2]), strokeWidth=s[3], strokeDashArray=dashes(s[4]),
                           strokeLineJoin=1, strokeLineCap=1))
        elif kind == "dot":
            d.add(Circle(s[1], h - s[2], s[3], fillColor=HexColor(s[4]), strokeColor=None))
        elif kind == "text":
            text = str(s[3]).replace("→", "->").replace("₺", "TL")
            d.add(String(s[1], h - s[2], text, fontName=bold if s[7] else font, fontSize=s[4], fillColor=HexColor(s[6]),
                         textAnchor=s[5]))
    return d


def pdf_block(figs: list[Figure], usable: float, font: str, bold: str):
    """Charts two to a row, as one flowable per row."""
    from reportlab.platypus import Table, TableStyle

    gap = 14
    w = (usable - gap) / 2
    rows = []
    for i in range(0, len(figs), 2):
        pair = [drawing(f, w, font, bold) for f in figs[i:i + 2]]
        t = Table([pair + [""] * (2 - len(pair))], colWidths=[w + gap / 2] * 2, hAlign="LEFT")
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 2),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
        rows.append(t)
    return rows
