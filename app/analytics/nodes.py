"""Node-level analytics read from stored execution data: where the time goes, which nodes fail, token usage.

Execution payloads are large, so these analyses read a bounded sample — the newest executions of each
workflow in the filter — and say so. Only timings, statuses and token counters are extracted.
"""
from __future__ import annotations

from collections import defaultdict

from sqlalchemy import func, select

from ..n8ndata import node_stats, short_type
from .base import Col, Ctx, Result, dataset, rate
from .workflows import _per_workflow

WF = Col("workflow", "Workflow", sens="wfname", link="/workflows/{workflow_id}")


def _percentile(values: list[float], p: float) -> float:
    values = sorted(values)
    pos = (len(values) - 1) * p
    lo = int(pos)
    hi = min(lo + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (pos - lo)


def node_samples(ctx: Ctx) -> tuple[list[tuple[str, list[dict]]], dict]:
    """[(workflow id, per-node stats of one execution)] for the sampled executions, plus what was sampled."""
    memo = getattr(ctx, "_node_samples", None)
    if memo is not None:
        return memo
    ex, s = ctx.S.ex, ctx.settings
    rn = func.row_number().over(partition_by=ex.c.workflowId, order_by=ex.c.startedAt.desc()).label("rn")
    inner = select(ex.c.id, ex.c.workflowId, rn).where(*ctx.conds(), ex.c.stoppedAt.isnot(None)).subquery()
    picked = ctx.conn.execute(select(inner.c.id, inner.c.workflowId).where(inner.c.rn <= s.node_sample_per_workflow)
                              .order_by(inner.c.rn, inner.c.id.desc()).limit(s.node_sample_limit)).all()
    cache = ctx.state.node_cache
    parsed: dict[int, list[dict]] = {}
    missing = []
    for eid, _ in picked:
        hit = cache.get(eid)
        if hit is None:
            missing.append(eid)
        else:
            parsed[eid] = hit
    if missing and ctx.SS.has("exd"):
        exd = ctx.SS.exd
        size = func.pg_column_size(exd.c.data) if ctx.sdia.pg else func.length(exd.c.data)
        for i in range(0, len(missing), 40):
            stmt = select(exd.c.executionId, exd.c.data).where(exd.c.executionId.in_(missing[i:i + 40]),
                                                               size <= s.error_payload_max_bytes)
            for eid, raw in ctx.src.execute(stmt):
                parsed[eid] = node_stats(raw)
    for eid in missing:
        cache.put(eid, parsed.setdefault(eid, []))  # an empty list also remembers "no stored data"
    samples = [(str(wid), parsed[eid]) for eid, wid in picked if parsed[eid]]
    info = {"sampled": len(samples), "picked": len(picked),
            "note": f"Sampled: the newest {s.node_sample_per_workflow} executions per workflow "
                    f"({len(samples)} with stored data, of {len(picked)} read). Not an exact total."}
    ctx._node_samples = (samples, info)
    return ctx._node_samples


def _types(ctx: Ctx, wid: str) -> dict[str, str]:
    w = ctx.inventory().get(wid)
    return {n["name"]: short_type(n["type"]) for n in w["nodes"]} if w else {}


@dataset("node_perf", "Node bottlenecks")
def node_perf(ctx: Ctx) -> Result:
    """Per node: how long it takes, how much of its workflow's time it uses and how often it fails."""
    samples, info = node_samples(ctx)
    agg: dict[tuple[str, str], dict] = {}
    wf_time: dict[str, float] = defaultdict(float)
    for wid, nodes in samples:
        for n in nodes:
            a = agg.setdefault((wid, n["node"]), {"ms": [], "runs": 0, "failed": 0})
            a["ms"].append(n["ms"])
            a["runs"] += n["runs"]
            a["failed"] += int(n["failed"] > 0)
            wf_time[wid] += n["ms"]
    red = ctx.state.redactor
    rows = []
    for (wid, node), a in agg.items():
        seen = len(a["ms"])
        name = ctx.wf_name(wid)
        rows.append({
            "workflow_id": wid, "workflow": name, "node": node, "type": _types(ctx, wid).get(node),
            "label": f"{node} · {red.wfname(name)}",
            "executions": seen, "runs": a["runs"], "avg_ms": sum(a["ms"]) / seen, "p95_ms": _percentile(a["ms"], 0.95),
            "max_ms": max(a["ms"]), "time_share": rate(sum(a["ms"]), wf_time[wid]),
            "failed": a["failed"], "error_rate": rate(a["failed"], seen),
        })
    rows.sort(key=lambda r: -r["p95_ms"])
    cols = [Col("node", "Node", sens="text"), Col("type", "Type"), WF, Col("executions", "Sampled executions", "int"),
            Col("avg_ms", "Avg per execution", "ms"), Col("p95_ms", "p95", "ms"), Col("max_ms", "Max", "ms"),
            Col("time_share", "Share of workflow time", "pct"), Col("failed", "Failed in", "int"),
            Col("error_rate", "Error rate", "pct"), Col("runs", "Node runs", "int"),
            Col("label", "Node · workflow", sens="text")]
    return Result(cols, rows, info)


@dataset("ai_usage", "AI token usage")
def ai_usage(ctx: Ctx) -> Result:
    """Tokens that n8n recorded for AI model nodes. Counts only — prompts and completions are not read."""
    samples, info = node_samples(ctx)
    agg: dict[tuple[str, str], dict] = {}
    sampled: dict[str, int] = defaultdict(int)
    for wid, nodes in samples:
        sampled[wid] += 1
        for n in nodes:
            if not n["calls"]:
                continue
            a = agg.setdefault((wid, n["node"]), {"executions": 0, "calls": 0, "prompt": 0.0, "completion": 0.0, "tokens": 0.0})
            a["executions"] += 1
            for k in ("calls", "prompt", "completion", "tokens"):
                a[k] += n[k]
    totals = _per_workflow(ctx) if agg else {}
    red = ctx.state.redactor
    rows = []
    for (wid, node), a in agg.items():
        per_exec = a["tokens"] / sampled[wid]  # averaged over every sampled run of the workflow, with or without a call
        name = ctx.wf_name(wid)
        rows.append({
            "workflow_id": wid, "workflow": name, "node": node, "type": _types(ctx, wid).get(node),
            "label": f"{node} · {red.wfname(name)}",
            "executions": a["executions"], "calls": int(a["calls"]), "prompt": a["prompt"], "completion": a["completion"],
            "tokens": a["tokens"], "per_execution": per_exec,
            "estimate": per_exec * totals.get(wid, {}).get("total", 0),
        })
    rows.sort(key=lambda r: -r["estimate"])
    cols = [Col("node", "Model node", sens="text"), Col("type", "Type"), WF,
            Col("executions", "Sampled executions with calls", "int"), Col("calls", "Model calls", "int"),
            Col("prompt", "Prompt tokens", "int"), Col("completion", "Completion tokens", "int"),
            Col("tokens", "Total tokens (sample)", "int"), Col("per_execution", "Tokens per execution", "num"),
            Col("estimate", "Estimated tokens in range", "int"), Col("label", "Node · workflow", sens="text")]
    info = dict(info)
    info["note"] += " The estimate multiplies tokens per sampled execution by the executions in the range."
    return Result(cols, rows, info)
