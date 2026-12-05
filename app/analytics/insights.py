from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from sqlalchemy import func, literal, or_, select, text, union_all

from ..n8ndata import is_core_node, short_type
from .base import Col, Ctx, Result, Unavailable, bucket_keys, dataset, failed_c, fnum, rate


@dataset("queue_lag", "Queue lag (created → started)")
def queue_lag(ctx: Ctx) -> Result:
    S, dia, ex = ctx.S, ctx.dia, ctx.S.ex
    if not S.has("ex.createdAt"):
        raise Unavailable("This n8n version has no execution_entity.createdAt; queue lag cannot be measured.")
    grain = ctx.f.resolved_grain()
    lag = dia.ms(ex.c.createdAt, ex.c.startedAt)
    b = dia.bucket(ex.c.startedAt, grain).label("b")
    stmt = select(b, func.count().label("total"), dia.pct(lag, 0.5).label("p50"), dia.pct(lag, 0.95).label("p95"),
                  dia.pct(lag, 0.99).label("p99"), func.max(lag).label("max")) \
        .where(*ctx.conds(), ex.c.createdAt.isnot(None), ex.c.createdAt <= ex.c.startedAt).group_by(b).order_by(b)
    got = {dia.bucket_key(r["b"], grain): r for r in ctx.conn.execute(stmt).mappings()}
    rows = []
    for key in bucket_keys(ctx.f, grain, dia.tz):
        r = got.get(key)
        rows.append({"bucket": key, "total": r["total"] if r else 0,
                     "p50_ms": fnum(r["p50"]) if r else None, "p95_ms": fnum(r["p95"]) if r else None,
                     "p99_ms": fnum(r["p99"]) if r else None, "max_ms": fnum(r["max"]) if r else None})
    cols = [Col("bucket", "Time"), Col("total", "Executions", "int"), Col("p50_ms", "p50", "ms"),
            Col("p95_ms", "p95", "ms"), Col("p99_ms", "p99", "ms"), Col("max_ms", "Max", "ms")]
    return Result(cols, rows, {"grain": grain})


@dataset("queue_lag_by_mode", "Queue lag by trigger")
def queue_lag_by_mode(ctx: Ctx) -> Result:
    S, dia, ex = ctx.S, ctx.dia, ctx.S.ex
    if not S.has("ex.createdAt"):
        raise Unavailable("execution_entity.createdAt is missing.")
    lag = dia.ms(ex.c.createdAt, ex.c.startedAt)
    stmt = select(ex.c.mode, func.count().label("total"), func.avg(lag).label("avg"), dia.pct(lag, 0.5).label("p50"),
                  dia.pct(lag, 0.95).label("p95"), dia.pct(lag, 0.99).label("p99"), func.max(lag).label("max")) \
        .where(*ctx.conds(), ex.c.createdAt.isnot(None), ex.c.createdAt <= ex.c.startedAt) \
        .group_by(ex.c.mode).order_by(func.count().desc())
    rows = [{"mode": r["mode"], "total": r["total"], "avg_ms": fnum(r["avg"]), "p50_ms": fnum(r["p50"]),
             "p95_ms": fnum(r["p95"]), "p99_ms": fnum(r["p99"]), "max_ms": fnum(r["max"])}
            for r in ctx.conn.execute(stmt).mappings()]
    cols = [Col("mode", "Trigger"), Col("total", "Executions", "int"), Col("avg_ms", "Average", "ms"),
            Col("p50_ms", "p50", "ms"), Col("p95_ms", "p95", "ms"), Col("p99_ms", "p99", "ms"), Col("max_ms", "Max", "ms")]
    return Result(cols, rows)


