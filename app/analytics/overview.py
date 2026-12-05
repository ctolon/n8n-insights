from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select

from .base import Col, Ctx, Result, bucket_keys, bucket_of, dataset, failed_c, fnum, rate
from .value import before_history, history_note


def _agg(ctx: Ctx, start, end) -> dict:
    S, dia, ex = ctx.S, ctx.dia, ctx.S.ex
    d = dia.ms(ex.c.startedAt, ex.c.stoppedAt)
    bad = failed_c(ex)
    cols = [
        func.count().label("total"),
        func.count().filter(ex.c.status == "success").label("success"),
        func.count().filter(bad).label("failed"),
        func.count().filter(ex.c.status == "canceled").label("canceled"),
        func.avg(d).label("avg_ms"),
        dia.pct(d, 0.5).label("p50_ms"), dia.pct(d, 0.95).label("p95_ms"), dia.pct(d, 0.99).label("p99_ms"),
        func.count(func.distinct(ex.c.workflowId)).label("workflows"),
        func.sum(d).label("runtime_ms"),
    ]
    retries = S.features()["retries"]
    if retries:
        first = ex.c.retryOf.is_(None)
        cols += [
            func.count().filter(first).label("eff_total"),
            func.count().filter(bad & first & ex.c.retrySuccessId.is_(None)).label("eff_failed"),
            func.count().filter(bad & ex.c.retrySuccessId.isnot(None)).label("recovered"),
        ]
    row = dict(ctx.conn.execute(select(*cols).where(*ctx.conds(start=start, end=end))).mappings().one())
    if not retries:
        row.update(eff_total=row["total"], eff_failed=row["failed"], recovered=0)
    old = before_history(ctx, start, end).get(None)  # the part of the range whose executions n8n has pruned
    row["completed"] = bool(old)
    if old:
        n = old["success"] + old["failed"]
        runtime = float(row["runtime_ms"] or 0) + old["runtime_ms"]
        row.update(total=row["total"] + n, success=row["success"] + old["success"], failed=row["failed"] + old["failed"],
                   eff_total=row["eff_total"] + n, eff_failed=row["eff_failed"] + old["failed"], runtime_ms=runtime,
                   avg_ms=runtime / (row["total"] + n))
    row["error_rate"] = rate(row["failed"], row["total"])
    row["eff_error_rate"] = rate(row["eff_failed"], row["eff_total"])
    row["success_rate"] = rate(row["success"], row["total"])
    return row


@dataset("kpis", "Key metrics")
def kpis(ctx: Ctx) -> Result:
    cur = _agg(ctx, ctx.f.start, ctx.f.end)
    prev = _agg(ctx, ctx.f.start - ctx.f.span, ctx.f.start)
    spec = [
        ("total", "Executions", "int", None),
        ("success_rate", "Success rate", "pct", "up"),
        ("failed", "Failed executions", "int", "down"),
        ("error_rate", "Error rate", "pct", "down"),
        ("eff_error_rate", "Effective error rate (after retries)", "pct", "down"),
        ("recovered", "Recovered by retry", "int", None),
        ("avg_ms", "Average duration", "ms", "down"),
        ("p50_ms", "Median duration (p50)", "ms", "down"),
        ("p95_ms", "p95 duration", "ms", "down"),
        ("p99_ms", "p99 duration", "ms", "down"),
        ("workflows", "Workflows that ran", "int", None),
        ("runtime_ms", "Total runtime", "ms", None),
    ]
    rows = [{"key": k, "label": label, "value": fnum(cur[k]), "prev": fnum(prev[k]), "type": t, "better": better}
            for k, label, t, better in spec]
    cols = [Col("label", "Metric"), Col("value", "Value", "num"), Col("prev", "Previous period", "num"),
            Col("type", "Unit")]
    return Result(cols, rows, {"note": history_note(ctx)} if cur["completed"] or prev["completed"] else {})


def _buckets(ctx: Ctx, grain: str, start=None, end=None) -> dict[str, dict]:
    dia, ex = ctx.dia, ctx.S.ex
    d = dia.ms(ex.c.startedAt, ex.c.stoppedAt)
    b = dia.bucket(ex.c.startedAt, grain).label("b")
    stmt = select(
        b, func.count().label("total"),
        func.count().filter(ex.c.status == "success").label("success"),
        func.count().filter(failed_c(ex)).label("failed"),
        func.avg(d).label("avg_ms"), dia.pct(d, 0.5).label("p50_ms"), dia.pct(d, 0.95).label("p95_ms"),
    ).where(*ctx.conds(start=start, end=end)).group_by(b).order_by(b)
    return {dia.bucket_key(r["b"], grain): r for r in ctx.conn.execute(stmt).mappings()}


