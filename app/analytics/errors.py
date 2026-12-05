"""Error intelligence: failures grouped by what broke (fingerprint), by category, node and workflow."""
from __future__ import annotations

from collections import defaultdict

from sqlalchemy import func, select

from ..n8ndata import short_type, summarize_error
from .base import Col, Ctx, Result, bucket_keys, bucket_of, dataset, failed_c, rate

_KEEP = ("message", "error_name", "http_code", "node_name", "node_type", "category", "fingerprint")


def parse_errors(ctx: Ctx, ids_status: list[tuple[int, str]]) -> dict[int, dict]:
    """Error summaries for the given executions, read from execution_data (cached; payloads are immutable)."""
    cache = ctx.state.error_cache
    out: dict[int, dict] = {}
    missing: list[int] = []
    status_of = dict(ids_status)
    for eid, _ in ids_status:
        hit = cache.get(eid)
        if hit is not None:
            out[eid] = hit
        else:
            missing.append(eid)
    if missing and ctx.SS.has("exd"):
        exd = ctx.SS.exd
        size = func.pg_column_size(exd.c.data) if ctx.sdia.pg else func.length(exd.c.data)
        for i in range(0, len(missing), 40):
            chunk = missing[i:i + 40]
            stmt = select(exd.c.executionId, exd.c.data).where(
                exd.c.executionId.in_(chunk), size <= ctx.settings.error_payload_max_bytes)
            for eid, raw in ctx.src.execute(stmt):
                info = summarize_error(raw, status_of.get(eid))
                out[eid] = {k: info[k] for k in _KEEP}
    for eid in missing:
        if eid not in out:
            info = summarize_error(None, status_of.get(eid))
            out[eid] = {k: info[k] for k in _KEEP}
        cache.put(eid, out[eid])
    return out


def error_records(ctx: Ctx, previous: bool = False) -> tuple[list[dict], int]:
    """Most recent failed executions in the filter (bounded by NI_ERROR_SAMPLE_LIMIT) + total failure count.

    ``previous=True`` reads the period of equal length just before the selected range instead.
    """
    memo = ctx.__dict__.setdefault("_error_records", {})
    if previous in memo:
        return memo[previous]
    S, ex = ctx.S, ctx.S.ex
    window = {"start": ctx.f.start - ctx.f.span, "end": ctx.f.start} if previous else {}
    conds = ctx.conds(status=False, **window) + [failed_c(ex)]
    total = ctx.conn.execute(select(func.count()).select_from(ex).where(*conds)).scalar_one()
    limit = ctx.settings.error_sample_limit
    cols = [ex.c.id, ex.c.workflowId, ex.c.startedAt, ex.c.mode, ex.c.status]
    if S.has("ex.retrySuccessId"):
        cols.append(ex.c.retrySuccessId)
    base = list(ctx.conn.execute(select(*cols).where(*conds).order_by(ex.c.startedAt.desc()).limit(limit)).mappings())
    if S.has("err"):
        err = S.err
        ids = [r["id"] for r in base]
        parsed = {}
        for i in range(0, len(ids), 500):
            for r in ctx.conn.execute(select(err).where(err.c.executionId.in_(ids[i:i + 500]))).mappings():
                parsed[r["executionId"]] = {k: r[k] for k in _KEEP}
        for r in base:  # not extracted by the ETL yet
            if r["id"] not in parsed:
                info = summarize_error(None, r["status"])
                parsed[r["id"]] = {k: info[k] for k in _KEEP}
    else:
        parsed = parse_errors(ctx, [(r["id"], r["status"]) for r in base])
    records = []
    for r in base:
        p = parsed[r["id"]]
        records.append({
            "id": str(r["id"]), "workflow_id": str(r["workflowId"]), "workflow": ctx.wf_name(r["workflowId"]),
            "started_at": r["startedAt"], "mode": r["mode"], "status": r["status"],
            "recovered": bool(r.get("retrySuccessId")), "message": p["message"], "error_name": p["error_name"],
            "http_code": p["http_code"], "node": p["node_name"], "node_type": short_type(p["node_type"]),
            "category": p["category"], "fingerprint": p["fingerprint"],
        })
    memo[previous] = (records, total)
    return memo[previous]


def _known_before(ctx: Ctx) -> tuple[set[str], bool]:
    """Fingerprints seen in the previous period, and whether that period was read completely."""
    records, total = error_records(ctx, previous=True)
    return {r["fingerprint"] for r in records}, len(records) >= total


def _meta(records, total) -> dict:
    return {"analyzed": len(records), "total_failed": total,
            "note": None if len(records) >= total else
            f"Analysed the most recent {len(records)} of {total} failures (limit: NI_ERROR_SAMPLE_LIMIT)."}