@dataset("concurrency", "Concurrent executions (peak)")
def concurrency(ctx: Ctx) -> Result:
    """True peak concurrency per bucket via a sweep over start/stop events."""
    dia, ex = ctx.dia, ctx.S.ex
    start = max(ctx.f.start, ctx.f.end - timedelta(days=31))
    grain = "hour" if ctx.f.end - start <= timedelta(days=4) else "day"
    lead = start - timedelta(days=1)  # executions already running when the window opens
    base = ctx.conds(time=False, status=False) + [ex.c.startedAt >= dia.dt(lead), ex.c.startedAt < dia.dt(ctx.f.end)]
    counted = or_(ex.c.stoppedAt.isnot(None), ex.c.status == "running")
    a = select(ex.c.startedAt.label("ts"), literal(1).label("d")).where(*base, counted)
    b = select(ex.c.stoppedAt.label("ts"), literal(-1).label("d")).where(*base, ex.c.stoppedAt.isnot(None))
    ev = union_all(a, b).subquery()
    run = select(ev.c.ts, func.sum(ev.c.d).over(order_by=(ev.c.ts, ev.c.d)).label("c")).subquery()
    bk = dia.bucket(run.c.ts, grain).label("b")
    stmt = select(bk, func.max(run.c.c).label("peak"), func.avg(run.c.c).label("avg")) \
        .where(run.c.ts >= dia.dt(start)).group_by(bk).order_by(bk)
    got = {dia.bucket_key(r["b"], grain): r for r in ctx.conn.execute(stmt).mappings()}
    window = type(ctx.f)(start=start, end=ctx.f.end)
    rows = []
    for key in bucket_keys(window, grain, dia.tz):
        r = got.get(key)
        rows.append({"bucket": key, "peak": int(r["peak"]) if r else 0,
                     "avg": round(float(r["avg"]), 2) if r else 0})
    cols = [Col("bucket", "Time"), Col("peak", "Peak concurrency", "int"), Col("avg", "Event average", "num")]
    note = None if start == ctx.f.start else "Concurrency is computed for the last 31 days at most."
    return Result(cols, rows, {"grain": grain, "note": note})


@dataset("reliability", "Raw vs. effective error rate")
def reliability(ctx: Ctx) -> Result:
    S, dia, ex = ctx.S, ctx.dia, ctx.S.ex
    if not S.features()["retries"]:
        raise Unavailable("The retryOf / retrySuccessId columns are missing.")
    grain = ctx.f.resolved_grain()
    bad, first = failed_c(ex), ex.c.retryOf.is_(None)
    b = dia.bucket(ex.c.startedAt, grain).label("b")
    stmt = select(b, func.count().label("total"), func.count().filter(bad).label("failed"),
                  func.count().filter(first).label("eff_total"),
                  func.count().filter(bad & first & ex.c.retrySuccessId.is_(None)).label("eff_failed"),
                  func.count().filter(ex.c.retryOf.isnot(None)).label("retries"),
                  func.count().filter(bad & ex.c.retrySuccessId.isnot(None)).label("recovered")) \
        .where(*ctx.conds()).group_by(b).order_by(b)
    got = {dia.bucket_key(r["b"], grain): r for r in ctx.conn.execute(stmt).mappings()}
    rows = []
    for key in bucket_keys(ctx.f, grain, dia.tz):
        r = got.get(key)
        if not r:
            rows.append({"bucket": key, "total": 0, "failed": 0, "error_rate": None, "eff_error_rate": None,
                         "retries": 0, "recovered": 0})
            continue
        rows.append({"bucket": key, "total": r["total"], "failed": r["failed"],
                     "error_rate": rate(r["failed"], r["total"]), "eff_error_rate": rate(r["eff_failed"], r["eff_total"]),
                     "retries": r["retries"], "recovered": r["recovered"]})
    cols = [Col("bucket", "Time"), Col("total", "Executions", "int"), Col("failed", "Failed", "int"),
            Col("error_rate", "Raw error rate", "pct"), Col("eff_error_rate", "Effective error rate", "pct"),
            Col("retries", "Retry attempt", "int"), Col("recovered", "Recovered", "int")]
    return Result(cols, rows, {"grain": grain})