def version_markers(ctx: Ctx, grain: str) -> list[dict]:
    """Workflow versions saved inside the range, per bucket — drawn on charts so a change can be tied to a deploy."""
    S, dia = ctx.S, ctx.dia
    if not S.has("hist"):
        return []
    h = S.hist
    conds = [h.c.createdAt >= dia.dt(ctx.f.start), h.c.createdAt < dia.dt(ctx.f.end)]
    if "autosaved" in h.c:
        conds.append(h.c.autosaved.isnot(True))
    if ctx.f.workflow_ids:
        conds.append(h.c.workflowId.in_(ctx.f.workflow_ids))
    sub = ctx.f.workflow_subquery(S)
    if sub is not None:
        conds.append(h.c.workflowId.in_(sub))
    red = ctx.state.redactor
    per: dict[str, list[str]] = {}
    for wid, at in ctx.conn.execute(select(h.c.workflowId, h.c.createdAt).where(*conds).order_by(h.c.createdAt).limit(2000)):
        w = ctx.inventory().get(str(wid))
        if w is None:
            continue  # the version history outlives a deleted workflow
        name = red.wfname(w["name"])
        names = per.setdefault(bucket_of(dia, at, grain), [])
        if name not in names:
            names.append(name)
    return [{"bucket": k, "count": len(v), "workflows": v[:4]} for k, v in sorted(per.items())]


@dataset("timeline", "Timeline")
def timeline(ctx: Ctx) -> Result:
    grain = ctx.f.resolved_grain()
    got = _buckets(ctx, grain)
    # the previous period of equal length, laid over the current one bucket by bucket
    before = type(ctx.f)(start=ctx.f.start - ctx.f.span, end=ctx.f.start)
    old = _buckets(ctx, grain, before.start, before.end)
    old_keys = bucket_keys(before, grain, ctx.dia.tz)
    pruned = before_history(ctx, ctx.f.start, ctx.f.end, grain)  # buckets whose executions are no longer stored
    rows = []
    for i, key in enumerate(bucket_keys(ctx.f, grain, ctx.dia.tz)):
        r = got.get(key)
        p = old.get(old_keys[i]) if i < len(old_keys) else None
        total = r["total"] if r else 0
        success = r["success"] if r else 0
        failed = r["failed"] if r else 0
        avg = fnum(r["avg_ms"]) if r else None
        h = pruned.get(key)
        if h:
            n = h["success"] + h["failed"]
            avg = ((avg or 0) * total + h["runtime_ms"]) / (total + n)
            total, success, failed = total + n, success + h["success"], failed + h["failed"]
        rows.append({"bucket": key, "total": total, "success": success, "failed": failed,
                     "other": total - success - failed, "error_rate": rate(failed, total),
                     "avg_ms": avg, "p50_ms": fnum(r["p50_ms"]) if r else None,
                     "p95_ms": fnum(r["p95_ms"]) if r else None,
                     "prev_total": p["total"] if p else 0, "prev_error_rate": rate(p["failed"], p["total"]) if p else None,
                     "prev_p95_ms": fnum(p["p95_ms"]) if p else None})
    cols = [Col("bucket", "Time"), Col("total", "Total", "int"), Col("success", "Successful", "int"),
            Col("failed", "Failed", "int"), Col("other", "Other", "int"), Col("error_rate", "Error rate", "pct"),
            Col("avg_ms", "Avg duration", "ms"), Col("p50_ms", "p50 duration", "ms"), Col("p95_ms", "p95 duration", "ms"),
            Col("prev_total", "Total (previous period)", "int"), Col("prev_error_rate", "Error rate (previous period)", "pct"),
            Col("prev_p95_ms", "p95 (previous period)", "ms")]
    meta = {"grain": grain, "markers": version_markers(ctx, grain)}
    if pruned:
        meta["note"] = history_note(ctx)
    return Result(cols, rows, meta)


