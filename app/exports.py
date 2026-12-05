"""CSV / Excel / PDF export of any dataset. Input is an already-redacted Result."""
from __future__ import annotations

import csv
import io
import json
import os
from datetime import datetime
from xml.sax.saxutils import escape

from .analytics.base import Col, Result

FORMATS = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}
_FORMULA_PREFIX = ("=", "+", "-", "@", "\t", "\r")


def human_ms(ms) -> str:
    if ms is None:
        return ""
    ms = float(ms)
    if ms < 1000:
        return f"{ms:.0f} ms"
    s = ms / 1000
    if s < 60:
        return f"{s:.1f} s"
    m = s / 60
    if m < 60:
        return f"{m:.1f} min"
    h = m / 60
    if h < 48:
        return f"{h:.1f} h"
    return f"{h / 24:.1f} d"


def human_bytes(b) -> str:
    if b is None:
        return ""
    b = float(b)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(b) < 1024 or unit == "TB":
            return f"{b:.0f} {unit}" if unit == "B" else f"{b:.1f} {unit}"
        b /= 1024
    return ""


def _flat(value) -> str:
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return "" if value is None else str(value)


def _safe_text(value: str) -> str:
    """Neutralise spreadsheet formula injection: untrusted text must never start a formula."""
    return "'" + value if value.startswith(_FORMULA_PREFIX) else value


def _machine(col: Col, value):
    """Value for CSV/XLSX: numbers stay numbers so they can be summed and sorted."""
    if value is None:
        return None
    if col.type in ("int",):
        try:
            return int(value)
        except (TypeError, ValueError):
            return _safe_text(_flat(value))
    if col.type in ("num", "ms", "pct", "bytes"):
        try:
            return round(float(value), 3)
        except (TypeError, ValueError):
            return _safe_text(_flat(value))
    if col.type == "bool":
        return "Yes" if value else "No"
    return _safe_text(_flat(value))


def _human(col: Col, value) -> str:
    if value is None:
        return ""
    if col.type == "ms":
        return human_ms(value)
    if col.type == "bytes":
        return human_bytes(value)
    if col.type == "pct":
        return f"{float(value):.1f}%"
    if col.type == "num":
        return f"{float(value):.2f}"
    if col.type == "bool":
        return "Yes" if value else "No"
    return _flat(value)


def _label(col: Col) -> str:
    return col.label + {"ms": " (ms)", "pct": " (%)", "bytes": " (bytes)"}.get(col.type, "")


# ----------------------------------------------------------------------------- CSV
def to_csv(result: Result) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=",", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    w.writerow([_label(c) for c in result.columns])
    for row in result.rows:
        out = []
        for c in result.columns:
            v = _machine(c, row.get(c.key))
            if isinstance(v, float):
                v = f"{v:.3f}".rstrip("0").rstrip(".")
            out.append("" if v is None else v)
        w.writerow(out)
    return ("﻿" + buf.getvalue()).encode("utf-8")  # BOM: Excel opens it as UTF-8


# ----------------------------------------------------------------------------- XLSX
def fill_sheet(ws, result: Result) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    ws.append([_label(c) for c in result.columns])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F2937")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    widths = [len(_label(c)) for c in result.columns]
    for row in result.rows:
        values = [_machine(c, row.get(c.key)) for c in result.columns]
        ws.append(values)
        for i, v in enumerate(values):
            widths[i] = max(widths[i], min(len(str(v)) if v is not None else 0, 60))
    for i, c in enumerate(result.columns, 1):
        letter = get_column_letter(i)
        ws.column_dimensions[letter].width = max(8, widths[i - 1] + 2)
        fmt = {"int": "#,##0", "ms": "#,##0", "bytes": "#,##0", "pct": "0.00", "num": "0.00"}.get(c.type)
        if fmt:
            for cell in ws[letter][1:]:
                cell.number_format = fmt
    ws.freeze_panes = "A2"
    if result.columns:
        ws.auto_filter.ref = ws.dimensions


