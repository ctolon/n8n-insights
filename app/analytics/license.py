"""Licence tracking: production executions in the current period against the execution limit.

Where the limit comes from (``resolve_plan``): n8n's own execution limit when the instance has one — the
``features.executionLimits`` settings row, per-project limits and n8n's daily usage counters — otherwise the
configured quota (NI_LICENSE_*). The licence certificate itself is not read: it carries no execution quota
(only feature flags and quotas such as users or active workflows) and it holds a management token.

What counts follows n8n's own billing rule: runs started automatically that ended as success, error or
crashed. Manual, sub-workflow, error-workflow and chat runs do not count, nor do cancelled ones. These
datasets look at the licence period, not at the time range of the filter bar.
"""
from __future__ import annotations

import contextlib
import json
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from ..config import csv
from .base import Col, Ctx, Result, dataset, fnum, rate
from .people import project_label

PRODUCTION_COUNTERS = ("production_success", "production_error")  # names n8n uses in workflow_statistics


HISTORY = {"year": 3, "month": 12, "week": 12, "day": 14}  # periods shown, current one included
SOURCES = {"n8n": "Set in n8n", "config": "Configured (license_executions)", "none": "No limit in n8n or in the configuration"}


def resolve_plan(settings, limits: dict) -> dict:
    """Quota and period: n8n's own instance limit when it has one, otherwise what is configured."""
    if settings.license_source != "config" and limits["instance"]:
        return {"quota": limits["instance"], "kind": limits["unit"], "anchor": "", "source": "n8n"}
    if settings.license_source == "n8n":
        return {"quota": 0, "kind": limits["unit"], "anchor": "", "source": "none"}
    quota = max(0, settings.license_executions)
    return {"quota": quota, "kind": settings.license_period, "anchor": settings.license_period_start,
            "source": "config" if quota else "none"}


def _add_period(d: date, kind: str, n: int = 1) -> date:
    if kind in ("day", "week"):
        return d + timedelta(days=n * (7 if kind == "week" else 1))
    months = d.year * 12 + d.month - 1 + n * (12 if kind == "year" else 1)
    return date(months // 12, months % 12 + 1, d.day)


def period_bounds(kind: str, anchor: str, today: date) -> tuple[date, date]:
    """The licence period containing ``today``. It renews on the anchor's day (of the month, or of the year).
    Days and weeks (n8n's limit periods) follow the calendar; a week starts on Monday, as in n8n."""
    if kind in ("day", "week"):
        start = today - timedelta(days=today.weekday() if kind == "week" else 0)
        return start, _add_period(start, kind)
    try:
        a = date.fromisoformat(anchor) if anchor else date(2000, 1, 1)
    except ValueError:
        a = date(2000, 1, 1)
    day = min(a.day, 28)  # a period that starts on the 29th-31st would not exist in every month
    start = date(today.year, a.month if kind == "year" else today.month, day)
    if start > today:
        start = _add_period(start, kind, -1)
    return start, _add_period(start, kind)


def _counts(ex, excluded: list[str]):
    """The condition for an execution that counts: not an excluded mode, and not cancelled."""
    cond = func.coalesce(ex.c.status, "") != "canceled"
    return cond & ex.c.mode.notin_(excluded) if excluded else cond


def _n8n_counter(days: dict, start: date, end: date) -> tuple[int, int] | None:
    """n8n's own (started, blocked) counters over a period; None when n8n is not counting on this instance."""
    if not days:
        return None
    hit = [days[d.isoformat()] for d in _span(start, end) if d.isoformat() in days]
    return sum(a for a, _ in hit), sum(b for _, b in hit)


def _usage(ctx: Ctx) -> dict:
    """Everything the licence datasets share, computed once per request."""
    memo = getattr(ctx, "_license", None)
    if memo is not None:
        return memo
    s, dia, ex = ctx.settings, ctx.dia, ctx.S.ex
    now = datetime.now(UTC)
    today = now.astimezone(dia.tz).date()
    limits = ctx.state.execution_limits()
    plan = resolve_plan(s, limits)
    start, end = period_bounds(plan["kind"], plan["anchor"], today)
    excluded = csv(s.license_excluded_modes)

    def at(d: date) -> datetime:
        return datetime(d.year, d.month, d.day, tzinfo=dia.tz)

    first = _add_period(start, plan["kind"], -(HISTORY[plan["kind"]] - 1))
    b = dia.bucket(ex.c.startedAt, "day").label("b")
    counted = func.count().filter(_counts(ex, excluded))
    stmt = select(b, counted.label("counted"), func.count().label("total")) \
        .where(ex.c.startedAt >= dia.dt(at(first)), ex.c.startedAt < dia.dt(at(end))).group_by(b)
    days = {dia.bucket_key(r["b"], "day"): (r["counted"], r["total"] - r["counted"]) for r in ctx.conn.execute(stmt).mappings()}
    oldest = dia.aware(ctx.state.oldest_execution(ctx.conn))
    ctx._license = {"start": start, "end": end, "today": today, "excluded": excluded, "days": days, "first": first,
                    "quota": plan["quota"], "kind": plan["kind"], "source": plan["source"], "limits": limits, "at": at,
                    "oldest": oldest.astimezone(dia.tz).date() if oldest else None}
    return ctx._license


def _span(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days)]


