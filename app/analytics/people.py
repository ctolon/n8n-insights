"""Who owns what: breakdowns by project and by owner, n8n users and their activity.

n8n does not record which user started an execution, so "user" here always means ownership (the personal
project a workflow lives in), project membership, and authorship of saved versions.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime

from sqlalchemy import func, select

from .base import Col, Ctx, Result, Unavailable, bucket_keys, dataset, failed_c, rate
from .workflows import _matches_workflow_filters, _per_workflow

NO_PROJECT = "(no project)"
INACTIVE_DAYS = 90


def _person(ctx: Ctx, name: str | None) -> str:
    return ctx.person(name)


def project_label(ctx: Ctx, w: dict | None) -> str:
    return ctx.project_name(w)


def _fold(ctx: Ctx, key) -> dict:
    """Per-workflow statistics of the range folded into groups; ``key(workflow) -> hashable``."""
    stats = _per_workflow(ctx)
    inv = ctx.inventory()
    groups: dict = {}
    for wid in set(stats) | {i for i, w in inv.items() if not w["archived"] and _matches_workflow_filters(ctx, w)}:
        w, s = inv.get(wid), stats.get(wid, {})
        g = groups.setdefault(key(w), {"sample": w, "workflows": 0, "active": 0, "total": 0, "failed": 0, "recovered": 0,
                                       "runtime_ms": 0.0, "last_run": None})
        g["workflows"] += 1
        g["active"] += int(bool(w and w["active"]))
        g["total"] += s.get("total", 0)
        g["failed"] += s.get("failed", 0)
        g["recovered"] += s.get("recovered") or 0
        g["runtime_ms"] += float(s.get("runtime_ms") or 0)
        if s.get("last_run") and (g["last_run"] is None or ctx.dia.aware(s["last_run"]) > ctx.dia.aware(g["last_run"])):
            g["last_run"] = s["last_run"]
    return groups


def _measures(ctx: Ctx, g: dict, whole: int) -> dict:
    target = ctx.settings.slo_target
    unrecovered = g["failed"] - g["recovered"]
    allowed = g["total"] * (100.0 - target) / 100.0
    return {"workflows": g["workflows"], "active": g["active"], "total": g["total"], "share": rate(g["total"], whole),
            "failed": g["failed"], "error_rate": rate(g["failed"], g["total"]),
            "budget_used": unrecovered / allowed * 100.0 if allowed else None,
            "avg_ms": g["runtime_ms"] / g["total"] if g["total"] else None, "runtime_ms": g["runtime_ms"],
            "last_run": g["last_run"]}


MEASURES = [Col("workflows", "Workflows", "int"), Col("active", "Active", "int"), Col("total", "Executions", "int"),
            Col("share", "Share of executions", "pct"), Col("failed", "Failed", "int"), Col("error_rate", "Error rate", "pct"),
            Col("budget_used", "Error budget used", "pct"), Col("avg_ms", "Avg duration", "ms"),
            Col("runtime_ms", "Total runtime", "ms"), Col("last_run", "Last run", "datetime")]


@dataset("project_stats", "Projects")
def project_stats(ctx: Ctx) -> Result:
    people = ctx.directory()
    groups = _fold(ctx, lambda w: (w["project_id"] or "") if w else None)
    whole = sum(g["total"] for g in groups.values())
    rows = []
    for pid, g in groups.items():
        w = g["sample"]
        personal = bool(w and w["project_type"] == "personal")
        rows.append({"project_id": pid or "", "project": project_label(ctx, w),
                     "type": "deleted" if w is None else "personal" if personal else "team" if pid else "none",
                     "owner": w["owner"] if personal else None,
                     "members": len(people["members"].get(pid, [])) if people["available"] and pid else None,
                     **_measures(ctx, g, whole)})
    rows.sort(key=lambda r: -r["total"])
    cols = [Col("project", "Project", link="/projects/{project_id}"), Col("type", "Type"),
            Col("owner", "Owner", sens="person"), Col("members", "Members", "int"), *MEASURES]
    return Result(cols, rows)


@dataset("owner_stats", "Workflow owners")
def owner_stats(ctx: Ctx) -> Result:
    """Executions by who is responsible: the owner of the personal project, or the team project."""
    people = ctx.directory()
    groups = _fold(ctx, lambda w: None if w is None else ("user", w["owner_id"]) if w["owner_id"] else ("team", w["project_id"]))
    whole = sum(g["total"] for g in groups.values())
    rows = []
    for key, g in groups.items():
        w = g["sample"]
        user = people["users"].get(key[1]) if key and key[0] == "user" else None
        if w is None:
            label = "(deleted workflows)"
        else:
            label = _person(ctx, w["owner"]) if user else "Team · " + (w["project"] or NO_PROJECT)
        note = "disabled account" if user and user["disabled"] and g["active"] else None
        rows.append({"owner_id": user["id"] if user else "", "label": label, "owner": w["owner"] if user else None,
                     "kind": "user" if user else "deleted" if w is None else "team project",
                     "project": None if user or w is None else w["project"] or NO_PROJECT,
                     "project_id": "" if user or w is None else w["project_id"] or "", "risk": note,
                     **_measures(ctx, g, whole)})
    rows.sort(key=lambda r: -r["total"])
    cols = [Col("owner", "Owner", sens="person", link=ctx.user_link("owner_id")),
            Col("project", "Team project", link="/projects/{project_id}"),
            Col("kind", "Kind"), Col("risk", "Risk"), *MEASURES, Col("label", "Owner / team")]
    return Result(cols, rows)


@dataset("project_timeline", "Executions by project")
def project_timeline(ctx: Ctx) -> Result:
    dia, ex = ctx.dia, ctx.S.ex
    grain = ctx.f.resolved_grain()
    failed_only = ctx.args.get("metric") == "failed"
    b = dia.bucket(ex.c.startedAt, grain).label("b")
    n = (func.count().filter(failed_c(ex)) if failed_only else func.count()).label("n")
    inv = ctx.inventory()
    per: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    total: dict[str, int] = defaultdict(int)
    for r in ctx.conn.execute(select(b, ex.c.workflowId, n).where(*ctx.conds()).group_by(b, ex.c.workflowId)).mappings():
        label = project_label(ctx, inv.get(str(r["workflowId"])))
        per[dia.bucket_key(r["b"], grain)][label] += r["n"]
        total[label] += r["n"]
    top = sorted(total, key=lambda k: -total[k])[:4]
    series = [{"key": f"g{i}", "label": label} for i, label in enumerate(top)]
    if len(total) > len(top):
        series.append({"key": "other", "label": "Other projects"})
    slot = {s["label"]: s["key"] for s in series}
    rows = []
    for key in bucket_keys(ctx.f, grain, dia.tz):
        row = {"bucket": key, **{s["key"]: 0 for s in series}}
        for label, count in per.get(key, {}).items():
            row[slot.get(label, "other")] += count
        rows.append(row)
    cols = [Col("bucket", "Time")] + [Col(s["key"], s["label"], "int") for s in series]
    return Result(cols, rows, {"grain": grain, "series": series})


def _authors(ctx: Ctx) -> dict[str, dict]:
    """Saved workflow versions in the range, per author name as n8n recorded it."""
    S, dia = ctx.S, ctx.dia
    if not S.has("hist"):
        return {}
    h = S.hist
    conds = [h.c.createdAt >= dia.dt(ctx.f.start), h.c.createdAt < dia.dt(ctx.f.end)]
    if "autosaved" in h.c:
        conds.append(h.c.autosaved.isnot(True))
    if ctx.f.workflow_ids:
        conds.append(h.c.workflowId.in_(ctx.f.workflow_ids))
    sub = ctx.f.workflow_subquery(S)
    if sub is not None:
        conds.append(h.c.workflowId.in_(sub))
    out: dict[str, dict] = {}
    for wid, authors, at in ctx.conn.execute(select(h.c.workflowId, h.c.authors, h.c.createdAt).where(*conds).limit(20_000)):
        for name in {a.strip() for a in (authors or "").split(",") if a.strip()}:
            a = out.setdefault(name, {"author": name, "versions": 0, "_wf": set(), "last_saved": at})
            a["versions"] += 1
            a["_wf"].add(str(wid))
            if dia.aware(at) > dia.aware(a["last_saved"]):
                a["last_saved"] = at
    return out


@dataset("editors", "Who changed workflows")
def editors(ctx: Ctx) -> Result:
    rows = []
    for a in _authors(ctx).values():
        wf = a.pop("_wf")
        rows.append({**a, "label": _person(ctx, a["author"]), "workflows": len(wf),
                     "workflow_names": sorted(ctx.wf_name(w) for w in wf)[:8]})
    rows.sort(key=lambda r: -r["versions"])
    cols = [Col("author", "Author", sens="person"), Col("versions", "Versions saved", "int"),
            Col("workflows", "Workflows changed", "int"), Col("last_saved", "Last change", "datetime"),
            Col("workflow_names", "Workflows", "list", sens="wfname"), Col("label", "Author (chart label)")]
    return Result(cols, rows)


def _need_users(ctx: Ctx) -> dict:
    people = ctx.directory()
    if not people["available"]:
        raise Unavailable("The database login cannot read the n8n user table.")
    return people


def _day(value) -> date | None:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.date() if isinstance(value, datetime) else value


@dataset("users", "n8n users")
def users(ctx: Ctx) -> Result:
    people = _need_users(ctx)
    inv, stats = ctx.inventory(), _per_workflow(ctx)
    saved = {k.lower(): v["versions"] for k, v in _authors(ctx).items()}
    team = defaultdict(int)
    for pid, members in people["members"].items():
        if people["projects"].get(pid, {}).get("type") == "team":
            for uid, _ in members:
                team[uid] += 1
    today = datetime.now(UTC).date()
    rows = []
    for uid, u in people["users"].items():
        owned = [w for w in inv.values() if w["owner_id"] == uid and not w["archived"]]
        active = sum(1 for w in owned if w["active"])
        last = _day(u["last_active"])
        idle = (today - last).days if last else None
        flags = []
        if u["disabled"] and active:
            flags.append("disabled, owns active workflows")
        person = u["kind"] == "person"  # an account n8n made for an agent never signs in and has no MFA
        if person and not u["disabled"] and last is None:
            flags.append("never signed in")
        elif person and not u["disabled"] and idle is not None and idle >= INACTIVE_DAYS:
            flags.append(f"inactive {INACTIVE_DAYS}+ days")
        if person and u["role"] in ("owner", "admin") and not u["mfa"] and not u["disabled"]:
            flags.append("admin without MFA")
        rows.append({
            "user_id": uid, "user": u["name"], "email": u["email"], "role": u["role"], "kind": u["kind"],
            "status": "disabled" if u["disabled"] else "active", "mfa": u["mfa"],
            "last_active": last.isoformat() if last else None, "idle_days": idle, "created": u["created"],
            "workflows": len(owned), "active_workflows": active, "team_projects": team.get(uid, 0),
            "executions": sum(stats.get(w["id"], {}).get("total", 0) for w in owned),
            "failed": sum(stats.get(w["id"], {}).get("failed", 0) for w in owned),
            "versions": saved.get(u["name"].lower(), 0) + (saved.get((u["email"] or "").lower(), 0) if u["email"] else 0),
            "flags": flags,
        })
    rows.sort(key=lambda r: (-len(r["flags"]), r["kind"] != "person", -r["executions"], r["user"]))
    cols = [Col("user", "User", sens="person", link="/users/{user_id}"), Col("email", "E-mail", sens="email"),
            Col("role", "Instance role"), Col("kind", "Kind"), Col("status", "Status"),
            Col("flags", "Needs attention", "list"),
            Col("mfa", "MFA", "bool"), Col("last_active", "Last active"), Col("idle_days", "Idle days", "int"),
            Col("workflows", "Own workflows", "int"), Col("active_workflows", "Active", "int"),
            Col("team_projects", "Team projects", "int"), Col("executions", "Executions (own workflows)", "int"),
            Col("failed", "Failed", "int"), Col("versions", "Versions saved", "int"), Col("created", "Created", "datetime")]
    seats = sum(1 for u in people["users"].values() if not u["disabled"] and u["kind"] == "person")
    return Result(cols, rows, {"note": "n8n does not record who started an execution: executions are attributed to the "
                                       "owner of the workflow. Seats in use: "
                                       f"{seats} active "
                                       "accounts of people (service accounts of agents not counted)."})


@dataset("project_members", "Project members")
def project_members(ctx: Ctx) -> Result:
    """Who has access to which project. ``user=<id>`` lists one person's memberships, personal space included;
    otherwise team projects only (a personal project always has exactly its owner)."""
    people = _need_users(ctx)
    only_user = ctx.args.get("user", "")
    rows = []
    for pid, members in people["members"].items():
        p = people["projects"].get(pid)
        if p is None or (ctx.f.project_id and pid != ctx.f.project_id):
            continue
        if p["type"] != "team" and not (only_user or ctx.f.project_id):
            continue
        for uid, role in members:
            u = people["users"].get(uid)
            if u and (not only_user or uid == only_user):
                last = _day(u["last_active"])
                name = p["name"] if p["type"] == "team" else "Personal · " + (ctx.person(u["name"]) or pid[:6])
                rows.append({"project_id": pid, "project": name, "type": p["type"], "user_id": uid, "user": u["name"],
                             "role": role,
                             "instance_role": u["role"], "status": "disabled" if u["disabled"] else "active",
                             "last_active": last.isoformat() if last else None})
    rows.sort(key=lambda r: (r["type"] != "team", r["project"] or "", r["role"], r["user"]))
    cols = [Col("project", "Project", link="/projects/{project_id}"), Col("type", "Type"),
            Col("user", "User", sens="person", link="/users/{user_id}"),
            Col("role", "Project role"), Col("instance_role", "Instance role"), Col("status", "Status"),
            Col("last_active", "Last active")]
    return Result(cols, rows)