@dataset("deploys", "Error rate by version (deploy)")
def deploys(ctx: Ctx) -> Result:
    """Error rate per workflow version, compared with the version that ran before it."""
    S, dia, ex = ctx.S, ctx.dia, ctx.S.ex
    if not S.has("ex.workflowVersionId"):
        raise Unavailable("execution_entity.workflowVersionId is missing (older n8n); versions cannot be compared.")
    d = dia.ms(ex.c.startedAt, ex.c.stoppedAt)
    stmt = select(ex.c.workflowId, ex.c.workflowVersionId, func.count().label("total"),
                  func.count().filter(failed_c(ex)).label("failed"), func.min(ex.c.startedAt).label("first_run"),
                  func.max(ex.c.startedAt).label("last_run"), dia.pct(d, 0.95).label("p95")) \
        .where(*ctx.conds(), ex.c.workflowVersionId.isnot(None)).group_by(ex.c.workflowId, ex.c.workflowVersionId)
    per_wf: dict[str, list[dict]] = defaultdict(list)
    for r in ctx.conn.execute(stmt).mappings():
        per_wf[str(r["workflowId"])].append(dict(r))
    hist = {}
    if S.has("hist") and per_wf:
        h = S.hist
        cols = [h.c.versionId, h.c.authors, h.c.createdAt]
        if "autosaved" in h.c:
            cols.append(h.c.autosaved)
        ids = list(per_wf)
        for i in range(0, len(ids), 500):
            for r in ctx.conn.execute(select(*cols).where(h.c.workflowId.in_(ids[i:i + 500]))).mappings():
                hist[str(r["versionId"]).strip()] = r
    rows = []
    for wid, versions in per_wf.items():
        versions.sort(key=lambda v: dia.aware(v["first_run"]))
        prev = None
        for v in versions:
            vid = str(v["workflowVersionId"]).strip()
            h = hist.get(vid)
            er = rate(v["failed"], v["total"])
            prev_er = rate(prev["failed"], prev["total"]) if prev else None
            rows.append({
                "workflow_id": wid, "workflow": ctx.wf_name(wid), "version": vid[:8],
                "saved_at": h["createdAt"] if h else None, "author": h["authors"] if h else None,
                "autosaved": bool(h.get("autosaved")) if h else None,
                "first_run": v["first_run"], "last_run": v["last_run"], "total": v["total"], "failed": v["failed"],
                "error_rate": er, "prev_error_rate": prev_er,
                "delta": (er - prev_er) if er is not None and prev_er is not None else None,
                "p95_ms": fnum(v["p95"]), "versions_in_range": len(versions),
            })
            prev = v
    if ctx.args.get("all") != "1":
        rows = [r for r in rows if r["versions_in_range"] > 1]
    rows.sort(key=lambda r: (-(r["delta"] if r["delta"] is not None else -1e9), r["workflow"] or ""))
    cols = [Col("workflow", "Workflow", sens="wfname", link="/workflows/{workflow_id}"), Col("version", "Version"),
            Col("saved_at", "Saved at", "datetime"), Col("author", "Author", sens="person"),
            Col("autosaved", "Autosaved", "bool"), Col("first_run", "First run", "datetime"),
            Col("last_run", "Last run", "datetime"), Col("total", "Executions", "int"), Col("failed", "Failed", "int"),
            Col("error_rate", "Error rate", "pct"), Col("prev_error_rate", "Previous version", "pct"),
            Col("delta", "Change (pts)", "num"), Col("p95_ms", "p95", "ms")]
    return Result(cols, rows)


@dataset("credential_usage", "Credential blast radius")
def credential_usage(ctx: Ctx) -> Result:
    """Which workflows share a credential. Names and types only — credential contents are never queried."""
    inv = ctx.inventory()
    names = {}
    if ctx.S.has("cred"):
        c = ctx.S.cred
        names = {str(i): (n, t) for i, n, t in ctx.conn.execute(select(c.c.id, c.c.name, c.c.type))}
    use: dict[tuple, dict] = {}
    for w in inv.values():
        if w["archived"]:
            continue
        for n in w["nodes"]:
            for cr in n["creds"]:
                key = (cr["id"] or cr["name"], cr["type"])
                u = use.setdefault(key, {"credential_id": cr["id"], "name": names.get(cr["id"], (cr["name"],))[0],
                                         "type": cr["type"], "_wf": {}, "nodes": 0,
                                         "exists": (cr["id"] in names) if names else None})
                u["_wf"][w["id"]] = w
                u["nodes"] += 1
    rows = []
    for u in use.values():
        wfs = u.pop("_wf")
        u["workflows"] = len(wfs)
        u["active_workflows"] = sum(1 for w in wfs.values() if w["active"])
        u["workflow_names"] = sorted(w["name"] for w in wfs.values())[:15]
        rows.append(u)
    used = {u["credential_id"] for u in rows}
    for cid, (name, ctype) in names.items():
        if cid not in used:
            rows.append({"credential_id": cid, "name": name, "type": ctype, "nodes": 0, "exists": True,
                         "workflows": 0, "active_workflows": 0, "workflow_names": []})
    rows.sort(key=lambda u: (-u["workflows"], u["name"] or ""))
    cols = [Col("name", "Credential", sens="text"), Col("type", "Type"), Col("workflows", "Workflows", "int"),
            Col("active_workflows", "Active workflows", "int"), Col("nodes", "Node", "int"),
            Col("exists", "Record exists", "bool"),
            Col("workflow_names", "Workflows", "list", sens="wfname")]
    return Result(cols, rows)