@dataset("by_mode", "By trigger type")
def by_mode(ctx: Ctx) -> Result:
    dia, ex = ctx.dia, ctx.S.ex
    d = dia.ms(ex.c.startedAt, ex.c.stoppedAt)
    stmt = select(
        ex.c.mode, func.count().label("total"), func.count().filter(failed_c(ex)).label("failed"),
        func.avg(d).label("avg_ms"), dia.pct(d, 0.95).label("p95_ms"),
    ).where(*ctx.conds()).group_by(ex.c.mode).order_by(func.count().desc())
    rows = [{"mode": r["mode"] or "(none)", "total": r["total"], "failed": r["failed"],
             "error_rate": rate(r["failed"], r["total"]), "avg_ms": fnum(r["avg_ms"]), "p95_ms": fnum(r["p95_ms"])}
            for r in ctx.conn.execute(stmt).mappings()]
    cols = [Col("mode", "Trigger"), Col("total", "Executions", "int"), Col("failed", "Failed", "int"),
            Col("error_rate", "Error rate", "pct"), Col("avg_ms", "Avg duration", "ms"), Col("p95_ms", "p95 duration", "ms")]
    return Result(cols, rows)


@dataset("by_status", "By status")
def by_status(ctx: Ctx) -> Result:
    ex = ctx.S.ex
    stmt = select(ex.c.status, func.count().label("total")).where(*ctx.conds()).group_by(ex.c.status) \
        .order_by(func.count().desc())
    got = [(r[0] or "(none)", r[1]) for r in ctx.conn.execute(stmt)]
    whole = sum(n for _, n in got)
    rows = [{"status": s, "total": n, "share": rate(n, whole)} for s, n in got]
    return Result([Col("status", "Status"), Col("total", "Executions", "int"), Col("share", "Share", "pct")], rows)


DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


@dataset("heatmap", "Activity by weekday and hour")
def heatmap(ctx: Ctx) -> Result:
    dia, ex = ctx.dia, ctx.S.ex
    dow, hour = dia.dow(ex.c.startedAt).label("dow"), dia.hour(ex.c.startedAt).label("hour")
    stmt = select(dow, hour, func.count().label("total"), func.count().filter(failed_c(ex)).label("failed")) \
        .where(*ctx.conds()).group_by(dow, hour)
    got = {(int(r["dow"]), int(r["hour"])): r for r in ctx.conn.execute(stmt).mappings()}
    rows = []
    for d in range(1, 8):
        for h in range(24):
            r = got.get((d, h))
            total, failed = (r["total"], r["failed"]) if r else (0, 0)
            rows.append({"dow": d, "day": DAYS[d - 1], "hour": h, "total": total, "failed": failed,
                         "error_rate": rate(failed, total)})
    cols = [Col("day", "Day"), Col("hour", "Hour", "int"), Col("total", "Executions", "int"),
            Col("failed", "Failed", "int"), Col("error_rate", "Error rate", "pct")]
    return Result(cols, rows)


@dataset("live", "Open executions right now")
def live(ctx: Ctx) -> Result:
    """Running / queued / waiting right now — ignores the date range, honours the other filters."""
    dia, ex = ctx.dia, ctx.S.ex
    cols = [ex.c.id, ex.c.workflowId, ex.c.status, ex.c.mode, ex.c.startedAt]
    for opt in ("createdAt", "waitTill"):
        if opt in ex.c:
            cols.append(ex.c[opt])
    stmt = select(*cols).where(ex.c.status.in_(("running", "new", "waiting")), ex.c.stoppedAt.is_(None),
                               *ctx.conds(time=False, status=False)).order_by(ex.c.id).limit(200)
    now = datetime.now(UTC)
    rows = []
    for r in ctx.conn.execute(stmt).mappings():
        since = dia.aware(r["startedAt"] or r.get("createdAt"))
        rows.append({"id": str(r["id"]), "workflow_id": str(r["workflowId"]), "workflow": ctx.wf_name(r["workflowId"]),
                     "status": r["status"], "mode": r["mode"], "started_at": r["startedAt"] or r.get("createdAt"),
                     "age_ms": (now - since).total_seconds() * 1000 if since else None,
                     "wait_till": r.get("waitTill")})
    out = [Col("id", "Execution", link="/executions/{id}"),
           Col("workflow", "Workflow", sens="wfname", link="/workflows/{workflow_id}"),
           Col("status", "Status"), Col("mode", "Trigger"), Col("started_at", "Started", "datetime"),
           Col("age_ms", "Open for", "ms"), Col("wait_till", "Waiting until", "datetime")]
    rows.sort(key=lambda r: -(r["age_ms"] or 0))
    return Result(out, rows)
