"""Reliability: service-level objectives, incidents and recovery time, anomalies, and what can be cleaned up."""
from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from statistics import median

from sqlalchemy import and_, case, func, select

from ..filters import FAILED
from .base import Col, Ctx, Result, dataset, fnum, rate
from .workflows import _matches_workflow_filters, _per_workflow

WF = Col("workflow", "Workflow", sens="wfname", link="/workflows/{workflow_id}")


# ----------------------------------------------------------------------------- service-level objective
def _slo_rows(ctx: Ctx) -> tuple[list[dict], float]:
    memo = getattr(ctx, "_slo", None)
    if memo is not None:
        return memo
    target = ctx.arg_float("target", ctx.settings.slo_target, 50.0, 99.999)
    min_runs = ctx.arg_int("min_runs", 20, 1, 1_000_000)
    rows = []
    for wid, s in _per_workflow(ctx).items():
        total = s["total"]
        if total < min_runs:
            continue
        failed = s["failed"] - (s.get("recovered") or 0)  # a failure that a retry recovered did not break the objective
        allowed = total * (100.0 - target) / 100.0
        used = failed / allowed * 100.0 if allowed else None
        status = "met" if failed <= allowed * 0.75 else "at risk" if failed <= allowed else "breached"
        rows.append({"workflow_id": wid, "workflow": ctx.wf_name(wid), "status": status, "total": total, "failed": failed,
                     "success_rate": 100.0 - failed / total * 100.0, "target": target, "allowed": allowed,
                     "budget_used": used, "budget_left": allowed - failed})
    rows.sort(key=lambda r: -(r["budget_used"] or 0))
    ctx._slo = (rows, target)
    return ctx._slo


@dataset("slo", "Service-level objective and error budget")
def slo(ctx: Ctx) -> Result:
    """Success rate per workflow against the objective. The error budget is the number of failures the
    objective tolerates in the range; 100 % used means the objective is broken."""
    rows, target = _slo_rows(ctx)
    cols = [WF, Col("status", "Objective"), Col("total", "Executions", "int"),
            Col("failed", "Unrecovered failures", "int"), Col("success_rate", "Success rate", "pct"),
            Col("target", "Target", "pct"), Col("allowed", "Failures allowed", "num"),
            Col("budget_used", "Error budget used", "pct"), Col("budget_left", "Failures left in budget", "num")]
    return Result(cols, rows, {"target": target})


# ----------------------------------------------------------------------------- incidents
MIN_FAILURES = 3  # fewer consecutive failures than this are noise on a busy workflow, not an incident


def _incidents(ctx: Ctx) -> list[dict]:
    """Runs of consecutive failures per workflow, with the success that ended each run (if any)."""
    memo = getattr(ctx, "_incident_rows", None)
    if memo is not None:
        return memo
    dia, ex = ctx.dia, ctx.S.ex
    min_failures = ctx.arg_int("min_failures", MIN_FAILURES, 1, 1000)
    ok = ex.c.status == "success"
    # every success opens a new group, so the failures that follow one share its running count
    grp = func.sum(case((ok, 1), else_=0)).over(partition_by=ex.c.workflowId, order_by=(ex.c.startedAt, ex.c.id))
    runs = select(ex.c.workflowId.label("wid"), ex.c.startedAt.label("ts"), ex.c.status.label("status"), grp.label("g")) \
        .where(*ctx.conds(status=False), ex.c.status.in_(("success", *FAILED))).cte("runs")
    streak = select(runs.c.wid, runs.c.g, func.count().label("failures"), func.min(runs.c.ts).label("began"),
                    func.max(runs.c.ts).label("last_failure")) \
        .where(runs.c.status.in_(FAILED)).group_by(runs.c.wid, runs.c.g).having(func.count() >= min_failures).subquery()
    fixed = select(runs.c.wid, runs.c.g, func.min(runs.c.ts).label("at")).where(runs.c.status == "success") \
        .group_by(runs.c.wid, runs.c.g).subquery()
    stmt = select(streak.c.wid, streak.c.failures, streak.c.began, streak.c.last_failure, fixed.c.at.label("recovered_at")) \
        .select_from(streak.outerjoin(fixed, and_(fixed.c.wid == streak.c.wid, fixed.c.g == streak.c.g + 1))) \
        .order_by(streak.c.began.desc()).limit(2000)
    now = datetime.now(UTC)
    rows = []
    for r in ctx.conn.execute(stmt).mappings():
        began, fixed_at = dia.aware(r["began"]), dia.aware(r["recovered_at"])
        wid = str(r["wid"])
        rows.append({"workflow_id": wid, "workflow": ctx.wf_name(wid), "status": "recovered" if fixed_at else "ongoing",
                     "began": r["began"], "last_failure": r["last_failure"], "recovered_at": r["recovered_at"],
                     "failures": r["failures"], "duration_ms": ((fixed_at or now) - began).total_seconds() * 1000})
    ctx._incident_rows = rows
    return rows


