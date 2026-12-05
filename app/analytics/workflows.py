from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, func, or_, select

from ..n8ndata import short_type
from .base import Col, Ctx, Result, dataset, failed_c, fnum, rate


def _per_workflow(ctx: Ctx, start=None, end=None) -> dict[str, dict]:
    S, dia, ex = ctx.S, ctx.dia, ctx.S.ex
    d = dia.ms(ex.c.startedAt, ex.c.stoppedAt)
    bad = failed_c(ex)
    cols = [
        ex.c.workflowId, func.count().label("total"),
        func.count().filter(ex.c.status == "success").label("success"),
        func.count().filter(bad).label("failed"),
        func.avg(d).label("avg_ms"), dia.pct(d, 0.5).label("p50_ms"), dia.pct(d, 0.95).label("p95_ms"),
        func.max(d).label("max_ms"), func.sum(d).label("runtime_ms"),
        func.max(ex.c.startedAt).label("last_run"),
        func.max(ex.c.startedAt).filter(bad).label("last_failure"),
    ]
    if S.features()["retries"]:
        cols.append(func.count().filter(bad & ex.c.retrySuccessId.isnot(None)).label("recovered"))
    stmt = select(*cols).where(*ctx.conds(start=start, end=end)).group_by(ex.c.workflowId)
    return {str(r["workflowId"]): dict(r) for r in ctx.conn.execute(stmt).mappings()}


def _matches_workflow_filters(ctx: Ctx, w: dict) -> bool:
    f = ctx.f
    if f.workflow_ids and w["id"] not in f.workflow_ids:
        return False
    if f.q and f.q.lower() not in (w["name"] or "").lower():
        return False
    if f.active and w["active"] != (f.active == "1"):
        return False
    if f.project_id and w["project_id"] != f.project_id:
        return False
    if f.owner_id and w["owner_id"] != f.owner_id:
        return False
    return not (f.folder_id and w["folder_id"] not in (f.folder_ids or [f.folder_id]))


WF_COLS = [
    Col("workflow", "Workflow", sens="wfname", link="/workflows/{workflow_id}"),
    Col("active", "Active", "bool"), Col("project", "Project", link="/projects/{project_id}"), Col("tags", "Tags", "list"),
    Col("triggers", "Triggers", "list"),
    Col("total", "Executions", "int"), Col("failed", "Failed", "int"), Col("error_rate", "Error rate", "pct"),
    Col("recovered", "Recovered by retry", "int"),
    Col("avg_ms", "Avg duration", "ms"), Col("p50_ms", "p50", "ms"), Col("p95_ms", "p95", "ms"), Col("max_ms", "Max", "ms"),
    Col("runtime_ms", "Total runtime", "ms"), Col("last_run", "Last run", "datetime"),
    Col("last_failure", "Last failure", "datetime"),
]


def _stat_row(ctx: Ctx, wid: str, s: dict | None) -> dict:
    w = ctx.inventory().get(wid)
    s = s or {}
    return {
        "workflow_id": wid, "workflow": ctx.wf_name(wid),
        "active": w["active"] if w else None, "project": ctx.project_name(w) if w else None,
        "project_id": (w["project_id"] or "") if w else "",
        "tags": w["tags"] if w else [], "triggers": w["triggers"] if w else [],
        "total": s.get("total", 0), "failed": s.get("failed", 0),
        "error_rate": rate(s.get("failed", 0), s.get("total", 0)), "recovered": s.get("recovered", 0),
        "avg_ms": fnum(s.get("avg_ms")), "p50_ms": fnum(s.get("p50_ms")), "p95_ms": fnum(s.get("p95_ms")),
        "max_ms": fnum(s.get("max_ms")), "runtime_ms": fnum(s.get("runtime_ms")),
        "last_run": s.get("last_run"), "last_failure": s.get("last_failure"),
    }


@dataset("workflow_stats", "Workflow performance")
def workflow_stats(ctx: Ctx) -> Result:
    stats = _per_workflow(ctx)
    rows = [_stat_row(ctx, wid, s) for wid, s in stats.items()]
    rows.sort(key=lambda r: -r["total"])
    return Result(WF_COLS, rows)


