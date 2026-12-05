"""What the automation is worth, and what n8n remembers after the executions are gone.

n8n keeps its own totals for its Insights page (``insights_by_period``: per workflow and period the number of
successful and failed production executions, their runtime and the time they saved). They outlive the pruning of
executions, so they serve two purposes here: the time saved, and counts for the part of a range whose executions are
no longer stored. They know the workflow and nothing else about an execution, so they cannot be combined with a
status, trigger, duration or retry filter.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, select

from ..config import csv
from .base import Col, Ctx, Result, Unavailable, bucket_keys, bucket_of, dataset, rate
from .resources import read

# n8n's codes (insights-shared in n8n's insights module)
SAVED_MIN, RUNTIME_MS, SUCCESS, FAILURE = 0, 1, 2, 3
UNIT_SPAN = {0: timedelta(hours=1), 1: timedelta(days=1), 2: timedelta(days=7)}
DELETED = "(deleted workflow)"


def has_insights(ctx: Ctx) -> bool:
    return ctx.S.has("iperiod") and ctx.S.has("imeta")


def usable(ctx: Ctx) -> bool:
    """n8n's totals can answer this request: the tables exist and no filter asks for something they do not record."""
    f = ctx.f
    return has_insights(ctx) and not (f.statuses or f.modes or f.retry or f.min_ms is not None or f.max_ms is not None)


def scope(ctx: Ctx) -> set[str] | None:
    """The workflows the workflow-level filters leave, or None when there is no such filter."""
    ids = set(ctx.f.workflow_ids) if ctx.f.workflow_ids else None
    sub = ctx.f.workflow_subquery(ctx.S)
    if sub is not None:
        got = {str(i) for (i,) in ctx.conn.execute(sub)}
        ids = got if ids is None else ids & got
    return ids


def sums(ctx: Ctx, start: datetime, end: datetime, grain: str | None = None,
         before: datetime | None = None) -> dict[tuple[str | None, str, int], float]:
    """n8n's totals in [start, end): {(bucket, workflow id, type): value}. ``before`` keeps only the periods that end
    by that moment (a day or week row is taken only when all of it lies before it)."""
    S, dia = ctx.S, ctx.dia
    p, m = S.iperiod, S.imeta
    ids = scope(ctx)
    out: dict[tuple[str | None, str, int], float] = {}

    def collect(table, when, extra=()):
        cols = [m.c.workflowId.label("wid"), table.c.type.label("type"), func.sum(table.c.value).label("value")]
        group = [m.c.workflowId, table.c.type]
        if grain:
            b = dia.bucket(when, grain)
            cols.append(b.label("b"))
            group.append(b)
        stmt = select(*cols).select_from(table.join(m, m.c.metaId == table.c.metaId)) \
            .where(when >= dia.dt(start), when < dia.dt(end), *extra).group_by(*group)
        for r in read(ctx, stmt, "n8n insights", optional=True) or ():
            wid = str(r["wid"]) if r["wid"] is not None else ""
            if ids is not None and wid not in ids:
                continue
            key = (dia.bucket_key(r["b"], grain) if grain else None, wid, int(r["type"]))
            out[key] = out.get(key, 0.0) + float(r["value"] or 0)

    whole = ()
    if before is not None:
        whole = (or_(*[and_(p.c.periodUnit == unit, p.c.periodStart <= dia.dt(before - span))
                       for unit, span in UNIT_SPAN.items()]),)
    collect(p, p.c.periodStart, whole)
    if before is None and S.has("iraw"):  # the last hour or so, which n8n has not folded into a period yet
        collect(S.iraw, S.iraw.c.timestamp)
    return out


def history_cutoff(ctx: Ctx) -> datetime | None:
    """Start of the hour the oldest stored execution began in: before it, only n8n's totals know what ran."""
    oldest = ctx.dia.aware(ctx.state.oldest_execution(ctx.conn))
    return oldest.replace(minute=0, second=0, microsecond=0) if oldest else None