@dataset("incidents", "Incident history")
def incidents(ctx: Ctx) -> Result:
    """An incident is a run of consecutive failures of one workflow; it ends with the next success."""
    rows = [dict(r) for r in _incidents(ctx)]
    cols = [WF, Col("status", "State"), Col("began", "Began", "datetime"), Col("failures", "Consecutive failures", "int"),
            Col("duration_ms", "Lasted", "ms"), Col("last_failure", "Last failure", "datetime"),
            Col("recovered_at", "Recovered at", "datetime")]
    return Result(cols, rows)


@dataset("recovery", "Recovery time by workflow")
def recovery(ctx: Ctx) -> Result:
    per: dict[str, list[dict]] = defaultdict(list)
    for r in _incidents(ctx):
        per[r["workflow_id"]].append(r)
    rows = []
    for wid, items in per.items():
        closed = [r["duration_ms"] for r in items if r["status"] == "recovered"]
        rows.append({"workflow_id": wid, "workflow": items[0]["workflow"], "incidents": len(items),
                     "ongoing": len(items) - len(closed), "failures": sum(r["failures"] for r in items),
                     "mttr_ms": sum(closed) / len(closed) if closed else None,
                     "longest_ms": max(r["duration_ms"] for r in items),
                     "downtime_ms": sum(r["duration_ms"] for r in items)})
    rows.sort(key=lambda r: -r["downtime_ms"])
    cols = [WF, Col("incidents", "Incidents", "int"), Col("ongoing", "Ongoing", "int"),
            Col("failures", "Failures in incidents", "int"), Col("mttr_ms", "Mean time to recover", "ms"),
            Col("longest_ms", "Longest incident", "ms"), Col("downtime_ms", "Time in incident", "ms")]
    return Result(cols, rows)


@dataset("reliability_kpis", "Reliability at a glance")
def reliability_kpis(ctx: Ctx) -> Result:
    slo_rows, target = _slo_rows(ctx)
    inc = _incidents(ctx)
    closed = [r["duration_ms"] for r in inc if r["status"] == "recovered"]
    met = sum(1 for r in slo_rows if r["status"] != "breached")
    failed, allowed = sum(r["failed"] for r in slo_rows), sum(r["allowed"] for r in slo_rows)
    ongoing = len(inc) - len(closed)

    def tile(key, label, value, kind, note):
        return {"key": key, "label": label, "value": fnum(value), "prev": None, "type": kind, "better": None, "note": note}
    rows = [
        tile("slo_met", f"Meeting {target:g}% target", rate(met, len(slo_rows)), "pct",
             f"{met} of {len(slo_rows)} workflows"),
        tile("budget", "Error budget used", (failed / allowed * 100.0) if allowed else None, "pct",
             f"{failed} failures, {allowed:.0f} allowed"),
        tile("incidents", "Incidents", len(inc), "int", f"{ongoing} ongoing" if ongoing else "All recovered"),
        tile("mttr", "Mean time to recover", sum(closed) / len(closed) if closed else None, "ms",
             f"Across {len(closed)} recovered incidents"),
        tile("longest", "Longest incident", max((r["duration_ms"] for r in inc), default=None), "ms",
             "Failures until the next success"),
    ]
    cols = [Col("label", "Metric"), Col("value", "Value", "num"), Col("type", "Unit"), Col("note", "Detail")]
    return Result(cols, rows)


# ----------------------------------------------------------------------------- anomalies
WEEKS = 4            # baseline: the same 24-hour window on this many earlier weeks
VOLUME_RATIO = 2.0   # volume at least this many times above / below the usual
SLOW_RATIO = 2.0     # p95 at least this many times the usual ...
SLOW_MIN_MS = 1000   # ... and at least this much slower in absolute terms
FAILURE_POINTS = 10  # error rate up by this many points


