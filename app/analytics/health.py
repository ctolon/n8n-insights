"""At-a-glance health: what needs attention right now, and how execution durations are distributed."""
from __future__ import annotations

from sqlalchemy import case, func, literal_column, select

from .base import Col, Ctx, Result, Unavailable, dataset, failed_c, rate
from .errors import error_groups
from .overview import live
from .reliability import anomalies
from .workflows import broken_now, regressions, silent

STUCK_MS = 3_600_000          # a "running" execution older than this is probably stuck
REGRESSION_POINTS = 5.0       # error rate up by at least this many points vs. the previous period


def _rows(fn, ctx: Ctx) -> list[dict]:
    try:
        return fn(ctx).rows
    except Unavailable:
        return []


@dataset("attention", "Needs attention")
def attention(ctx: Ctx) -> Result:
    """One row per signal, built from the detailed datasets so the numbers always agree with their tables."""
    signals = [
        ("failing", "On a failure streak", "critical", "Nothing but failures since the last success", "#failing",
         _rows(broken_now, ctx)),
        ("unusual", "Unusual today", "warning", "Volume, duration or failures far from the same weekday in earlier weeks",
         "/reliability#anomalies", _rows(anomalies, ctx)),
        ("new_errors", "New error types", "warning", "Error groups that did not occur in the previous period", "/errors",
         [r for r in _rows(error_groups, ctx) if r["state"] == "new"]),
        ("regressed", "Regressed", "warning", f"Error rate up {REGRESSION_POINTS:g}+ points vs. the previous period",
         "/insights#regressions", [r for r in _rows(regressions, ctx) if (r["error_rate_delta"] or 0) >= REGRESSION_POINTS]),
        ("silent", "Went silent", "warning", "Active, but missed their usual cadence", "/workflows",
         [r for r in _rows(silent, ctx) if r["flag"]]),
        ("stuck", "Running over 1 hour", "info", "Open executions that may be stuck", "#live",
         [r for r in _rows(live, ctx) if r["status"] == "running" and (r["age_ms"] or 0) > STUCK_MS]),
    ]
    rows = []
    for key, label, level, hint, href, found in signals:
        top = found[0] if found else {}
        rows.append({"key": key, "label": label, "value": len(found), "level": level if found else "ok", "hint": hint,
                     "href": href, "workflow": top.get("workflow"), "workflow_id": top.get("workflow_id")})
    cols = [Col("label", "Signal"), Col("value", "Count", "int"), Col("level", "Severity"), Col("hint", "Meaning"),
            Col("workflow", "Most affected", sens="wfname", link="/workflows/{workflow_id}")]
    return Result(cols, rows)


# upper bound in ms (exclusive), label
DURATION_BUCKETS = [(100, "< 100 ms"), (500, "100-500 ms"), (1_000, "0.5-1 s"), (5_000, "1-5 s"), (30_000, "5-30 s"),
                    (120_000, "30 s-2 min"), (600_000, "2-10 min"), (None, "> 10 min")]


@dataset("duration_hist", "Duration distribution")
def duration_hist(ctx: Ctx) -> Result:
    dia, ex = ctx.dia, ctx.S.ex
    d = dia.ms(ex.c.startedAt, ex.c.stoppedAt)
    last = len(DURATION_BUCKETS) - 1
    # literals, not bind parameters: the same expression must appear verbatim in SELECT and GROUP BY
    idx = case(*[(d < literal_column(str(edge)), literal_column(str(i))) for i, (edge, _) in enumerate(DURATION_BUCKETS[:-1])],
               else_=literal_column(str(last)))
    stmt = select(idx.label("i"), func.count().label("total"), func.count().filter(failed_c(ex)).label("failed")) \
        .where(*ctx.conds(), ex.c.stoppedAt.isnot(None)).group_by(idx)
    got = {int(r["i"]): r for r in ctx.conn.execute(stmt).mappings()}
    whole = sum(r["total"] for r in got.values())
    rows = []
    for i, (_, label) in enumerate(DURATION_BUCKETS):
        r = got.get(i)
        total, failed = (r["total"], r["failed"]) if r else (0, 0)
        rows.append({"bucket": label, "total": total, "ok": total - failed, "failed": failed, "share": rate(total, whole),
                     "error_rate": rate(failed, total)})
    cols = [Col("bucket", "Duration"), Col("total", "Executions", "int"), Col("ok", "Not failed", "int"),
            Col("failed", "Failed", "int"), Col("share", "Share", "pct"), Col("error_rate", "Error rate", "pct")]
    return Result(cols, rows)