def before_history(ctx: Ctx, start: datetime, end: datetime, grain: str | None = None) -> dict[str | None, dict]:
    """Production executions n8n counted in the part of [start, end) whose executions are no longer stored:
    {bucket: {success, failed, runtime_ms}} ({None: …} without a grain). Empty when nothing has to be added."""
    if not usable(ctx):
        return {}
    cutoff = history_cutoff(ctx)
    if cutoff is None or start >= cutoff:
        return {}
    out: dict[str | None, dict] = {}
    for (bucket, _wid, kind), value in sums(ctx, start, min(end, cutoff), grain, before=cutoff).items():
        d = out.setdefault(bucket, {"success": 0, "failed": 0, "runtime_ms": 0.0})
        if kind == SUCCESS:
            d["success"] += int(value)
        elif kind == FAILURE:
            d["failed"] += int(value)
        elif kind == RUNTIME_MS:
            d["runtime_ms"] += value
    return {b: d for b, d in out.items() if d["success"] or d["failed"]}


def history_note(ctx: Ctx) -> str:
    cutoff = history_cutoff(ctx)
    return (f"Executions before {ctx.dia.local(cutoff)[:16]} are no longer stored; their counts and average duration "
            "come from n8n's insights totals, which hold production executions only. Percentiles and the other cards "
            "cover the stored executions.")


# ----------------------------------------------------------------------------- time saved
def _estimate(ctx: Ctx, start: datetime, end: datetime, grain: str | None) -> dict[tuple[str | None, str], int]:
    """Successful production executions per workflow (and bucket), counted from the executions themselves."""
    dia, ex = ctx.dia, ctx.S.ex
    cols, group = [ex.c.workflowId.label("wid"), func.count().label("n")], [ex.c.workflowId]
    if grain:
        b = dia.bucket(ex.c.startedAt, grain)
        cols.append(b.label("b"))
        group.append(b)
    conds = [*ctx.conds(start=start, end=end), ex.c.status == "success"]
    excluded = csv(ctx.settings.license_excluded_modes)
    if excluded:
        conds.append(ex.c.mode.notin_(excluded))
    return {(dia.bucket_key(r["b"], grain) if grain else None, str(r["wid"])): r["n"]
            for r in ctx.conn.execute(select(*cols).where(*conds).group_by(*group)).mappings()}


def saved(ctx: Ctx, start: datetime, end: datetime, grain: str | None = None) -> tuple[dict, str]:
    """{(bucket, workflow id): {"runs", "minutes"}} and where it comes from: n8n's own totals when they can answer,
    otherwise successful production executions × the workflow's minutes per run (fixed values only)."""
    if usable(ctx):
        got: dict[tuple[str | None, str], dict] = {}
        for (bucket, wid, kind), value in sums(ctx, start, end, grain).items():
            if kind in (SAVED_MIN, SUCCESS):
                d = got.setdefault((bucket, wid), {"runs": 0, "minutes": 0.0})
                d["runs" if kind == SUCCESS else "minutes"] += value
        if got:
            return got, "insights"
    inv = ctx.inventory()
    out = {}
    for (bucket, wid), n in _estimate(ctx, start, end, grain).items():
        w = inv.get(wid) or {}
        fixed = w.get("time_saved_mode") == "fixed"
        out[(bucket, wid)] = {"runs": n, "minutes": n * w["time_saved"] if fixed else None}
    return out, "estimate"


SOURCE_NOTE = {
    "insights": "From n8n's own insights totals: successful production executions and the time n8n recorded as saved "
                "for them.",
    "estimate": "Estimated: successful production executions in the range × the minutes saved per run set on the "
                "workflow. n8n's own totals are not used here — they are missing, or a status, trigger, duration or "
                "retry filter is set, which they cannot follow. Workflows that measure their saving per node "
                "(dynamic) need n8n's totals and show no value.",
}