@dataset("error_groups", "Error groups (fingerprint)")
def error_groups(ctx: Ctx) -> Result:
    records, total = error_records(ctx)
    groups: dict[str, dict] = {}
    for r in records:  # newest first
        g = groups.setdefault(r["fingerprint"], {
            "fingerprint": r["fingerprint"], "category": r["category"], "message": r["message"],
            "node_type": r["node_type"], "error_name": r["error_name"], "http_code": r["http_code"], "count": 0,
            "recovered": 0, "_wf": set(), "_nodes": set(), "first_seen": r["started_at"], "last_seen": r["started_at"],
            "sample_id": r["id"]})
        g["count"] += 1
        g["recovered"] += int(r["recovered"])
        g["_wf"].add(r["workflow"])
        if r["node"]:
            g["_nodes"].add(r["node"])
        if r["started_at"] and (g["first_seen"] is None or r["started_at"] < g["first_seen"]):
            g["first_seen"] = r["started_at"]
    before, complete = _known_before(ctx)
    rows = []
    for g in groups.values():
        wf, nodes = sorted(g.pop("_wf")), sorted(g.pop("_nodes"))
        g.update(workflows=len(wf), workflow_names=wf[:8], nodes=nodes[:8], share=rate(g["count"], len(records)),
                 state="recurring" if g["fingerprint"] in before else "new")
        rows.append(g)
    rows.sort(key=lambda g: -g["count"])
    meta = _meta(records, total)
    meta["new_groups"] = sum(1 for g in rows if g["state"] == "new")
    if not complete:
        extra = "“New” is judged against a sample of the previous period, so an old, rare error can be marked new."
        meta["note"] = f"{meta['note']} {extra}" if meta["note"] else extra
    cols = [Col("fingerprint", "Fingerprint", link="/errors?fp={fingerprint}"), Col("state", "Seen before"),
            Col("category", "Category"),
            Col("message", "Sample message", sens="text"), Col("node_type", "Node type"), Col("error_name", "Error class"),
            Col("http_code", "HTTP"), Col("count", "Count", "int"), Col("share", "Share", "pct"),
            Col("workflows", "Workflows", "int"), Col("recovered", "Recovered by retry", "int"),
            Col("first_seen", "First seen", "datetime"), Col("last_seen", "Last seen", "datetime"),
            Col("workflow_names", "Affected workflows", "list", sens="wfname"),
            Col("nodes", "Nodes", "list", sens="text"),
            Col("sample_id", "Sample execution", link="/executions/{sample_id}")]
    return Result(cols, rows, meta)


TREND_GROUPS = 4  # one colour each; everything else is folded into "Other"


@dataset("error_trend", "Error groups over time")
def error_trend(ctx: Ctx) -> Result:
    """Failures per time bucket, split into the largest error groups — shows whether a group is growing or fading."""
    records, total = error_records(ctx)
    grain = ctx.f.resolved_grain()
    count: dict[str, int] = defaultdict(int)
    sample: dict[str, dict] = {}
    for r in records:
        count[r["fingerprint"]] += 1
        sample.setdefault(r["fingerprint"], r)
    top = sorted(count, key=lambda fp: -count[fp])[:TREND_GROUPS]
    before, _ = _known_before(ctx)
    series = []
    for i, fp in enumerate(top):
        s = sample[fp]
        label = " · ".join(x for x in (s["category"], s["node_type"]) if x) or "unknown"
        series.append({"key": f"g{i}", "label": f"{label} ({fp[:6]})" + ("" if fp in before else " · new"), "fingerprint": fp})
    slot = {s["fingerprint"]: s["key"] for s in series}
    has_other = len(count) > len(top)
    if has_other:
        series.append({"key": "other", "label": "Other groups", "fingerprint": None})
    per: dict[str, dict] = defaultdict(lambda: defaultdict(int))
    for r in records:
        key = bucket_of(ctx.dia, r["started_at"], grain)
        per[key][slot.get(r["fingerprint"], "other")] += 1
    keys = bucket_keys(ctx.f, grain, ctx.dia.tz)
    if len(records) < total and per:  # the sample does not reach back to the start of the range
        oldest = min(k for k in per if k)
        keys = [k for k in keys if k >= oldest]
    rows = [{"bucket": k, **{s["key"]: per[k].get(s["key"], 0) for s in series}} for k in keys]
    cols = [Col("bucket", "Time")] + [Col(s["key"], s["label"], "int") for s in series]
    return Result(cols, rows, {**_meta(records, total), "grain": grain, "series": series})


@dataset("error_categories", "Error categories")
def error_categories(ctx: Ctx) -> Result:
    records, total = error_records(ctx)
    count: dict[str, int] = defaultdict(int)
    wfs: dict[str, set] = defaultdict(set)
    for r in records:
        count[r["category"]] += 1
        wfs[r["category"]].add(r["workflow_id"])
    rows = [{"category": c, "count": n, "share": rate(n, len(records)), "workflows": len(wfs[c])}
            for c, n in sorted(count.items(), key=lambda kv: -kv[1])]
    cols = [Col("category", "Category"), Col("count", "Count", "int"), Col("share", "Share", "pct"),
            Col("workflows", "Workflows", "int")]
    return Result(cols, rows, _meta(records, total))