@dataset("inventory", "Workflow inventory")
def inventory(ctx: Ctx) -> Result:
    """Every workflow, including the ones that did not run in the selected range."""
    stats = _per_workflow(ctx)
    rows = []
    for wid, w in ctx.inventory().items():
        if not _matches_workflow_filters(ctx, w):
            continue
        if (ctx.f.tag_ids or ctx.f.statuses or ctx.f.modes) and wid not in stats:
            continue  # execution-level filters are on: list only workflows that have matching runs
        row = _stat_row(ctx, wid, stats.get(wid))
        creds = {(c["type"], c["id"]) for n in w["nodes"] for c in n["creds"]}
        row.update(owner=w["owner"], owner_id=w["owner_id"] or "", archived=w["archived"], folder=w["folder"],
                   nodes=len(w["nodes"]),
                   node_types=sorted({short_type(n["type"]) for n in w["nodes"]}), credentials=len(creds),
                   created=w["created"], updated=w["updated"])
        rows.append(row)
    rows.sort(key=lambda r: (not r["active"], -(r["total"] or 0), r["workflow"] or ""))
    cols = WF_COLS[:3] + [Col("owner", "Owner", sens="person", link=ctx.user_link("owner_id")), Col("folder", "Folder"),
                          Col("archived", "Archived", "bool")] + WF_COLS[3:5] + [
        Col("nodes", "Node", "int"), Col("credentials", "Credential", "int"),
        Col("node_types", "Node types", "list")] + WF_COLS[5:8] + [WF_COLS[11], WF_COLS[14]] + [
        Col("updated", "Updated", "datetime"), Col("created", "Created", "datetime")]
    return Result(cols, rows)


@dataset("regressions", "Regressions and improvements vs. previous period")
def regressions(ctx: Ctx) -> Result:
    cur = _per_workflow(ctx)
    prev = _per_workflow(ctx, ctx.f.start - ctx.f.span, ctx.f.start)
    min_runs = ctx.arg_int("min_runs", 5, 1, 100000)
    rows = []
    for wid in set(cur) | set(prev):
        c, p = cur.get(wid, {}), prev.get(wid, {})
        if max(c.get("total", 0), p.get("total", 0)) < min_runs:
            continue
        er_c, er_p = rate(c.get("failed", 0), c.get("total", 0)), rate(p.get("failed", 0), p.get("total", 0))
        p95_c, p95_p = fnum(c.get("p95_ms")), fnum(p.get("p95_ms"))
        vol = None
        if p.get("total"):
            vol = (c.get("total", 0) - p["total"]) / p["total"] * 100
        rows.append({
            "workflow_id": wid, "workflow": ctx.wf_name(wid),
            "total": c.get("total", 0), "prev_total": p.get("total", 0), "volume_change": vol,
            "error_rate": er_c, "prev_error_rate": er_p,
            "error_rate_delta": (er_c - er_p) if er_c is not None and er_p is not None else None,
            "p95_ms": p95_c, "prev_p95_ms": p95_p,
            "p95_change": ((p95_c - p95_p) / p95_p * 100) if p95_c is not None and p95_p else None,
        })
    rows.sort(key=lambda r: -(r["error_rate_delta"] if r["error_rate_delta"] is not None else -1e9))
    cols = [Col("workflow", "Workflow", sens="wfname", link="/workflows/{workflow_id}"),
            Col("total", "Executions", "int"), Col("prev_total", "Previous executions", "int"),
            Col("volume_change", "Volume change", "pct"),
            Col("error_rate", "Error rate", "pct"), Col("prev_error_rate", "Previous error rate", "pct"),
            Col("error_rate_delta", "Error rate change (pts)", "num"),
            Col("p95_ms", "p95", "ms"), Col("prev_p95_ms", "Previous p95", "ms"), Col("p95_change", "p95 change", "pct")]
    return Result(cols, rows)


@dataset("silent", "Active workflows that went silent")
def silent(ctx: Ctx) -> Result:
    """Active workflows that missed their own cadence: silence longer than k × their p95 gap between runs."""
    S, dia, ex = ctx.S, ctx.dia, ctx.S.ex
    k = ctx.arg_float("k", 3.0, 1.5, 100.0)
    days = ctx.arg_int("lookback", 30, 7, 365)
    now = datetime.now(UTC)
    since = min(ctx.f.start, now - timedelta(days=days))
    conds = [ex.c.startedAt >= dia.dt(since), ex.c.mode != "manual"]
    sub = ctx.f.workflow_subquery(S)
    if sub is not None:
        conds.append(ex.c.workflowId.in_(sub))
    if ctx.f.workflow_ids:
        conds.append(ex.c.workflowId.in_(ctx.f.workflow_ids))
    inner = select(ex.c.workflowId.label("wid"), ex.c.startedAt.label("ts"),
                   func.lag(ex.c.startedAt).over(partition_by=ex.c.workflowId, order_by=ex.c.startedAt).label("prev")) \
        .where(*conds).subquery()
    gap = dia.ms(inner.c.prev, inner.c.ts)
    stmt = select(inner.c.wid, func.count().label("runs"), func.max(inner.c.ts).label("last_run"),
                  dia.pct(gap, 0.5).label("p50_gap"), dia.pct(gap, 0.95).label("p95_gap"),
                  func.max(gap).label("max_gap")).group_by(inner.c.wid)
    seen = {str(r["wid"]): r for r in ctx.conn.execute(stmt).mappings()}
    show_all = ctx.args.get("all") == "1"
    rows = []
    for wid, w in ctx.inventory().items():
        if not w["active"] or w["archived"]:
            continue
        r = seen.get(wid)
        if r is None:
            if sub is not None or ctx.f.workflow_ids:
                continue
            rows.append({"workflow_id": wid, "workflow": w["name"], "runs": 0, "last_run": None, "silence_ms": None,
                         "p50_gap_ms": None, "p95_gap_ms": None, "ratio": None,
                         "verdict": f"no runs in the last {days} days", "flag": True, "triggers": w["triggers"]})
            continue
        silence = (now - dia.aware(r["last_run"])).total_seconds() * 1000
        p95 = fnum(r["p95_gap"])
        ratio = silence / max(p95, 60_000.0) if p95 else None
        flag = bool(r["runs"] >= 5 and ratio is not None and ratio > k)
        if flag or show_all:
            rows.append({"workflow_id": wid, "workflow": w["name"], "runs": r["runs"], "last_run": r["last_run"],
                         "silence_ms": silence, "p50_gap_ms": fnum(r["p50_gap"]), "p95_gap_ms": p95, "ratio": ratio,
                         "verdict": "missed its cadence" if flag else "normal", "flag": flag, "triggers": w["triggers"]})
    rows.sort(key=lambda r: (not r["flag"], -(r["ratio"] or 1e12)))
    cols = [Col("workflow", "Workflow", sens="wfname", link="/workflows/{workflow_id}"), Col("verdict", "Status"),
            Col("triggers", "Triggers", "list"), Col("runs", "Executions (lookback)", "int"),
            Col("last_run", "Last run", "datetime"), Col("silence_ms", "Silence", "ms"),
            Col("p50_gap_ms", "Usual interval (p50)", "ms"), Col("p95_gap_ms", "p95 interval", "ms"),
            Col("ratio", "Silence / p95 interval", "num")]
    return Result(cols, rows, {"k": k, "lookback_days": days})