def to_xlsx(result: Result, title: str, info: list[tuple[str, str]]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    wb.active.title = "Data"
    fill_sheet(wb.active, result)
    meta = wb.create_sheet("Info")
    meta.append(["Report", title])
    for k, v in info:
        meta.append([k, _safe_text(str(v))])
    for cell in meta["A"]:
        cell.font = Font(bold=True)
    meta.column_dimensions["A"].width = 26
    meta.column_dimensions["B"].width = 90
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# ----------------------------------------------------------------------------- PDF
_FONT_CANDIDATES = [
    os.path.join(os.path.dirname(__file__), "static", "fonts", "DejaVuSans.ttf"),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
]
_font_cache: dict[str, tuple[str, str]] = {}


def _pdf_text(value: str) -> str:
    """XML-escape, and swap the few symbols the fallback font has no glyph for."""
    return escape(str(value).replace("→", "->").replace("₺", "TL"))


def _fonts(custom: str) -> tuple[str, str]:
    """A Unicode font (Turkish glyphs) for the PDF: configured path, a system DejaVu, or ReportLab's Vera."""
    if custom in _font_cache:
        return _font_cache[custom]
    import reportlab
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    regular = next((p for p in ([custom] if custom else []) + _FONT_CANDIDATES if p and os.path.isfile(p)), None)
    names = ("Helvetica", "Helvetica-Bold")
    try:
        if regular:
            pdfmetrics.registerFont(TTFont("NI", regular))
            bold = regular.replace(".ttf", "-Bold.ttf")
            pdfmetrics.registerFont(TTFont("NI-Bold", bold if os.path.isfile(bold) else regular))
        else:
            base = os.path.join(os.path.dirname(reportlab.__file__), "fonts")
            pdfmetrics.registerFont(TTFont("NI", os.path.join(base, "Vera.ttf")))
            pdfmetrics.registerFont(TTFont("NI-Bold", os.path.join(base, "VeraBd.ttf")))
        names = ("NI", "NI-Bold")
    except Exception:  # noqa: BLE001 — a missing font must not break the export
        pass
    _font_cache[custom] = names
    return names


def pdf_table(cols: list[Col], rows: list[dict], usable: float, font: str, bold: str):
    """One dataset as a table that repeats its header on every page; column widths follow the content."""
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import LongTable, Paragraph, TableStyle

    size = 6.5 if len(cols) > 9 else 7.5
    cell = ParagraphStyle("cell", fontName=font, fontSize=size, leading=size + 2, wordWrap="CJK")
    head = ParagraphStyle("head", fontName=bold, fontSize=size, leading=size + 2, textColor=colors.white)

    def clip(text: str) -> str:
        return text if len(text) <= 400 else text[:400] + "…"

    data = [[Paragraph(_pdf_text(c.label), head) for c in cols]]
    weights = [max(len(c.label), 6) for c in cols]
    for row in rows:
        line = []
        for i, c in enumerate(cols):
            text = clip(_human(c, row.get(c.key)))
            weights[i] = max(weights[i], min(len(text), 48))
            line.append(Paragraph(_pdf_text(text), cell))
        data.append(line)
    total = float(sum(weights))
    table = LongTable(data, colWidths=[usable * w / total for w in weights], repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F2937")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F4F6")]),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D1D5DB")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    return table


def pdf_footer(font: str, page):
    from reportlab.lib import colors
    from reportlab.lib.units import mm

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")

    def footer(canvas, _doc):
        canvas.saveState()
        canvas.setFont(font, 7)
        canvas.setFillColor(colors.HexColor("#6B7280"))
        canvas.drawString(10 * mm, 7 * mm, f"n8n-insights · {stamp}")
        canvas.drawRightString(page[0] - 10 * mm, 7 * mm, f"Page {canvas.getPageNumber()}")
        canvas.restoreState()
    return footer


def to_pdf(result: Result, title: str, info: list[tuple[str, str]], font_path: str = "", max_rows: int = 2000,
           name: str = "") -> bytes:
    """One dataset as a PDF. ``name`` is the dataset: when charts are declared for it, they come before the table."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A3, A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    from . import charts

    font, bold = _fonts(font_path)
    cols = result.columns
    page = landscape(A3 if len(cols) > 11 else A4)
    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=page, leftMargin=10 * mm, rightMargin=10 * mm, topMargin=12 * mm,
                            bottomMargin=14 * mm, title=title, author="n8n-insights")
    h1 = ParagraphStyle("h1", fontName=bold, fontSize=14, leading=18, spaceAfter=4)
    small = ParagraphStyle("small", fontName=font, fontSize=8, leading=11, textColor=colors.HexColor("#4B5563"))

    story = [Paragraph(_pdf_text(title), h1)]
    for k, v in info:
        story.append(Paragraph(f"<b>{_pdf_text(str(k))}:</b> {_pdf_text(str(v))}", small))
    rows = result.rows[:max_rows]
    if len(result.rows) > max_rows:
        story.append(Paragraph(f"The PDF is limited to the first {max_rows} rows (of {len(result.rows)}). "
                               "Use CSV / Excel for the full set.", small))
    story.append(Spacer(1, 4 * mm))
    story += charts.pdf_block(charts.figures(name, result), page[0] - 20 * mm, font, bold)

    if cols:
        story.append(pdf_table(cols, rows, page[0] - 20 * mm, font, bold))
    if not rows:
        story.append(Paragraph("No records match these filters.", small))
    footer = pdf_footer(font, page)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return out.getvalue()


def render(fmt: str, result: Result, title: str, info: list[tuple[str, str]], settings, name: str = "") -> bytes:
    if fmt == "csv":
        return to_csv(result)
    if fmt == "xlsx":
        return to_xlsx(result, title, info)
    if fmt == "pdf":
        return to_pdf(result, title, info, settings.pdf_font_path, settings.pdf_max_rows, name)
    raise ValueError(fmt)