def _summary(u: dict) -> dict:
    past = [d for d in _span(u["start"], u["end"]) if d <= u["today"]]
    used = sum(u["days"].get(d.isoformat(), (0, 0))[0] for d in past)
    skipped = sum(u["days"].get(d.isoformat(), (0, 0))[1] for d in past)
    recent = past[-8:-1] or past  # the last seven complete days; today is still filling up
    burn = sum(u["days"].get(d.isoformat(), (0, 0))[0] for d in recent) / len(recent)
    left = (u["end"] - u["today"]).days - 1  # whole days after today
    quota = u["quota"]
    runs_out = None
    if quota and burn > 0 and used < quota:
        runs_out = u["today"] + timedelta(days=int((quota - used) / burn) + 1)
    return {"used": used, "skipped": skipped, "burn": burn, "projected": used + burn * max(left, 0), "left": left,
            "runs_out": runs_out, "exhausted": bool(quota and used >= quota),
            "n8n": _n8n_counter(u["limits"]["days"], u["start"], u["end"])}


def _coverage_note(u: dict) -> str | None:
    if u["oldest"] and u["oldest"] > u["start"]:
        return (f"The execution history only reaches back to {u['oldest']}, after this period began ({u['start']}): the "
                "count is a lower bound. n8n prunes old executions; the ETL replica keeps them.")
    return None


@dataset("license_kpis", "Licence usage")
def license_kpis(ctx: Ctx) -> Result:
    u = _usage(ctx)
    m, quota = _summary(u), u["quota"]
    period = f"{u['start']} → {u['end'] - timedelta(days=1)}"
    unset = "Set a limit in n8n or license_executions here"
    n8n = m["n8n"]

    def tile(key, label, value, kind, note):
        return {"key": key, "label": label, "value": fnum(value), "prev": None, "type": kind, "better": None, "note": note}
    if m["exhausted"]:
        reach = "The quota is already used up"
    elif m["runs_out"] and m["runs_out"] < u["end"]:
        reach = f"On {m['runs_out']}, before the period ends"
    else:
        reach = "Not reached in this period at the current pace"
    rows = [
        tile("limit", "Execution limit", quota or None, "int",
             f"{SOURCES[u['source']]}, per {u['kind']}" if quota else SOURCES["none"]),
        tile("used", "Counted executions", m["used"], "int", f"Period {period}"),
        tile("used_pct", "Quota used", rate(m["used"], quota), "pct",
             f"{max(quota - m['used'], 0):,} of {quota:,} left" if quota else unset),
        tile("burn", "Per day", m["burn"], "num", "Average of the last 7 full days"),
        tile("projected", "Projected at period end", m["projected"], "int",
             f"{m['projected'] / quota * 100:.0f}% of the quota" if quota else f"{max(m['left'], 0)} days to go"),
        tile("days_left", "Days until the quota is reached",
             0 if m["exhausted"] else (m["runs_out"] - u["today"]).days if m["runs_out"] else None, "int",
             reach if quota else unset),
        tile("n8n_counted", "Counted by n8n", n8n[0] if n8n else None, "int",
             "n8n's own counter for this period" if n8n else "n8n keeps no usage counter on this instance"),
        tile("blocked", "Blocked by n8n", n8n[1] if n8n else None, "int",
             "Executions n8n refused because a limit was reached" if n8n else f"Not counted here: {m['skipped']:,}"),
    ]
    cols = [Col("label", "Metric"), Col("value", "Value", "num"), Col("type", "Unit"), Col("note", "Detail")]
    return Result(cols, rows, {"period_start": str(u["start"]), "period_end": str(u["end"]), "quota": quota,
                               "source": u["source"], "period": u["kind"]})