@dataset("node_usage", "Node type usage")
def node_usage(ctx: Ctx) -> Result:
    use: dict[str, dict] = {}
    for w in ctx.inventory().values():
        if w["archived"]:
            continue
        for n in w["nodes"]:
            u = use.setdefault(n["type"], {"node_type": short_type(n["type"]), "full_type": n["type"],
                                           "core": is_core_node(n["type"]), "nodes": 0, "disabled": 0, "_wf": set(),
                                           "_active": set()})
            u["nodes"] += 1
            u["disabled"] += int(n["disabled"])
            u["_wf"].add(w["id"])
            if w["active"]:
                u["_active"].add(w["id"])
    rows = []
    for u in use.values():
        u["workflows"], u["active_workflows"] = len(u.pop("_wf")), len(u.pop("_active"))
        u["community"] = not u.pop("core")
        rows.append(u)
    rows.sort(key=lambda u: -u["workflows"])
    cols = [Col("node_type", "Node type"), Col("full_type", "Full name"), Col("community", "Community / custom node", "bool"),
            Col("workflows", "Workflows", "int"), Col("active_workflows", "Active workflows", "int"),
            Col("nodes", "Nodes", "int"), Col("disabled", "Disabled", "int")]
    return Result(cols, rows)


@dataset("exec_metadata", "Execution metadata keys")
def exec_metadata(ctx: Ctx) -> Result:
    S, ex = ctx.S, ctx.S.ex
    if not S.has("meta"):
        raise Unavailable("The execution_metadata table is missing.")
    m = S.meta
    stmt = select(m.c.key, func.count().label("count"), func.count(func.distinct(m.c.value)).label("distinct_values"),
                  func.count(func.distinct(ex.c.workflowId)).label("workflows")) \
        .select_from(m.join(ex, ex.c.id == m.c.executionId)).where(*ctx.conds()).group_by(m.c.key) \
        .order_by(func.count().desc()).limit(500)
    rows = [dict(r) for r in ctx.conn.execute(stmt).mappings()]
    cols = [Col("key", "Key", sens="text"), Col("count", "Records", "int"),
            Col("distinct_values", "Distinct values", "int"), Col("workflows", "Workflows", "int")]
    return Result(cols, rows)


# ----------------------------------------------------------------------------- storage (always the n8n DB itself)
@dataset("storage_tables", "Table sizes")
def storage_tables(ctx: Ctx) -> Result:
    if not ctx.sdia.pg:
        raise Unavailable("Table sizes are only available on a PostgreSQL source.")
    rows = [dict(r) for r in ctx.src.execute(text(
        "SELECT c.relname AS table, pg_total_relation_size(c.oid) AS total_bytes, pg_relation_size(c.oid) AS heap_bytes, "
        "pg_indexes_size(c.oid) AS index_bytes, "
        "GREATEST(pg_total_relation_size(c.oid) - pg_relation_size(c.oid) - pg_indexes_size(c.oid), 0) AS toast_bytes, "
        "GREATEST(c.reltuples, 0)::bigint AS est_rows "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE c.relkind = 'r' AND n.nspname = COALESCE(CAST(:schema AS text), current_schema()) "
        "ORDER BY 2 DESC LIMIT 25"), {"schema": ctx.settings.db_schema}).mappings()]
    whole = sum(r["total_bytes"] for r in rows)
    for r in rows:
        r["share"] = rate(r["total_bytes"], whole)
    cols = [Col("table", "Table"), Col("total_bytes", "Total", "bytes"), Col("share", "Share", "pct"),
            Col("heap_bytes", "Data", "bytes"), Col("toast_bytes", "TOAST (large fields)", "bytes"),
            Col("index_bytes", "Indexes", "bytes"), Col("est_rows", "Estimated rows", "int")]
    return Result(cols, rows)


