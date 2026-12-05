from __future__ import annotations

from sqlalchemy import func, select

from .base import Col, Ctx, Result, dataset


@dataset("system", "System status")
def system(ctx: Ctx) -> Result:
    S, ex, st = ctx.S, ctx.S.ex, ctx.state
    rows = []

    def add(group, key, value):
        rows.append({"group": group, "key": key, "value": "" if value is None else str(value)})

    add("Source", "Analytics source",
        "ETL replica" if ctx.settings.use_replica else "n8n database, direct (read-only)")
    add("Source", "Database", st.source_engine.dialect.name)
    n8n = st.n8n_version()
    if n8n["version"]:
        add("Source", "n8n version", n8n["version"])
        add("Source", "n8n on this version since", ctx.dia.local(n8n["since"]))
    else:  # n8n records its version from 2.x on; before that only the schema level is known
        add("Source", "n8n version", "not recorded by this n8n")
        add("Source", "n8n schema level (last migration)", n8n["migration"] or "unknown")
    add("Source", "Time zone", ctx.settings.timezone)
    lo, hi, n = ctx.conn.execute(select(func.min(ex.c.startedAt), func.max(ex.c.startedAt), func.count())).one()
    add("Data", "Executions", n)
    add("Data", "Oldest execution", ctx.dia.local(lo))
    add("Data", "Newest execution", ctx.dia.local(hi))
    add("Data", "Workflows", len(ctx.inventory()))
    for name, ok in S.features().items():
        add("Schema capabilities", name, "yes" if ok else "no")
    red = st.redactor
    add("Privacy", "Redaction", "on" if red.enabled else "OFF")
    add("Privacy", "Workflow names", "pseudonym" if red.workflow_names else "visible")
    add("Privacy", "IP addresses", "hidden" if red.redact_ips else "visible")
    add("Privacy", "Payload preview", "on (redacted)" if ctx.settings.show_payload_preview else "off")
    add("Privacy", "SQL viewer", "on" if ctx.settings.show_sql else "off")
    add("Authentication", "Mode", ctx.settings.auth_mode)
    add("Authentication", "Data API", "on (/api/v1, bearer token)" if ctx.settings.api_enabled else "off")
    add("ETL", "Enabled", "yes" if ctx.settings.etl_enabled else "no")
    if st.etl is not None:
        for k, v in st.etl.status().items():
            add("ETL", k, v)
    return Result([Col("group", "Section"), Col("key", "Key"), Col("value", "Value")], rows)