@dataset("broken_now", "Workflows on a failure streak")
def broken_now(ctx: Ctx) -> Result:
    """Workflows whose most recent executions are all failures (no success since the streak began)."""
    dia, ex = ctx.dia, ctx.S.ex
    bad = failed_c(ex)
    conds = ctx.conds(status=False)
    agg = select(ex.c.workflowId.label("wid"),
                 func.max(ex.c.startedAt).filter(ex.c.status == "success").label("last_ok"),
                 func.max(ex.c.startedAt).filter(bad).label("last_fail")) \
        .where(*conds).group_by(ex.c.workflowId).subquery()
    e2 = ex.alias("e2")
    stmt = select(agg.c.wid, agg.c.last_ok, agg.c.last_fail, func.count(e2.c.id).label("streak"),
                  func.min(e2.c.startedAt).label("since")) \
        .select_from(agg.join(e2, and_(
            e2.c.workflowId == agg.c.wid, e2.c.status.in_(("error", "crashed")),
            e2.c.startedAt >= dia.dt(ctx.f.start), e2.c.startedAt < dia.dt(ctx.f.end),
            or_(agg.c.last_ok.is_(None), e2.c.startedAt > agg.c.last_ok)))) \
        .where(agg.c.last_fail.isnot(None), or_(agg.c.last_ok.is_(None), agg.c.last_fail > agg.c.last_ok)) \
        .group_by(agg.c.wid, agg.c.last_ok, agg.c.last_fail)
    now = datetime.now(UTC)
    rows = []
    for r in ctx.conn.execute(stmt).mappings():
        wid = str(r["wid"])
        w = ctx.inventory().get(wid)
        rows.append({"workflow_id": wid, "workflow": ctx.wf_name(wid), "active": w["active"] if w else None,
                     "streak": r["streak"], "since": r["since"],
                     "broken_ms": (now - dia.aware(r["since"])).total_seconds() * 1000,
                     "last_ok": r["last_ok"], "last_fail": r["last_fail"]})
    rows.sort(key=lambda r: -r["streak"])
    cols = [Col("workflow", "Workflow", sens="wfname", link="/workflows/{workflow_id}"), Col("active", "Active", "bool"),
            Col("streak", "Consecutive failures", "int"), Col("since", "Streak began", "datetime"),
            Col("broken_ms", "Broken for", "ms"), Col("last_ok", "Last success (in range)", "datetime"),
            Col("last_fail", "Last failure", "datetime")]
    return Result(cols, rows)


@dataset("workflow_nodes", "Workflow nodes")
def workflow_nodes(ctx: Ctx) -> Result:
    w = ctx.inventory().get(ctx.args.get("id", ""))
    rows = []
    for n in (w["nodes"] if w else []):
        rows.append({"node": n["name"], "type": short_type(n["type"]), "full_type": n["type"],
                     "trigger": n["trigger"], "disabled": n["disabled"],
                     "credentials": [f'{c["name"]} ({c["type"]})' for c in n["creds"]]})
    cols = [Col("node", "Node", sens="text"), Col("type", "Type"), Col("trigger", "Trigger", "bool"),
            Col("disabled", "Disabled", "bool"), Col("credentials", "Credentials (names only)", "list")]
    return Result(cols, rows)