def _size_expr(ctx: Ctx):
    """Stored payload bytes per execution: n8n's own counters when present, else the stored column size."""
    SS, ex = ctx.SS, ctx.SS.ex
    if SS.has("ex.jsonSizeBytes"):
        size = func.coalesce(ex.c.jsonSizeBytes, 0)
        if SS.has("ex.binaryDataSizeBytes"):
            size = size + func.coalesce(ex.c.binaryDataSizeBytes, 0)
        return size, ex, "n8n counters (jsonSizeBytes + binaryDataSizeBytes)"
    if not SS.has("exd"):
        raise Unavailable("The execution_data table is missing.")
    exd = SS.exd
    col = func.pg_column_size(exd.c.data) if ctx.sdia.pg else func.length(exd.c.data)
    return col, ex.join(exd, exd.c.executionId == ex.c.id), "stored (compressed) column size"


@dataset("storage_workflows", "Workflows filling the storage")
def storage_workflows(ctx: Ctx) -> Result:
    SS, ex, dia = ctx.SS, ctx.SS.ex, ctx.sdia
    size, frm, basis = _size_expr(ctx)
    stmt = select(ex.c.workflowId, func.count().label("executions"), func.sum(size).label("bytes"),
                  func.avg(size).label("avg_bytes"), func.max(size).label("max_bytes")) \
        .select_from(frm).where(*ctx.f.conds(SS, dia)).group_by(ex.c.workflowId) \
        .order_by(func.sum(size).desc().nulls_last()).limit(200)
    rows = []
    for r in ctx.src.execute(stmt).mappings():
        rows.append({"workflow_id": str(r["workflowId"]), "workflow": ctx.wf_name(r["workflowId"]),
                     "executions": r["executions"], "bytes": fnum(r["bytes"]) or 0, "avg_bytes": fnum(r["avg_bytes"]),
                     "max_bytes": fnum(r["max_bytes"])})
    whole = sum(r["bytes"] for r in rows)
    days = max(ctx.f.span.total_seconds() / 86400, 1e-9)
    for r in rows:
        r["share"] = rate(r["bytes"], whole)
        r["bytes_per_day"] = r["bytes"] / days
    cols = [Col("workflow", "Workflow", sens="wfname", link="/workflows/{workflow_id}"),
            Col("bytes", "Execution data", "bytes"), Col("share", "Share", "pct"),
            Col("bytes_per_day", "Growth per day", "bytes"), Col("executions", "Executions", "int"),
            Col("avg_bytes", "Avg / execution", "bytes"), Col("max_bytes", "Largest", "bytes")]
    return Result(cols, rows, {"note": f"Size basis: {basis}."})


@dataset("storage_growth", "Execution data growth")
def storage_growth(ctx: Ctx) -> Result:
    SS, ex, dia = ctx.SS, ctx.SS.ex, ctx.sdia
    size, frm, basis = _size_expr(ctx)
    grain = ctx.f.resolved_grain()
    b = dia.bucket(ex.c.startedAt, grain).label("b")
    stmt = select(b, func.count().label("executions"), func.sum(size).label("bytes")) \
        .select_from(frm).where(*ctx.f.conds(SS, dia)).group_by(b).order_by(b)
    got = {dia.bucket_key(r["b"], grain): r for r in ctx.src.execute(stmt).mappings()}
    rows, cum = [], 0.0
    for key in bucket_keys(ctx.f, grain, dia.tz):
        r = got.get(key)
        val = float(r["bytes"] or 0) if r else 0.0
        cum += val
        rows.append({"bucket": key, "executions": r["executions"] if r else 0, "bytes": val, "cumulative": cum})
    days = max(ctx.f.span.total_seconds() / 86400, 1e-9)
    per_day = cum / days
    cols = [Col("bucket", "Time"), Col("executions", "Executions", "int"), Col("bytes", "New data", "bytes"),
            Col("cumulative", "Cumulative", "bytes")]
    return Result(cols, rows, {"grain": grain, "bytes_per_day": per_day, "forecast_30d": per_day * 30,
                               "note": f"Averaging {per_day / 1048576:.2f} MB per day; at this pace "
                                       f"about {per_day * 30 / 1048576:.1f} MB in 30 days (before n8n pruning). {basis}."})