@dataset("license_daily", "Licence usage in the current period")
def license_daily(ctx: Ctx) -> Result:
    u = _usage(ctx)
    m, quota = _summary(u), u["quota"]
    span = _span(u["start"], u["end"])
    rows, cum = [], 0
    for i, d in enumerate(span):
        counted, skipped = u["days"].get(d.isoformat(), (0, 0))
        past = d <= u["today"]
        if past:
            cum += counted
        ahead = (d - u["today"]).days
        rows.append({"bucket": d.isoformat(), "counted": counted if past else None, "excluded": skipped if past else None,
                     "cumulative": cum if past else None,
                     "projected": None if ahead < 0 else cum + m["burn"] * ahead,
                     "pace": quota * (i + 1) / len(span) if quota else None, "quota": quota or None})
    cols = [Col("bucket", "Day"), Col("counted", "Counted", "int"), Col("excluded", "Not counted", "int"),
            Col("cumulative", "Used so far", "int"), Col("projected", "Projected", "int"),
            Col("pace", "Even pace to the quota", "int"), Col("quota", "Quota", "int")]
    return Result(cols, rows, {"grain": "day", "note": _coverage_note(u)})


@dataset("license_periods", "Licence usage by period")
def license_periods(ctx: Ctx) -> Result:
    u = _usage(ctx)
    rows = []
    start = u["start"]
    while start >= u["first"]:
        end = _add_period(start, u["kind"])
        counted = sum(u["days"].get(d.isoformat(), (0, 0))[0] for d in _span(start, end))
        skipped = sum(u["days"].get(d.isoformat(), (0, 0))[1] for d in _span(start, end))
        current = start == u["start"]
        complete = bool(u["oldest"]) and u["oldest"] <= start
        if counted or skipped or current:
            rows.append({"period": f"{start} → {end - timedelta(days=1)}", "bucket": start.isoformat(),
                         "state": "in progress" if current else "complete" if complete else "partial history",
                         "counted": counted, "excluded": skipped, "quota": u["quota"] or None,
                         "used_pct": rate(counted, u["quota"]),
                         "over": max(counted - u["quota"], 0) if u["quota"] else None})
        start = _add_period(start, u["kind"], -1)
    rows.reverse()
    cols = [Col("period", "Period"), Col("state", "History"), Col("counted", "Counted executions", "int"),
            Col("excluded", "Not counted", "int"), Col("quota", "Quota", "int"), Col("used_pct", "Quota used", "pct"),
            Col("over", "Over quota", "int")]
    note = "“Partial history” periods started before the oldest execution n8n still holds; their counts are lower bounds."
    return Result(cols, rows, {"note": note if any(r["state"] == "partial history" for r in rows) else None})


def _per_workflow(ctx: Ctx, u: dict, start: date, end: date):
    dia, ex = ctx.dia, ctx.S.ex
    counted = func.count().filter(_counts(ex, u["excluded"]))
    return select(ex.c.workflowId, counted.label("counted"), func.count().label("total")) \
        .where(ex.c.startedAt >= dia.dt(u["at"](start)), ex.c.startedAt < dia.dt(u["at"](end))).group_by(ex.c.workflowId)


def _by_workflow(ctx: Ctx) -> list[dict]:
    memo = getattr(ctx, "_license_wf", None)
    if memo is not None:
        return memo
    u = _usage(ctx)
    S = ctx.S
    stmt = _per_workflow(ctx, u, u["start"], u["end"])
    ever: dict[str, int] = {}
    if S.has("wstat"):
        ws = S.wstat
        root = func.sum(func.coalesce(ws.c.rootCount, ws.c["count"]))
        ever = {str(w): int(n or 0) for w, n in ctx.conn.execute(
            select(ws.c.workflowId, root).where(ws.c.name.in_(PRODUCTION_COUNTERS)).group_by(ws.c.workflowId))}
    inv = ctx.inventory()
    rows = []
    for r in ctx.conn.execute(stmt).mappings():
        wid = str(r["workflowId"])
        w = inv.get(wid)
        rows.append({"workflow_id": wid, "workflow": ctx.wf_name(wid), "project": project_label(ctx, w),
                     "project_id": (w["project_id"] or "") if w else "", "owner": w["owner"] if w else None,
                     "counted": r["counted"], "excluded": r["total"] - r["counted"], "all_time": ever.get(wid)})
    whole = sum(r["counted"] for r in rows)
    for r in rows:
        r["share"] = rate(r["counted"], whole)
    rows.sort(key=lambda r: -r["counted"])
    ctx._license_wf = rows
    return rows


