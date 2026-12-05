from __future__ import annotations

from sqlalchemy import func, select

from ..n8ndata import short_type, summarize_error, trace
from .base import Col, Ctx, Result, dataset

SORTS = {"started": "startedAt", "id": "id", "stopped": "stoppedAt"}


@dataset("executions", "Executions")
def executions(ctx: Ctx) -> Result:
    S, dia, ex = ctx.S, ctx.dia, ctx.S.ex
    d = dia.ms(ex.c.startedAt, ex.c.stoppedAt)
    conds = ctx.conds()
    if ctx.export:
        page, size = 1, ctx.settings.export_max_rows
    else:
        page, size = ctx.arg_int("page", 1, 1, 10**6), ctx.arg_int("size", 50, 1, 200)
    sort, direction = ctx.args.get("sort", "started"), ctx.args.get("dir", "desc")
    order = d if sort == "duration" else ex.c[SORTS.get(sort, "startedAt")]
    order = order.asc().nulls_last() if direction == "asc" else order.desc().nulls_last()
    total = ctx.conn.execute(select(func.count()).select_from(ex).where(*conds)).scalar_one()
    cols = [ex.c.id, ex.c.workflowId, ex.c.status, ex.c.mode, ex.c.startedAt, ex.c.stoppedAt, d.label("duration_ms")]
    has_created = S.has("ex.createdAt")
    if has_created:
        cols.append(dia.ms(ex.c.createdAt, ex.c.startedAt).label("queue_ms"))
    for opt in ("retryOf", "retrySuccessId", "workflowVersionId"):
        if opt in ex.c:
            cols.append(ex.c[opt])
    stmt = select(*cols).where(*conds).order_by(order, ex.c.id.desc()).limit(size).offset((page - 1) * size)
    rows, inv = [], ctx.inventory()
    for r in ctx.conn.execute(stmt).mappings():
        w = inv.get(str(r["workflowId"]))
        rows.append({
            "id": str(r["id"]), "workflow_id": str(r["workflowId"]), "workflow": ctx.wf_name(r["workflowId"]),
            "project": ctx.project_name(w) if w else None, "project_id": (w["project_id"] or "") if w else "",
            "owner": w["owner"] if w else None, "owner_id": (w["owner_id"] or "") if w else "",
            "status": r["status"], "mode": r["mode"], "started_at": r["startedAt"], "stopped_at": r["stoppedAt"],
            "duration_ms": float(r["duration_ms"]) if r["duration_ms"] is not None else None,
            "queue_ms": float(r["queue_ms"]) if has_created and r["queue_ms"] is not None else None,
            "retry_of": r.get("retryOf"), "retry_success_id": r.get("retrySuccessId"),
            "version": (r.get("workflowVersionId") or "")[:8] or None,
        })
    out = [Col("id", "Execution", link="/executions/{id}"),
           Col("workflow", "Workflow", sens="wfname", link="/workflows/{workflow_id}"),
           Col("project", "Project", link="/projects/{project_id}"),
           Col("owner", "Owner", sens="person", link=ctx.user_link("owner_id")),
           Col("status", "Status"), Col("mode", "Trigger"), Col("started_at", "Started", "datetime"),
           Col("stopped_at", "Stopped", "datetime"), Col("duration_ms", "Duration", "ms"),
           Col("queue_ms", "Queue wait", "ms"), Col("retry_of", "Retry of"),
           Col("retry_success_id", "Successful retry"), Col("version", "Version")]
    return Result(out, rows, {"paged": True, "total": total, "page": page, "size": size,
                              "sort": sort, "dir": direction, "sortable": ["started", "id", "stopped", "duration"],
                              "sort_keys": {"started_at": "started", "id": "id", "stopped_at": "stopped",
                                            "duration_ms": "duration"}})