@dataset("error_nodes", "Failing nodes")
def error_nodes(ctx: Ctx) -> Result:
    records, total = error_records(ctx)
    agg: dict[tuple, dict] = {}
    for r in records:
        key = (r["node_type"] or "(unknown)", r["node"] or "(unknown)", r["workflow_id"])
        a = agg.setdefault(key, {"node_type": key[0], "node": key[1], "workflow_id": r["workflow_id"],
                                 "workflow": r["workflow"], "count": 0, "_cats": defaultdict(int),
                                 "last_seen": r["started_at"]})
        a["count"] += 1
        a["_cats"][r["category"]] += 1
    rows = []
    for a in agg.values():
        cats = a.pop("_cats")
        a["top_category"] = max(cats, key=cats.get)
        a["share"] = rate(a["count"], len(records))
        rows.append(a)
    rows.sort(key=lambda a: -a["count"])
    cols = [Col("node", "Node", sens="text"), Col("node_type", "Node type"),
            Col("workflow", "Workflow", sens="wfname", link="/workflows/{workflow_id}"),
            Col("count", "Failures", "int"), Col("share", "Share", "pct"), Col("top_category", "Top category"),
            Col("last_seen", "Last seen", "datetime")]
    return Result(cols, rows, _meta(records, total))


@dataset("error_node_types", "Errors by node type")
def error_node_types(ctx: Ctx) -> Result:
    records, total = error_records(ctx)
    count: dict[str, int] = defaultdict(int)
    wfs: dict[str, set] = defaultdict(set)
    for r in records:
        key = r["node_type"] or "(unknown)"
        count[key] += 1
        wfs[key].add(r["workflow_id"])
    rows = [{"node_type": k, "count": n, "share": rate(n, len(records)), "workflows": len(wfs[k])}
            for k, n in sorted(count.items(), key=lambda kv: -kv[1])]
    cols = [Col("node_type", "Node type"), Col("count", "Failures", "int"), Col("share", "Share", "pct"),
            Col("workflows", "Workflows", "int")]
    return Result(cols, rows, _meta(records, total))


@dataset("error_list", "Recent failures")
def error_list(ctx: Ctx) -> Result:
    records, total = error_records(ctx)
    fp = ctx.args.get("fp", "")
    rows = [dict(r) for r in records if not fp or r["fingerprint"] == fp]
    cols = [Col("id", "Execution", link="/executions/{id}"),
            Col("workflow", "Workflow", sens="wfname", link="/workflows/{workflow_id}"),
            Col("started_at", "Time", "datetime"), Col("mode", "Trigger"), Col("category", "Category"),
            Col("node", "Node", sens="text"), Col("node_type", "Node type"), Col("http_code", "HTTP"),
            Col("message", "Message", sens="text"), Col("recovered", "Recovered by retry", "bool"),
            Col("fingerprint", "Fingerprint")]
    return Result(cols, rows, _meta(records, total))


@dataset("error_workflows", "Failures by workflow")
def error_workflows(ctx: Ctx) -> Result:
    """Exact (not sampled): computed in SQL over every execution in the filter."""
    S, ex = ctx.S, ctx.S.ex
    bad = failed_c(ex)
    cols = [ex.c.workflowId, func.count().label("total"), func.count().filter(bad).label("failed"),
            func.max(ex.c.startedAt).filter(bad).label("last_failure"),
            func.min(ex.c.startedAt).filter(bad).label("first_failure")]
    retries = S.features()["retries"]
    if retries:
        cols.append(func.count().filter(bad & ex.c.retrySuccessId.isnot(None)).label("recovered"))
    stmt = select(*cols).where(*ctx.conds(status=False)).group_by(ex.c.workflowId)
    rows = []
    for r in ctx.conn.execute(stmt).mappings():
        if not r["failed"]:
            continue
        rec = r["recovered"] if retries else 0
        rows.append({"workflow_id": str(r["workflowId"]), "workflow": ctx.wf_name(r["workflowId"]),
                     "failed": r["failed"], "total": r["total"], "error_rate": rate(r["failed"], r["total"]),
                     "recovered": rec, "unrecovered": r["failed"] - rec,
                     "first_failure": r["first_failure"], "last_failure": r["last_failure"]})
    whole = sum(r["failed"] for r in rows)
    for r in rows:
        r["share"] = rate(r["failed"], whole)
    rows.sort(key=lambda r: -r["failed"])
    out = [Col("workflow", "Workflow", sens="wfname", link="/workflows/{workflow_id}"), Col("failed", "Failures", "int"),
           Col("share", "Share of all failures", "pct"), Col("total", "Executions", "int"),
           Col("error_rate", "Error rate", "pct"), Col("recovered", "Recovered by retry", "int"),
           Col("unrecovered", "Unrecovered", "int"), Col("first_failure", "First failure", "datetime"),
           Col("last_failure", "Last failure", "datetime")]
    return Result(out, rows)
