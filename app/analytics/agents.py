"""n8n AI agents: which exist, what they depend on, and how their runs went.

The agent list comes from the analytics source (the replica when there is one); runs are always counted in the
n8n database itself, like execution payloads. Only counters are read — never an agent's definition (prompt,
tools), a message, a thread title or an error text.
"""
from __future__ import annotations

from sqlalchemy import func, select

from .base import Col, Ctx, Result, bucket_keys, dataset, fnum, rate
from .resources import count_by, need, pick, project_label, read

FAILED = "error"  # n8n's agent run states: running, success, error, cancelled, interrupted, awaiting


def _conds(ctx: Ctx, start=None, end=None) -> list:
    S, dia = ctx.SS, ctx.sdia
    e, th = S.aexec, S.athread
    conds = [e.c.threadId == th.c.id, e.c.createdAt >= dia.dt(start or ctx.f.start), e.c.createdAt < dia.dt(end or ctx.f.end)]
    if ctx.f.project_id:
        conds.append(th.c.projectId == ctx.f.project_id)
    if ctx.args.get("agent"):
        conds.append(th.c.agentId == ctx.args["agent"][:64])
    return conds


def _runs(ctx: Ctx, stmt, optional: bool = False):
    return read(ctx, stmt, "agent runs", source=True, optional=optional)


def _measures(ctx: Ctx) -> list:
    e, dia = ctx.SS.aexec, ctx.sdia
    took = dia.ms(e.c.startedAt, e.c.stoppedAt)
    return [func.count().label("runs"), func.count().filter(e.c.status == FAILED).label("failed"),
            func.count().filter(e.c.status == "success").label("success"),
            func.sum(e.c.promptTokens).label("prompt"), func.sum(e.c.completionTokens).label("completion"),
            func.sum(e.c.totalTokens).label("tokens"), func.sum(e.c.cost).label("cost"), func.avg(took).label("avg_ms")]


@dataset("agents", "Agents")
def agents(ctx: Ctx) -> Result:
    need(ctx, "agent", what="agents")
    S, a = ctx.S, ctx.S.agent
    found = read(ctx, select(*pick(a, "id", "name", "projectId", "scope", "activeVersionId", "availableInMCP", "isArchived",
                                   "createdAt", "updatedAt")), "agents")
    uses_wf = count_by(read(ctx, select(S.awf.c.agentId), "agent dependencies", optional=True) if S.has("awf") else None,
                       "agentId")
    uses_cred = count_by(read(ctx, select(S.acred.c.agentId), "agent dependencies", optional=True) if S.has("acred") else None,
                         "agentId")
    stats, note = {}, None
    if ctx.SS.has("aexec") and ctx.SS.has("athread"):
        e, th = ctx.SS.aexec, ctx.SS.athread
        got = _runs(ctx, select(th.c.agentId, func.count(func.distinct(e.c.threadId)).label("threads"),
                                func.max(e.c.createdAt).label("last_run"), *_measures(ctx))
                    .where(*_conds(ctx)).group_by(th.c.agentId), optional=True)
        if got is None:
            note = "Run counters are not available: the database login cannot read the agent run tables."
        stats = {str(r["agentId"]): r for r in got or ()}
    rows = []
    for r in found:
        aid, pid = str(r["id"]), str(r.get("projectId") or "")
        if ctx.f.project_id and pid != ctx.f.project_id:
            continue
        s = stats.pop(aid, {})
        state = "archived" if r.get("isArchived") else "published" if r.get("activeVersionId") else "draft"
        rows.append({"agent_id": aid, "name": r["name"], "project": project_label(ctx, pid) or "(instance-wide)",
                     "project_id": pid, "state": state, "mcp": r.get("availableInMCP"),
                     "workflows": uses_wf.get(aid, 0), "credentials": uses_cred.get(aid, 0),
                     "created": r.get("createdAt"), "updated": r.get("updatedAt"), **_run_cols(s)})
    for aid, s in stats.items():  # runs of an agent that has since been deleted
        rows.append({"agent_id": aid, "name": "(deleted agent)", "project": None, "project_id": "", "state": "deleted",
                     "mcp": None, "workflows": 0, "credentials": 0, "created": None, "updated": None, **_run_cols(s)})
    rows.sort(key=lambda r: (-(r["runs"] or 0), r["name"] or ""))
    cols = [Col("name", "Agent", sens="text"), Col("project", "Project", link="/projects/{project_id}"), Col("state", "State"),
            Col("mcp", "Available in MCP", "bool"), Col("workflows", "Workflows used", "int"),
            Col("credentials", "Credentials used", "int"), Col("threads", "Conversations", "int"), Col("runs", "Runs", "int"),
            Col("failed", "Failed", "int"), Col("error_rate", "Error rate", "pct"), Col("tokens", "Tokens", "int"),
            Col("cost", "Cost", "num"), Col("avg_ms", "Avg duration", "ms"), Col("last_run", "Last run", "datetime"),
            Col("created", "Created", "datetime"), Col("updated", "Updated", "datetime")]
    return Result(cols, rows, {"note": note} if note else {})


def _run_cols(s: dict) -> dict:
    runs = s.get("runs") or 0
    return {"threads": s.get("threads") or 0, "runs": runs, "failed": s.get("failed") or 0,
            "error_rate": rate(s.get("failed") or 0, runs), "tokens": int(s.get("tokens") or 0),
            "cost": fnum(s.get("cost")) or 0.0, "avg_ms": fnum(s.get("avg_ms")), "last_run": s.get("last_run")}


def _need_runs(ctx: Ctx) -> None:
    need(ctx, "aexec", "athread", what="agent runs", source=True)