@dataset("license_workflows", "Licence consumption by workflow")
def license_workflows(ctx: Ctx) -> Result:
    rows = [dict(r) for r in _by_workflow(ctx)]
    cols = [Col("workflow", "Workflow", sens="wfname", link="/workflows/{workflow_id}"), Col("project", "Project"),
            Col("owner", "Owner", sens="person"), Col("counted", "Counted executions", "int"),
            Col("share", "Share of the quota use", "pct"), Col("excluded", "Not counted", "int"),
            Col("all_time", "All-time production runs (n8n counter)", "int")]
    return Result(cols, rows, {"note": "The all-time column is n8n's own counter of top-level production runs; it "
                                       "survives execution pruning." if ctx.S.has("wstat") else None})


@dataset("license_projects", "Licence consumption by project")
def license_projects(ctx: Ctx) -> Result:
    per: dict[str, dict] = {}
    for r in _by_workflow(ctx):
        p = per.setdefault(r["project"], {"project": r["project"], "project_id": r["project_id"], "workflows": 0,
                                          "counted": 0, "excluded": 0})
        p["workflows"] += 1
        p["counted"] += r["counted"]
        p["excluded"] += r["excluded"]
    rows = sorted(per.values(), key=lambda p: -p["counted"])
    whole, quota = sum(p["counted"] for p in rows), _usage(ctx)["quota"]
    for p in rows:
        p["share"] = rate(p["counted"], whole)
        p["of_quota"] = rate(p["counted"], quota)
    cols = [Col("project", "Project", link="/workflows?project={project_id}"), Col("workflows", "Workflows", "int"),
            Col("counted", "Counted executions", "int"), Col("share", "Share of the quota use", "pct"),
            Col("of_quota", "Of the whole quota", "pct"), Col("excluded", "Not counted", "int")]
    return Result(cols, rows)


@dataset("license_modes", "What counts towards the licence")
def license_modes(ctx: Ctx) -> Result:
    u = _usage(ctx)
    dia, ex = ctx.dia, ctx.S.ex
    stmt = select(ex.c.mode, func.count().label("n")) \
        .where(ex.c.startedAt >= dia.dt(u["at"](u["start"])), ex.c.startedAt < dia.dt(u["at"](u["end"]))) \
        .group_by(ex.c.mode).order_by(func.count().desc())
    rows = [{"mode": m or "(none)", "executions": n, "counts": m not in u["excluded"]} for m, n in ctx.conn.execute(stmt)]
    whole = sum(r["executions"] for r in rows)
    for r in rows:
        r["share"] = rate(r["executions"], whole)
    cols = [Col("mode", "Execution mode"), Col("executions", "Executions", "int"), Col("share", "Share", "pct"),
            Col("counts", "Counts towards the quota", "bool")]
    return Result(cols, rows, {"note": "Counting rule: every execution whose mode is not in license_excluded_modes "
                                       f"({', '.join(u['excluded']) or 'none'}) and that was not cancelled — n8n's own "
                                       "billing rule. Confirm it with your n8n contract."})


def _project_title(ctx: Ctx, pid: str) -> str:
    people = ctx.directory()
    p = people["projects"].get(pid)
    if not p:
        return f"project {pid[:8]}"
    if p["type"] != "personal":
        return p["name"]
    owner = people["users"].get(people["owner_of"].get(pid) or "")
    return "Personal · " + ctx.person(owner["name"]) if owner else "Personal space"


