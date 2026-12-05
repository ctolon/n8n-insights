"""The combined report: many datasets in one Excel workbook, PDF, HTML page or archive of CSV files.

Input is a list of already-redacted Results, so a report shows exactly what the pages and single exports show.
"""
from __future__ import annotations

import html
import io
import logging
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime

from . import charts, exports
from .analytics.base import DATASETS, Result, Unavailable
from .analytics.info import about

log = logging.getLogger("ni")

# What a report can hold. Datasets that need an id (one workflow, one execution) or describe "right now" are left out.
SECTIONS: list[tuple[str, str, list[str]]] = [
    ("overview", "Overview", ["kpis", "attention", "by_status", "by_mode", "timeline", "duration_hist"]),
    ("workflows", "Workflows", ["workflow_stats", "inventory", "regressions", "silent", "broken_now", "cleanup"]),
    ("errors", "Errors", ["error_groups", "error_categories", "error_nodes", "error_node_types", "error_workflows",
                          "error_trend", "error_list"]),
    ("reliability", "Reliability", ["reliability_kpis", "slo", "incidents", "recovery", "anomalies", "reliability"]),
    ("performance", "Performance", ["node_perf", "ai_usage", "queue_lag", "queue_lag_by_mode", "concurrency", "deploys"]),
    ("value", "Time saved and long-term totals", ["time_saved_kpis", "time_saved", "time_saved_timeline",
                                                  "insights_history"]),
    ("dependencies", "Dependencies", ["credential_usage", "node_usage"]),
    ("agents", "AI agents", ["agent_kpis", "agents", "agent_models", "agent_status", "agent_timeline"]),
    ("organization", "Projects and users", ["project_stats", "project_timeline", "owner_stats", "editors", "users",
                                             "project_members"]),
    ("access", "Roles and access", ["instance_roles", "roles", "user_access", "account_findings", "project_access",
                                    "api_keys", "role_scopes"]),
    ("resources", "Resources", ["resource_kpis", "resource_projects", "credentials", "credential_types", "data_tables",
                                "variables", "community_packages"]),
    ("license", "License usage", ["license_kpis", "license_limits", "license_periods", "license_projects",
                                  "license_workflows", "license_modes", "license_daily", "license_limit_changes"]),
    ("storage", "Storage", ["storage_tables", "storage_workflows", "storage_growth"]),
    ("executions", "Executions", ["executions"]),
]
DEFAULT_SECTIONS = [key for key, _title, _names in SECTIONS if key != "executions"]  # the raw list is large: opt-in
FORMATS = {
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
    "pdf": ("application/pdf", "pdf"),
    "html": ("text/html; charset=utf-8", "html"),
    "csv": ("application/zip", "zip"),  # one CSV file per table
}


@dataclass
class Table:
    name: str
    title: str
    result: Result | None = None
    problem: str = ""  # why there is no result (unavailable on this n8n, query failed)
    total: int = 0  # rows before the report's row limit
    figures: list = field(default_factory=list)  # charts of this dataset, drawn in PDF and HTML


@dataclass
class Section:
    key: str
    title: str
    tables: list[Table] = field(default_factory=list)


def pick(keys: list[str]) -> list[tuple[str, str, list[str]]]:
    """The sections asked for, in report order; nothing asked for means the default set."""
    wanted = set(keys) or set(DEFAULT_SECTIONS)
    return [s for s in SECTIONS if s[0] in wanted]


def collect(keys: list[str], run, max_rows: int) -> list[Section]:
    """Run every dataset of the chosen sections. ``run(name)`` returns a Result or raises; a table that cannot be
    produced is kept with the reason, so one failing query never costs the whole report."""
    out = []
    for key, title, names in pick(keys):
        section = Section(key, title)
        for name in names:
            table = Table(name, DATASETS[name].title)
            try:
                result = run(name)
                table.total = len(result.rows)
                table.figures = charts.figures(name, result)  # from every row, before the report's row limit
                result.rows = result.rows[:max_rows]
                table.result = result
            except Unavailable as exc:
                table.problem = str(exc)
            except Exception:  # reported in the table's place: one failing query never costs the whole report
                log.exception("report: dataset %s failed", name)
                table.problem = "This table could not be produced."
            section.tables.append(table)
        out.append(section)
    return out


def _about(t: Table) -> str:
    got = about(t.name)
    return f"{got['what']} {got['why']}" if got else ""


def _note(t: Table) -> str:
    parts = []
    if t.result is not None and t.total > len(t.result.rows):
        parts.append(f"First {len(t.result.rows):,} of {t.total:,} rows.")
    if t.result is not None and t.result.meta.get("note"):
        parts.append(str(t.result.meta["note"]))
    return " ".join(parts)