def _totals(ctx: Ctx, start, end) -> dict:
    e, th, dia = ctx.SS.aexec, ctx.SS.athread, ctx.sdia
    took = dia.ms(e.c.startedAt, e.c.stoppedAt)
    r = _runs(ctx, select(*_measures(ctx), func.count(func.distinct(e.c.threadId)).label("threads"),
                          func.count(func.distinct(th.c.agentId)).label("agents"), dia.pct(took, 0.95).label("p95_ms"))
              .where(*_conds(ctx, start, end)))[0]
    runs = r["runs"] or 0
    return {"runs": runs, "success_rate": rate(r["success"] or 0, runs), "failed": r["failed"] or 0,
            "error_rate": rate(r["failed"] or 0, runs), "agents": r["agents"] or 0, "threads": r["threads"] or 0,
            "tokens": r["tokens"] or 0, "cost": r["cost"] or 0.0, "avg_ms": r["avg_ms"], "p95_ms": r["p95_ms"]}


@dataset("agent_kpis", "Agent key metrics")
def agent_kpis(ctx: Ctx) -> Result:
    _need_runs(ctx)
    cur = _totals(ctx, ctx.f.start, ctx.f.end)
    prev = _totals(ctx, ctx.f.start - ctx.f.span, ctx.f.start)
    spec = [("runs", "Agent runs", "int", None), ("success_rate", "Success rate", "pct", "up"),
            ("failed", "Failed runs", "int", "down"), ("error_rate", "Error rate", "pct", "down"),
            ("agents", "Agents that ran", "int", None), ("threads", "Conversations", "int", None),
            ("tokens", "Tokens", "int", None), ("cost", "Cost", "num", "down"),
            ("avg_ms", "Average duration", "ms", "down"), ("p95_ms", "p95 duration", "ms", "down")]
    rows = [{"key": k, "label": label, "value": fnum(cur[k]), "prev": fnum(prev[k]), "type": t, "better": better}
            for k, label, t, better in spec]
    cols = [Col("label", "Metric"), Col("value", "Value", "num"), Col("prev", "Previous period", "num"), Col("type", "Unit")]
    return Result(cols, rows, {"note": "Cost is the amount n8n recorded per run, in the currency of the model provider's "
                                       "price list (US dollars)."})


@dataset("agent_timeline", "Agent runs over time")
def agent_timeline(ctx: Ctx) -> Result:
    _need_runs(ctx)
    e, dia = ctx.SS.aexec, ctx.sdia
    grain = ctx.f.resolved_grain()
    b = dia.bucket(e.c.createdAt, grain).label("b")
    got = {dia.bucket_key(r["b"], grain): r for r in _runs(ctx, select(b, *_measures(ctx)).where(*_conds(ctx)).group_by(b))}
    rows = []
    for key in bucket_keys(ctx.f, grain, dia.tz):
        r = got.get(key, {})
        runs, ok, bad = r.get("runs") or 0, r.get("success") or 0, r.get("failed") or 0
        rows.append({"bucket": key, "runs": runs, "success": ok, "failed": bad, "other": runs - ok - bad,
                     "error_rate": rate(bad, runs), "tokens": int(r.get("tokens") or 0), "cost": fnum(r.get("cost")) or 0.0,
                     "avg_ms": fnum(r.get("avg_ms"))})
    cols = [Col("bucket", "Time"), Col("runs", "Runs", "int"), Col("success", "Succeeded", "int"), Col("failed", "Failed", "int"),
            Col("other", "Other", "int"), Col("error_rate", "Error rate", "pct"), Col("tokens", "Tokens", "int"),
            Col("cost", "Cost", "num"), Col("avg_ms", "Avg duration", "ms")]
    return Result(cols, rows, {"grain": grain})


@dataset("agent_models", "Agent runs by model")
def agent_models(ctx: Ctx) -> Result:
    _need_runs(ctx)
    e = ctx.SS.aexec
    got = _runs(ctx, select(e.c.model, *_measures(ctx)).where(*_conds(ctx)).group_by(e.c.model))
    whole = sum(r["runs"] for r in got)
    rows = [{"model": r["model"] or "(not recorded)", "runs": r["runs"], "share": rate(r["runs"], whole),
             "failed": r["failed"] or 0, "error_rate": rate(r["failed"] or 0, r["runs"]),
             "prompt": int(r["prompt"] or 0), "completion": int(r["completion"] or 0), "tokens": int(r["tokens"] or 0),
             "cost": fnum(r["cost"]) or 0.0, "avg_ms": fnum(r["avg_ms"])} for r in got]
    rows.sort(key=lambda r: -r["runs"])
    cols = [Col("model", "Model"), Col("runs", "Runs", "int"), Col("share", "Share of runs", "pct"),
            Col("failed", "Failed", "int"), Col("error_rate", "Error rate", "pct"), Col("prompt", "Prompt tokens", "int"),
            Col("completion", "Completion tokens", "int"), Col("tokens", "Tokens", "int"), Col("cost", "Cost", "num"),
            Col("avg_ms", "Avg duration", "ms")]
    return Result(cols, rows)


@dataset("agent_status", "Agent runs by state")
def agent_status(ctx: Ctx) -> Result:
    _need_runs(ctx)
    e = ctx.SS.aexec
    got = _runs(ctx, select(e.c.status, func.count().label("runs")).where(*_conds(ctx)).group_by(e.c.status))
    whole = sum(r["runs"] for r in got)
    rows = sorted(({"status": r["status"], "runs": r["runs"], "share": rate(r["runs"], whole)} for r in got),
                  key=lambda r: -r["runs"])
    return Result([Col("status", "State"), Col("runs", "Runs", "int"), Col("share", "Share", "pct")], rows)