def _payload(ctx: Ctx, execution_id: int):
    SS = ctx.SS
    if not SS.has("exd"):
        return None
    exd = SS.exd
    size = func.pg_column_size(exd.c.data) if ctx.sdia.pg else func.length(exd.c.data)
    row = ctx.src.execute(select(exd.c.data).where(exd.c.executionId == execution_id,
                                                   size <= ctx.settings.error_payload_max_bytes)).first()
    return row[0] if row else None


def execution_info(ctx: Ctx, execution_id: int) -> dict | None:
    """Header data for the execution page (entity row + error summary). Free text is redacted here."""
    S, dia, ex = ctx.S, ctx.dia, ctx.S.ex
    row = ctx.conn.execute(select(ex).where(ex.c.id == execution_id)).mappings().first()
    if row is None:
        return None
    red = ctx.state.redactor
    clean = red.text
    info = {k: row.get(k) for k in ("id", "workflowId", "status", "mode", "retryOf", "retrySuccessId",
                                    "workflowVersionId", "storedAt", "jsonSizeBytes", "binaryDataSizeBytes")}
    for k in ("startedAt", "stoppedAt", "createdAt", "waitTill", "deletedAt"):
        info[k] = dia.local(row.get(k))
    start, stop, created = dia.aware(row.get("startedAt")), dia.aware(row.get("stoppedAt")), dia.aware(row.get("createdAt"))
    info["duration_ms"] = (stop - start).total_seconds() * 1000 if start and stop else None
    info["queue_ms"] = (start - created).total_seconds() * 1000 if start and created else None
    name = ctx.wf_name(row["workflowId"])
    info["workflow"] = red.wfname(name)
    raw = _payload(ctx, execution_id)
    info["has_payload"] = raw is not None
    err = summarize_error(raw, row.get("status")) if raw else None
    if err and (err["message"] or err["node_name"]):
        info["error"] = {"message": clean(err["message"]), "description": clean(err["description"]),
                         "name": err["error_name"], "http_code": err["http_code"], "node": clean(err["node_name"]),
                         "node_type": short_type(err["node_type"]), "category": err["category"],
                         "fingerprint": err["fingerprint"],
                         "stack": clean(err["stack"])}
    if S.has("meta"):
        m = S.meta
        info["metadata"] = [{"key": k, "value": clean(v)} for k, v in ctx.conn.execute(
            select(m.c.key, m.c.value).where(m.c.executionId == execution_id).limit(100))]
    return info


@dataset("execution_trace", "Execution trace (per node)")
def execution_trace(ctx: Ctx) -> Result:
    try:
        execution_id = int(ctx.args.get("id", ""))
    except ValueError:
        return Result([], [])
    ex = ctx.S.ex
    row = ctx.conn.execute(select(ex.c.workflowId).where(ex.c.id == execution_id)).first()
    preview = bool(ctx.settings.show_payload_preview)
    t = trace(_payload(ctx, execution_id), with_preview=preview) if row else {"nodes": []}
    types = {}
    w = ctx.inventory().get(str(row[0])) if row else None
    if w:
        types = {n["name"]: short_type(n["type"]) for n in w["nodes"]}
    first = min((n["start_ms"] for n in t["nodes"] if n["start_ms"] is not None), default=None)
    rows = []
    for i, n in enumerate(t["nodes"], 1):
        rows.append({"order": i, "node": n["node"], "type": types.get(n["node"]), "run": n["run"],
                     "offset_ms": (n["start_ms"] - first) if first is not None and n["start_ms"] is not None else None,
                     "duration_ms": n["duration_ms"], "status": n["status"], "items": n["items"], "error": n["error"],
                     "sample": n["sample"]})
    cols = [Col("order", "#", "int"), Col("node", "Node", sens="text"), Col("type", "Type"), Col("run", "Run", "int"),
            Col("offset_ms", "Start offset", "ms"), Col("duration_ms", "Duration", "ms"), Col("status", "Status"),
            Col("items", "Output items", "int"), Col("error", "Failures", sens="text")]
    if preview:
        cols.append(Col("sample", "First item (redacted preview)", "json", sens="json"))
    else:
        for r in rows:
            r.pop("sample", None)
    return Result(cols, rows)