@dataset("license_limits", "Execution limits")
def license_limits(ctx: Ctx) -> Result:
    """The limit that applies to the instance and the limits n8n holds per project, each with its usage."""
    u = _usage(ctx)
    lim, m = u["limits"], _summary(u)
    rows = []

    def row(scope, pid, source, start, end, limit, used, n8n):
        rows.append({"scope": scope, "project_id": pid, "source": source, "period": f"{start} → {end - timedelta(days=1)}",
                     "limit": limit, "used": used, "used_pct": rate(used, limit), "left": max(limit - used, 0),
                     "n8n_counted": n8n[0] if n8n else None, "blocked": n8n[1] if n8n else None})
    if u["quota"]:
        row("Whole instance", "", "n8n instance limit" if u["source"] == "n8n" else "Configured quota",
            u["start"], u["end"], u["quota"], m["used"], m["n8n"])
    if lim["projects"]:
        # project limits always run on n8n's own period, which need not be the licence period
        start, end = period_bounds(lim["unit"], "", u["today"])
        inv, per = ctx.inventory(), {}
        for wid, counted, _total in ctx.conn.execute(_per_workflow(ctx, u, start, end)):
            w = inv.get(str(wid))
            if w and w["project_id"]:
                per[w["project_id"]] = per.get(w["project_id"], 0) + counted
        for pid, limit in sorted(lim["projects"].items(), key=lambda kv: -rate(per.get(kv[0], 0), kv[1])):
            row(_project_title(ctx, pid), pid, "n8n project limit", start, end, limit, per.get(pid, 0),
                _n8n_counter(lim["project_days"].get(pid) or ({} if not lim["days"] else {"-": (0, 0)}), start, end))
    cols = [Col("scope", "Applies to", link="/projects/{project_id}"), Col("source", "Limit from"), Col("period", "Period"),
            Col("limit", "Limit", "int"), Col("used", "Counted here", "int"), Col("used_pct", "Used", "pct"),
            Col("left", "Left", "int"), Col("n8n_counted", "Counted by n8n", "int"), Col("blocked", "Blocked by n8n", "int")]
    notes = []
    if not lim["configured"] and not lim["projects"]:
        notes.append("No execution limits were found in n8n: this n8n version has none, none are set, or the database "
                     "login may not read them.")
    elif lim["default_project"]:
        notes.append(f"n8n gives new team projects a default limit of {lim['default_project']:,} per {lim['unit']}.")
    if lim["days"]:
        notes.append("n8n counts by UTC day and at the start of a run; “Counted here” uses the configured time zone "
                     "and the executions n8n still holds, so the two can differ slightly.")
    return Result(cols, rows, {"note": " ".join(notes) or None})


FIELDS = {"periodUnit": "Period", "instanceMaxExecutions": "Instance limit",
          "defaultProjectMaxExecutions": "Default project limit", "projectMaxExecutions": "Project limit"}


@dataset("license_limit_changes", "Changes to the execution limits")
def license_limit_changes(ctx: Ctx) -> Result:
    """n8n's audit trail of limit changes, with the person who made each change (masked like every other name)."""
    cols = [Col("at", "Changed", "datetime"), Col("field", "Setting"), Col("scope", "Applies to", link="/projects/{project_id}"),
            Col("old", "From"), Col("new", "To"), Col("by", "Changed by", sens="person", link="/users/{user_id}")]
    if not ctx.S.has("laudit"):
        return Result(cols, [], {"note": "This n8n version keeps no audit trail of execution limits."})
    t, users = ctx.S.laudit, ctx.directory()["users"]

    def shown(v):
        if isinstance(v, str):
            with contextlib.suppress(ValueError):
                v = json.loads(v)
        return "none" if v is None else f"{v:,}" if isinstance(v, int) and not isinstance(v, bool) else str(v)
    try:
        with ctx.state.engine.connect() as conn:  # its own connection: a restricted login may not read it
            found = list(conn.execute(select(t.c.createdAt, t.c.field, t.c.projectId, t.c.oldValue, t.c.newValue, t.c.updatedBy)
                                      .order_by(t.c.createdAt.desc()).limit(200)))
    except SQLAlchemyError:
        return Result(cols, [], {"note": "The database login may not read n8n's limit audit trail."})
    rows = []
    for at, field, pid, old, new, by in found:
        who = users.get(str(by)) if by else None
        rows.append({"at": ctx.dia.aware(at), "field": FIELDS.get(field, field), "project_id": str(pid) if pid else "",
                     "scope": _project_title(ctx, str(pid)) if pid else "Whole instance", "old": shown(old), "new": shown(new),
                     "by": who["name"] if who else None, "user_id": str(by) if who else ""})
    return Result(cols, rows)