def _hours(minutes) -> float | None:
    return None if minutes is None else round(minutes / 60.0, 2)


@dataset("time_saved", "Time saved by workflow")
def time_saved(ctx: Ctx) -> Result:
    got, source = saved(ctx, ctx.f.start, ctx.f.end)
    inv, ids = ctx.inventory(), scope(ctx)
    whole = sum(d["minutes"] or 0 for d in got.values())
    rows = []
    for wid, w in inv.items():
        if w["archived"] or (ids is not None and wid not in ids):
            continue
        d = got.get((None, wid))
        if d is None and not w["time_saved_mode"] and not w["active"]:
            continue  # an inactive workflow without a value and without runs says nothing here
        minutes = d["minutes"] if d else (0.0 if w["time_saved_mode"] else None)
        rows.append({"workflow_id": wid, "workflow": w["name"], "project": ctx.project_name(w), "project_id": w["project_id"],
                     "active": w["active"], "mode": w["time_saved_mode"] or "not set", "per_run_min": w["time_saved"],
                     "runs": int(d["runs"]) if d else 0, "saved_h": _hours(minutes), "share": rate(minutes or 0, whole)})
    for (_b, wid), d in got.items():  # n8n still has totals for workflows that were deleted since
        if wid not in inv and d["minutes"]:
            rows.append({"workflow_id": "", "workflow": DELETED, "project": None, "project_id": None, "active": False,
                         "mode": "deleted", "per_run_min": None, "runs": int(d["runs"]), "saved_h": _hours(d["minutes"]),
                         "share": rate(d["minutes"], whole)})
    rows.sort(key=lambda r: (-(r["saved_h"] or 0), r["mode"] == "not set", -r["runs"], r["workflow"] or ""))
    cols = [Col("workflow", "Workflow", sens="wfname", link="/workflows/{workflow_id}"),
            Col("project", "Project", link="/projects/{project_id}"), Col("active", "Active", "bool"),
            Col("mode", "Time saved is"), Col("per_run_min", "Minutes saved per run", "num"),
            Col("runs", "Production runs that count", "int"), Col("saved_h", "Time saved (hours)", "num"),
            Col("share", "Share", "pct")]
    return Result(cols, rows, {"note": SOURCE_NOTE[source], "source": source})


@dataset("time_saved_kpis", "Time saved")
def time_saved_kpis(ctx: Ctx) -> Result:
    cur, source = saved(ctx, ctx.f.start, ctx.f.end)
    prev, _ = saved(ctx, ctx.f.start - ctx.f.span, ctx.f.start)

    def total(got, field):
        return sum(d[field] or 0 for d in got.values())

    ids = scope(ctx)
    live = [w for wid, w in ctx.inventory().items() if w["active"] and not w["archived"] and (ids is None or wid in ids)]
    with_value = sum(1 for w in live if w["time_saved_mode"])
    runs, minutes = total(cur, "runs"), total(cur, "minutes")
    prev_runs, prev_minutes = total(prev, "runs"), total(prev, "minutes")
    where = "n8n's totals" if source == "insights" else "estimate"
    spec = [
        ("saved_h", "Time saved (hours)", _hours(minutes), _hours(prev_minutes), "num", "up", None),
        ("saved_days", "In working days (8 h)", round(minutes / 480.0, 1), round(prev_minutes / 480.0, 1), "num", "up", None),
        ("saved_runs", "Production runs that count", runs, prev_runs, "int", None, None),
        ("saved_per_run", "Saved per run (minutes)", round(minutes / runs, 2) if runs else None,
         round(prev_minutes / prev_runs, 2) if prev_runs else None, "num", None, None),
        ("saved_set", "Active workflows with a value", with_value, None, "int", None, f"of {len(live)} active · {where}"),
        ("saved_missing", "Active workflows without one", len(live) - with_value, None, "int", None,
         "Their runs count as no time saved"),
    ]
    rows = [{"key": k, "label": label, "value": None if v is None else float(v), "prev": None if p is None else float(p),
             "type": t, "better": better, "note": note} for k, label, v, p, t, better, note in spec]
    cols = [Col("label", "Metric"), Col("value", "Value", "num"), Col("prev", "Previous period", "num"), Col("note", "Note")]
    return Result(cols, rows, {"note": SOURCE_NOTE[source], "source": source})