# ----------------------------------------------------------------------------- XLSX
def _sheet_name(title: str, used: set[str]) -> str:
    base = re.sub(r"[\[\]:*?/\\']", " ", title).strip()[:31] or "Sheet"
    name, n = base, 1
    while name.lower() in used:
        n += 1
        name = f"{base[:31 - len(str(n)) - 1]} {n}"
    used.add(name.lower())
    return name


def to_xlsx(sections: list[Section], title: str, info: list[tuple[str, str]]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    summary.append(["Report", title])
    for k, v in info:
        summary.append([k, exports._safe_text(str(v))])
    summary.append([])
    summary.append(["Section", "Table", "Rows", "Sheet", "Note"])
    head = summary.max_row
    used = {"summary"}
    for section in sections:
        for t in section.tables:
            if t.result is None:
                summary.append([section.title, t.title, None, "", t.problem])
                continue
            sheet = _sheet_name(t.title, used)
            exports.fill_sheet(wb.create_sheet(sheet), t.result)
            summary.append([section.title, t.title, len(t.result.rows), sheet, _note(t)])
            summary.cell(row=summary.max_row, column=4).hyperlink = f"#'{sheet}'!A1"
            summary.cell(row=summary.max_row, column=4).font = Font(color="1D4ED8", underline="single")
    for row in list(range(1, head - 1)) + [head]:
        summary.cell(row=row, column=1).font = Font(bold=True)
    for cell in summary[head]:
        cell.font = Font(bold=True)
    for letter, width in (("A", 24), ("B", 46), ("C", 10), ("D", 34), ("E", 90)):
        summary.column_dimensions[letter].width = width
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# ----------------------------------------------------------------------------- CSV (zip)
def to_csv_zip(sections: list[Section], title: str, info: list[tuple[str, str]]) -> bytes:
    out = io.BytesIO()
    lines = [title, ""] + [f"{k}: {v}" for k, v in info] + ["", "Files:"]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        order = {key: i for i, (key, _title, _names) in enumerate(SECTIONS, 1)}  # a section keeps its number in every report
        for section in sections:
            for t in section.tables:
                path = f"{order[section.key]:02d}_{section.key}/{t.name}.csv"
                if t.result is None:
                    lines.append(f"  {path} — not included: {t.problem}")
                    continue
                z.writestr(path, exports.to_csv(t.result))
                lines.append(f"  {path} — {t.title} ({len(t.result.rows)} rows) {_note(t)}".rstrip())
        z.writestr("README.txt", "\r\n".join(lines) + "\r\n")
    return out.getvalue()


# ----------------------------------------------------------------------------- HTML
_CSS = """
:root{color-scheme:light}*{box-sizing:border-box}
body{margin:0;padding:32px 40px;font:13px/1.5 -apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
color:#161a21;background:#fff}
h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:36px 0 4px;padding-top:14px;border-top:2px solid #161a21}
h3{font-size:13.5px;margin:22px 0 6px}a{color:#1d4ed8;text-decoration:none}a:hover{text-decoration:underline}
dl{display:grid;grid-template-columns:max-content 1fr;gap:2px 16px;margin:12px 0 0;color:#566070}dt{font-weight:600}dd{margin:0}
nav{margin:20px 0 0;padding:12px 16px;background:#f5f6f8;border-radius:6px;columns:3 220px}
nav b{display:block;margin-top:6px;break-after:avoid}nav b:first-child{margin-top:0}nav a{display:block;padding-left:10px}
.wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:12px}
th{background:#1f2937;color:#fff;text-align:left;font-weight:600;padding:5px 8px;white-space:nowrap}
td{padding:4px 8px;border-bottom:1px solid #e5e7eb;vertical-align:top;max-width:420px;overflow-wrap:anywhere}
tr:nth-child(even) td{background:#f9fafb}td.n,th.n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
.note{color:#566070;font-size:12px;margin:4px 0 0}
.about{color:#566070;margin:0 0 8px;max-width:110ch}.none{color:#838d9b;font-style:italic;margin:4px 0 0}
.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:14px 28px;margin:8px 0 14px}
.charts svg{display:block;max-width:100%;height:auto}
footer{margin-top:40px;color:#838d9b;font-size:11.5px}
@media print{body{padding:0}nav{display:none}h2{break-before:page}h2:first-of-type{break-before:auto}
thead{display:table-header-group}tr,.charts svg{break-inside:avoid}}
"""
_NUMERIC = {"int", "num", "ms", "pct", "bytes"}


def to_html(sections: list[Section], title: str, info: list[tuple[str, str]]) -> bytes:
    """One self-contained file: no scripts, no external requests. Every value is escaped; charts are inline SVG."""
    e = html.escape
    p = [f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{e(title)}</title>'
         f'<meta name="viewport" content="width=device-width, initial-scale=1"><style>{_CSS}</style></head><body>',
         f"<h1>{e(title)}</h1><dl>"]
    p += [f"<dt>{e(str(k))}</dt><dd>{e(str(v))}</dd>" for k, v in info]
    p.append("</dl><nav>")
    for section in sections:
        p.append(f"<b>{e(section.title)}</b>")
        p += [f'<a href="#{e(t.name)}">{e(t.title)}</a>' for t in section.tables]
    p.append("</nav>")
    for section in sections:
        p.append(f'<h2 id="s-{e(section.key)}">{e(section.title)}</h2>')
        for t in section.tables:
            p.append(f'<h3 id="{e(t.name)}">{e(t.title)}</h3>')
            if _about(t):
                p.append(f'<p class="about">{e(_about(t))}</p>')
            if t.result is None:
                p.append(f'<p class="none">Not included: {e(t.problem)}</p>')
                continue
            cols = t.result.columns
            if not t.result.rows or not cols:
                p.append('<p class="none">No records match these filters.</p>')
                continue
            if t.figures:
                p.append('<div class="charts">' + "".join(charts.svg(f) for f in t.figures) + "</div>")
            p.append('<div class="wrap"><table><thead><tr>')
            p += [f'<th{" class=n" if c.type in _NUMERIC else ""}>{e(c.label)}</th>' for c in cols]
            p.append("</tr></thead><tbody>")
            for row in t.result.rows:
                p.append("<tr>")
                for c in cols:
                    p.append(f'<td{" class=n" if c.type in _NUMERIC else ""}>{e(exports._human(c, row.get(c.key)))}</td>')
                p.append("</tr>")
            p.append("</tbody></table></div>")
            if _note(t):
                p.append(f'<p class="note">{e(_note(t))}</p>')
    p.append(f"<footer>n8n Insights · {e(datetime.now().strftime('%Y-%m-%d %H:%M'))}</footer></body></html>")
    return "".join(p).encode("utf-8")


# ----------------------------------------------------------------------------- PDF
def to_pdf(sections: list[Section], title: str, info: list[tuple[str, str]], font_path: str = "") -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

    font, bold = exports._fonts(font_path)
    page = landscape(A4)
    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=page, leftMargin=10 * mm, rightMargin=10 * mm, topMargin=12 * mm,
                            bottomMargin=14 * mm, title=title, author="n8n-insights")
    text = exports._pdf_text
    h1 = ParagraphStyle("h1", fontName=bold, fontSize=18, leading=22, spaceAfter=6)
    h2 = ParagraphStyle("h2", fontName=bold, fontSize=14, leading=18, spaceAfter=2)
    h3 = ParagraphStyle("h3", fontName=bold, fontSize=10, leading=13, spaceBefore=10, spaceAfter=4)
    small = ParagraphStyle("small", fontName=font, fontSize=8, leading=11, textColor=colors.HexColor("#4B5563"))
    about_style = ParagraphStyle("about", parent=small, spaceAfter=5)

    story = [Paragraph(text(title), h1)]
    story += [Paragraph(f"<b>{text(str(k))}:</b> {text(str(v))}", small) for k, v in info]
    story.append(Spacer(1, 6 * mm))
    for section in sections:
        names = ", ".join(t.title for t in section.tables)
        story.append(Paragraph(f"<b>{text(section.title)}</b> — {text(names)}", small))
    for section in sections:
        story += [PageBreak(), Paragraph(text(section.title), h2)]
        for t in section.tables:
            story.append(Paragraph(text(t.title), h3))
            if _about(t):
                story.append(Paragraph(text(_about(t)), about_style))
            if t.result is None:
                story.append(Paragraph(text(f"Not included: {t.problem}"), small))
            elif not t.result.rows or not t.result.columns:
                story.append(Paragraph("No records match these filters.", small))
            else:
                story += charts.pdf_block(t.figures, page[0] - 20 * mm, font, bold)
                story.append(exports.pdf_table(t.result.columns, t.result.rows, page[0] - 20 * mm, font, bold))
                if _note(t):
                    story.append(Paragraph(text(_note(t)), small))
    footer = exports.pdf_footer(font, page)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return out.getvalue()


def render(fmt: str, sections: list[Section], title: str, info: list[tuple[str, str]], settings) -> bytes:
    if fmt == "xlsx":
        return to_xlsx(sections, title, info)
    if fmt == "csv":
        return to_csv_zip(sections, title, info)
    if fmt == "html":
        return to_html(sections, title, info)
    if fmt == "pdf":
        return to_pdf(sections, title, info, settings.pdf_font_path)
    raise ValueError(fmt)