@dataset("anomalies", "Unusual in the last 24 hours")
def anomalies(ctx: Ctx) -> Result:
    """The 24 hours up to the end of the range against the same weekday window of the previous weeks."""
    end, day = ctx.f.end, timedelta(days=1)
    cur = _per_workflow(ctx, end - day, end)
    weeks = [_per_workflow(ctx, end - day - timedelta(weeks=k), end - timedelta(weeks=k)) for k in range(1, WEEKS + 1)]
    weeks = [w for w in weeks if w]  # weeks without any data (pruned, or before the instance existed) say nothing
    rows = []
    if len(weeks) >= 2:
        for wid in set(cur).union(*weeks):
            c = cur.get(wid, {})
            total = c.get("total", 0)
            usual = median(w.get(wid, {}).get("total", 0) for w in weeks)
            base_total = sum(w.get(wid, {}).get("total", 0) for w in weeks)
            base_er = rate(sum(w.get(wid, {}).get("failed", 0) for w in weeks), base_total)
            p95s = [float(w[wid]["p95_ms"]) for w in weeks if wid in w and w[wid]["p95_ms"] is not None]
            usual_p95 = median(p95s) if p95s else None
            er, p95 = rate(c.get("failed", 0), total), fnum(c.get("p95_ms"))
            signals = []
            if usual >= 5 and total >= usual * VOLUME_RATIO:
                signals.append("volume spike")
            if usual >= 5 and total <= usual / VOLUME_RATIO:
                signals.append("volume drop")
            if total >= 5 and er is not None and er - (base_er or 0) >= FAILURE_POINTS:
                signals.append("more failures")
            if total >= 5 and p95 and usual_p95 and p95 >= usual_p95 * SLOW_RATIO and p95 - usual_p95 >= SLOW_MIN_MS:
                signals.append("slower")
            if signals:
                rows.append({"workflow_id": wid, "workflow": ctx.wf_name(wid), "signals": signals, "total": total,
                             "usual_total": usual, "volume_ratio": total / usual if usual else None,
                             "error_rate": er, "usual_error_rate": base_er, "p95_ms": p95, "usual_p95_ms": usual_p95})
    rows.sort(key=lambda r: (-len(r["signals"]), -(r["error_rate"] or 0), r["workflow"] or ""))
    cols = [WF, Col("signals", "Unusual", "list"), Col("total", "Runs (24 h)", "int"), Col("usual_total", "Usual runs", "num"),
            Col("volume_ratio", "× usual volume", "num"), Col("error_rate", "Error rate", "pct"),
            Col("usual_error_rate", "Usual error rate", "pct"), Col("p95_ms", "p95", "ms"),
            Col("usual_p95_ms", "Usual p95", "ms")]
    note = None if len(weeks) >= 2 else "Not enough history: at least two earlier weeks with data are needed for a baseline."
    return Result(cols, rows, {"weeks": len(weeks), "note": note})


# ----------------------------------------------------------------------------- cleanup
@dataset("cleanup", "Cleanup candidates")
def cleanup(ctx: Ctx) -> Result:
    """Things that only cost attention: workflows that never run, credentials nothing uses, switched-off nodes.
    Independent of the selected time range."""
    S, dia = ctx.S, ctx.dia
    stale_days = ctx.arg_int("stale_days", 90, 7, 3650)
    last = ctx.state.last_runs(ctx.conn)
    now = datetime.now(UTC)
    rows = []
    used: set[str] = set()
    for wid, w in ctx.inventory().items():
        if w["archived"]:
            continue
        used.update(c["id"] for n in w["nodes"] for c in n["creds"])
        if not _matches_workflow_filters(ctx, w):
            continue
        ran = dia.aware(last.get(wid))
        idle = (now - ran).days if ran else None
        row = {"workflow_id": wid, "workflow": w["name"], "last_run": last.get(wid), "idle_days": idle}
        if ran is None and (now - dia.aware(w["created"])).days >= 1:
            kind = "Active, but never ran" if w["active"] else "Inactive and never ran"
            rows.append({**row, "kind": kind, "detail": "No execution is retained for this workflow",
                         "action": "Check its trigger" if w["active"] else "Archive or delete"})
        elif idle is not None and idle >= stale_days:
            rows.append({**row, "kind": f"No run in {stale_days}+ days", "detail": f"Last ran {idle} days ago",
                         "action": "Archive if it is no longer needed"})
        off = [n["name"] for n in w["nodes"] if n["disabled"]]
        if off:
            rows.append({**row, "kind": "Disabled nodes", "action": "Remove or re-enable",
                         "detail": f"{len(off)} switched off: " + ", ".join(off[:5])})
    if S.has("cred") and not (ctx.f.workflow_ids or ctx.f.q):
        c = S.cred
        for cid, name, ctype in ctx.conn.execute(select(c.c.id, c.c.name, c.c.type)):
            if str(cid) not in used:
                rows.append({"workflow_id": None, "workflow": None, "last_run": None, "idle_days": None,
                             "kind": "Unused credential", "detail": f"{name} ({ctype})", "action": "Revoke and delete"})
    order = {"Active, but never ran": 0, "Unused credential": 2, "Disabled nodes": 3, "Inactive and never ran": 4}
    rows.sort(key=lambda r: (order.get(r["kind"], 1), -(r["idle_days"] or 0), r["workflow"] or r["detail"]))
    cols = [Col("kind", "Finding"), WF, Col("detail", "Detail", sens="text"), Col("last_run", "Last run", "datetime"),
            Col("idle_days", "Idle days", "int"), Col("action", "Suggested action")]
    return Result(cols, rows)