@dataset("time_saved_timeline", "Time saved over time")
def time_saved_timeline(ctx: Ctx) -> Result:
    grain = ctx.f.resolved_grain()
    got, source = saved(ctx, ctx.f.start, ctx.f.end, grain)
    per: dict[str, dict] = {}
    for (bucket, _wid), d in got.items():
        row = per.setdefault(bucket, {"runs": 0, "minutes": 0.0})
        row["runs"] += d["runs"]
        row["minutes"] += d["minutes"] or 0
    rows = []
    for key in bucket_keys(ctx.f, grain, ctx.dia.tz):
        d = per.get(key)
        rows.append({"bucket": key, "saved_h": _hours(d["minutes"]) if d else 0.0, "runs": int(d["runs"]) if d else 0})
    cols = [Col("bucket", "Time"), Col("saved_h", "Time saved (hours)", "num"), Col("runs", "Production runs that count", "int")]
    return Result(cols, rows, {"grain": grain, "note": SOURCE_NOTE[source], "source": source})


# ----------------------------------------------------------------------------- what n8n remembers
@dataset("insights_history", "Long-term totals from n8n")
def insights_history(ctx: Ctx) -> Result:
    """Per bucket what n8n's insights totals hold for the range, and whether the executions are still stored."""
    if not has_insights(ctx):
        raise Unavailable("This n8n keeps no insights totals (insights_by_period); long ranges show stored executions only.")
    if not usable(ctx):
        raise Unavailable("n8n's totals record the workflow only: clear the status, trigger, duration and retry filters.")
    grain = ctx.f.resolved_grain()
    per: dict[str, dict] = {}
    for (bucket, _wid, kind), value in sums(ctx, ctx.f.start, ctx.f.end, grain).items():
        d = per.setdefault(bucket, {SAVED_MIN: 0.0, RUNTIME_MS: 0.0, SUCCESS: 0.0, FAILURE: 0.0})
        if kind in d:
            d[kind] += value
    cutoff = history_cutoff(ctx)
    edge = ctx.dia.local(cutoff)[:16] if cutoff else None
    first_stored = bucket_of(ctx.dia, cutoff, grain) if cutoff else None
    rows = []
    for key in bucket_keys(ctx.f, grain, ctx.dia.tz):
        d = per.get(key)
        ok, bad = (int(d[SUCCESS]), int(d[FAILURE])) if d else (0, 0)
        rows.append({"bucket": key, "total": ok + bad, "success": ok, "failed": bad, "error_rate": rate(bad, ok + bad),
                     "avg_ms": d[RUNTIME_MS] / (ok + bad) if d and ok + bad else None,
                     "saved_h": _hours(d[SAVED_MIN]) if d else 0.0,
                     "stored": bool(first_stored and key >= first_stored)})
    cols = [Col("bucket", "Time"), Col("total", "Production executions", "int"), Col("success", "Successful", "int"),
            Col("failed", "Failed", "int"), Col("error_rate", "Error rate", "pct"), Col("avg_ms", "Avg duration", "ms"),
            Col("saved_h", "Time saved (hours)", "num"), Col("stored", "Executions still stored", "bool")]
    note = ("n8n's own totals of production executions. They outlive execution pruning: n8n keeps them by the hour for "
            "90 days, then by the day, then by the week."
            + (f" Executions themselves are stored from {edge}." if edge else ""))
    return Result(cols, rows, {"grain": grain, "note": note})
