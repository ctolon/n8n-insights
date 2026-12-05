"""Who may do what: n8n's roles and their scopes, who holds them, access per project and per user, API keys.

Read from n8n's own role tables. An API key itself, a password and the id a sign-in provider knows a person by
are never read.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import UTC, datetime

from sqlalchemy import func, select

from .base import Col, Ctx, Result, Unavailable, dataset
from .people import INACTIVE_DAYS, _day, _need_users
from .people import users as account_rows
from .resources import count_by, need, pick, project_label, read

ADMIN_ROLES = ("owner", "admin")  # instance roles that reach every project


def _assignments(ctx: Ctx) -> dict[str, tuple[int, int | None, str]]:
    """role slug -> (times assigned, of which to active accounts, what is counted)."""
    S, people = ctx.S, ctx.directory()
    out: dict[str, tuple[int, int | None, str]] = {}
    users = people["users"]
    for role, n in Counter(u["role"] for u in users.values()).items():
        active = sum(1 for u in users.values() if u["role"] == role and not u["disabled"])
        out["global:" + role] = (n, active, "accounts")
    held: dict[str, list[str]] = defaultdict(list)
    for members in people["members"].values():
        for uid, role in members:
            held["project:" + role].append(uid)
    for role, uids in held.items():
        out[role] = (len(uids), sum(1 for u in uids if u in users and not users[u]["disabled"]), "project memberships")
    for table, what in (("scred", "credential shares"), ("swf", "workflow shares")):
        if S.has(table) and "role" in getattr(S, table).c:
            t = getattr(S, table)
            for r in read(ctx, select(t.c.role, func.count().label("n")).group_by(t.c.role), what, optional=True) or ():
                out[r["role"]] = (r["n"], None, what)
    return out


@dataset("roles", "Roles")
def roles(ctx: Ctx) -> Result:
    """Every role n8n knows — built in or custom — with the number of scopes it grants and how often it is assigned.
    ``type=global|project|credential|workflow`` narrows the list."""
    need(ctx, "roledef", what="role table")
    S, r = ctx.S, ctx.S.roledef
    found = read(ctx, select(*pick(r, "slug", "displayName", "description", "roleType", "systemRole")), "roles")
    scopes = count_by(read(ctx, select(S.rscope.c.roleSlug), "role scopes", optional=True) if S.has("rscope") else None,
                      "roleSlug")
    assigned = _assignments(ctx)
    only = ctx.args.get("type", "")
    rows = []
    for x in found:
        if only and x.get("roleType") != only:
            continue
        n, active, what = assigned.get(x["slug"], (0, None, ""))
        rows.append({"role": x["slug"], "name": x.get("displayName") or x["slug"], "type": x.get("roleType"),
                     "kind": "built in" if x.get("systemRole") else "custom", "scopes": scopes.get(x["slug"], 0),
                     "assigned": n, "active": active, "counted": what or None, "description": x.get("description")})
    order = {"global": 0, "project": 1, "credential": 2, "workflow": 3}
    rows.sort(key=lambda x: (order.get(x["type"], 9), -x["assigned"], x["role"]))
    cols = [Col("name", "Role"), Col("role", "Slug"), Col("type", "Applies to"), Col("kind", "Kind"),
            Col("scopes", "Scopes", "int"), Col("assigned", "Assigned", "int"), Col("active", "To active accounts", "int"),
            Col("counted", "What is counted"), Col("description", "Description", sens="text")]
    return Result(cols, rows)


@dataset("role_scopes", "Scopes per role")
def role_scopes(ctx: Ctx) -> Result:
    """One row per permission a role grants. ``role=<slug>`` shows one role."""
    need(ctx, "roledef", "rscope", what="role tables")
    S = ctx.S
    types = {x["slug"]: x for x in read(ctx, select(*pick(S.roledef, "slug", "displayName", "roleType")), "roles")}
    stmt = select(S.rscope.c.roleSlug, S.rscope.c.scopeSlug)
    if ctx.args.get("role"):
        stmt = stmt.where(S.rscope.c.roleSlug == ctx.args["role"][:128])
    rows = []
    for x in read(ctx, stmt, "role scopes"):
        role = types.get(x["roleSlug"], {})
        resource, _, action = x["scopeSlug"].partition(":")
        rows.append({"role": x["roleSlug"], "name": role.get("displayName") or x["roleSlug"], "type": role.get("roleType"),
                     "resource": resource, "action": action, "scope": x["scopeSlug"]})
    rows.sort(key=lambda x: (x["role"], x["scope"]))
    cols = [Col("name", "Role"), Col("role", "Slug"), Col("type", "Applies to"), Col("resource", "Resource"),
            Col("action", "Action"), Col("scope", "Scope")]
    return Result(cols, rows)


@dataset("instance_roles", "Instance roles")
def instance_roles(ctx: Ctx) -> Result:
    """Accounts per instance role: active, disabled, and active without MFA."""
    people = _need_users(ctx)
    per: dict[str, dict] = {}
    for u in people["users"].values():
        g = per.setdefault(u["role"] or "(none)", {"role": u["role"] or "(none)", "users": 0, "active": 0, "disabled": 0,
                                                   "no_mfa": 0, "service": 0})
        g["users"] += 1
        g["disabled" if u["disabled"] else "active"] += 1
        g["service"] += int(u["kind"] != "person")
        g["no_mfa"] += int(not u["disabled"] and not u["mfa"] and u["kind"] == "person")
    order = {"owner": 0, "admin": 1, "member": 2}
    rows = sorted(per.values(), key=lambda g: (order.get(g["role"], 9), g["role"]))
    cols = [Col("role", "Instance role"), Col("users", "Accounts", "int"), Col("active", "Active", "int"),
            Col("disabled", "Disabled", "int"), Col("no_mfa", "Active without MFA", "int"),
            Col("service", "Service accounts", "int")]
    return Result(cols, rows, {"note": "Owners and admins can open every project, whatever their project roles are."})


@dataset("project_access", "Access per team project")
def project_access(ctx: Ctx) -> Result:
    """Members of each team project by project role, and projects whose administration is at risk."""
    people = _need_users(ctx)
    users = people["users"]
    rows = []
    for pid, p in people["projects"].items():
        if p["type"] != "team" or (ctx.f.project_id and pid != ctx.f.project_id):
            continue
        members = [(users[uid], role) for uid, role in people["members"].get(pid, []) if uid in users]
        by_role = Counter(role for _u, role in members)
        admins = [u for u, role in members if role == "admin"]
        live_admins = [u for u in admins if not u["disabled"]]
        flags = []
        if not members:
            flags.append("no members")
        elif not admins:
            flags.append("no project admin")
        elif not live_admins:
            flags.append("every admin is disabled")
        elif len(live_admins) == 1:
            flags.append("single admin")
        disabled = sum(1 for u, _r in members if u["disabled"])
        if disabled:
            flags.append(f"{disabled} disabled member{'s' if disabled > 1 else ''}")
        rows.append({"project_id": pid, "project": project_label(ctx, pid), "members": len(members),
                     "admins": by_role.pop("admin", 0), "editors": by_role.pop("editor", 0),
                     "viewers": by_role.pop("viewer", 0), "other": sum(by_role.values()),
                     "other_roles": sorted(by_role), "disabled": disabled, "flags": flags})
    rows.sort(key=lambda r: (-len(r["flags"]), r["project"] or ""))
    cols = [Col("project", "Project", link="/projects/{project_id}"), Col("flags", "Needs attention", "list"),
            Col("members", "Members", "int"), Col("admins", "Admins", "int"), Col("editors", "Editors", "int"),
            Col("viewers", "Viewers", "int"), Col("other", "Other roles", "int"), Col("other_roles", "Which", "list"),
            Col("disabled", "Disabled members", "int")]
    return Result(cols, rows)


def _keys(ctx: Ctx) -> list[dict] | None:
    """API keys without the key: None when the table is missing or not readable."""
    S = ctx.S
    if not S.has("apikey"):
        return None
    got = read(ctx, select(*pick(S.apikey, "id", "userId", "label", "scopes", "createdAt", "lastUsedAt")), "API keys",
               optional=True)
    for k in got or ():
        scopes = k.get("scopes")
        if isinstance(scopes, str):  # kept as text in the replica
            try:
                scopes = json.loads(scopes)
            except ValueError:
                scopes = []
        k["scopes"] = [str(s) for s in scopes] if isinstance(scopes, list) else []
        k["userId"] = str(k["userId"])
    return got


@dataset("api_keys", "API keys")
def api_keys(ctx: Ctx) -> Result:
    """n8n public-API keys: whose they are, what they may do and when they were last used. ``user=<id>`` shows one
    person's keys. The key itself is never read."""
    need(ctx, "apikey", what="API key table")
    people = _need_users(ctx)
    keys = _keys(ctx)
    if keys is None:
        raise Unavailable("The database login cannot read API keys.")
    today = datetime.now(UTC).date()
    only = ctx.args.get("user", "")
    rows = []
    for k in keys:
        if only and k["userId"] != only:
            continue
        u = people["users"].get(k["userId"])
        last = _day(ctx.dia.aware(k.get("lastUsedAt")))
        idle = (today - last).days if last else None
        flags = []
        if u is None:
            flags.append("account not found")
        elif u["disabled"]:
            flags.append("account disabled")
        if last is None:
            flags.append("never used")
        elif idle >= INACTIVE_DAYS:
            flags.append(f"unused {INACTIVE_DAYS}+ days")
        rows.append({"key_id": str(k["id"]), "label": k.get("label"), "user": u["name"] if u else None,
                     "user_id": k["userId"] if u else "", "instance_role": u["role"] if u else None,
                     "status": None if u is None else "disabled" if u["disabled"] else "active",
                     "scopes": len(k["scopes"]), "scope_list": sorted(k["scopes"]), "created": k.get("createdAt"),
                     "last_used": k.get("lastUsedAt"), "idle_days": idle, "flags": flags})
    rows.sort(key=lambda r: (-len(r["flags"]), r["user"] or "", r["label"] or ""))
    cols = [Col("label", "Key label", sens="text"), Col("user", "User", sens="person", link="/users/{user_id}"),
            Col("flags", "Needs attention", "list"), Col("status", "Account"), Col("instance_role", "Instance role"),
            Col("scopes", "Scopes", "int"), Col("scope_list", "Allowed", "list"), Col("created", "Created", "datetime"),
            Col("last_used", "Last used", "datetime"), Col("idle_days", "Idle days", "int")]
    return Result(cols, rows)


@dataset("user_access", "Access per user")
def user_access(ctx: Ctx) -> Result:
    """What each account can reach: instance role, sign-in method, project roles, and the workflows and
    credentials in the projects it belongs to."""
    people = _need_users(ctx)
    S, users, projects = ctx.S, people["users"], people["projects"]
    providers = None
    if S.has("authid"):
        got = read(ctx, select(S.authid.c.userId, S.authid.c.providerType), "sign-in providers", optional=True)
        if got is not None:
            providers = defaultdict(set)
            for r in got:
                providers[str(r["userId"])].add(r["providerType"])
    keys = _keys(ctx)
    key_count = count_by(keys, "userId")
    wf_in = Counter(w["project_id"] for w in ctx.inventory().values() if not w["archived"] and w["project_id"])
    shares = read(ctx, select(S.scred.c.credentialsId, S.scred.c.projectId), "credential sharing", optional=True) \
        if S.has("scred") else None
    creds_in: dict[str, set] = defaultdict(set)
    for s in shares or ():
        creds_in[str(s["projectId"])].add(str(s["credentialsId"]))
    everything = set().union(*creds_in.values()) if creds_in else set()
    if S.has("cred"):  # an instance admin also reaches a credential that no project owns any more
        everything |= {str(r["id"]) for r in read(ctx, select(S.cred.c.id), "credentials", optional=True) or ()}
    memberships: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for pid, members in people["members"].items():
        for uid, role in members:
            memberships[uid].append((pid, role))
    rows = []
    for uid, u in users.items():
        mine = memberships.get(uid, [])
        team = [(pid, role) for pid, role in mine if projects.get(pid, {}).get("type") == "team"]
        admin = u["role"] in ADMIN_ROLES
        reach = set(projects) if admin else {pid for pid, _r in mine}
        flags = []
        if u["disabled"] and key_count.get(uid):
            flags.append("disabled, still has an API key")
        if u["disabled"] and team:
            flags.append(f"disabled, still in {len(team)} team project{'s' if len(team) > 1 else ''}")
        if admin and not u["disabled"] and not u["mfa"] and u["kind"] == "person":
            flags.append("admin without MFA")
        sign_in = None
        if providers is not None and u["kind"] == "person":
            sign_in = sorted(providers.get(uid) or {"email"})
        rows.append({
            "user_id": uid, "user": u["name"], "kind": u["kind"], "instance_role": u["role"],
            "status": "disabled" if u["disabled"] else "active", "sign_in": sign_in, "mfa": u["mfa"],
            "reach": "every project (instance admin)" if admin else f"own space + {len(team)} team project"
                     + ("" if len(team) == 1 else "s"),
            "team_projects": len(team), "admin_of": sum(1 for _p, role in team if role == "admin"),
            "project_roles": sorted(f"{projects[pid]['name']}: {role}" for pid, role in team),
            "workflows": sum(wf_in[p] for p in reach),
            "credentials": None if shares is None else len(everything if admin else set().union(*(creds_in[p] for p in reach))
                                                           if reach else set()),
            "api_keys": key_count.get(uid, 0) if keys is not None else None, "flags": flags})
    rows.sort(key=lambda r: (-len(r["flags"]), r["kind"] != "person", r["status"] != "active", r["user"] or ""))
    cols = [Col("user", "User", sens="person", link="/users/{user_id}"), Col("kind", "Kind"),
            Col("instance_role", "Instance role"), Col("status", "Status"), Col("flags", "Needs attention", "list"),
            Col("sign_in", "Signs in with", "list"), Col("mfa", "MFA", "bool"), Col("reach", "Can open"),
            Col("team_projects", "Team projects", "int"), Col("admin_of", "Admin of", "int"),
            Col("project_roles", "Project roles", "list"), Col("workflows", "Workflows in reach", "int"),
            Col("credentials", "Credentials in reach", "int"), Col("api_keys", "API keys", "int")]
    return Result(cols, rows, {"note": "Reach is what the projects of an account contain. What the account may do there "
                                       "depends on its role: see the scopes per role."})


@dataset("account_findings", "Account findings")
def account_findings(ctx: Ctx) -> Result:
    """Everything the account tables flag, one row per finding, so nothing hides in a column of a wide table.
    ``user=<id>`` shows one account. Built from the flags of the user, access and API key datasets."""
    only = ctx.args.get("user", "")
    found: dict[tuple, dict] = {}

    def add(row: dict, area: str, finding: str, detail: str | None = None):
        uid = row.get("user_id") or ""
        if not uid or (only and uid != only):
            return
        severe = finding.startswith("disabled") or finding == "admin without MFA"
        found.setdefault((uid, finding, detail), {
            "user_id": uid, "user": row.get("user"), "area": area, "finding": finding, "detail": detail,
            "status": "critical" if severe else "warning"})

    for r in account_rows(ctx).rows:
        for f in r["flags"]:
            add(r, "Account", f)
    for r in user_access(ctx).rows:
        for f in r["flags"]:
            add(r, "Access", f)
    try:
        keys = api_keys(ctx).rows
    except Unavailable:  # a database without API keys still has the other findings
        keys = []
    for r in keys:
        for f in r["flags"]:
            if f != "account disabled":  # already said by the account itself
                add(r, "API key", f"API key {f}", r["label"])
    rows = sorted(found.values(), key=lambda r: (r["status"] != "critical", r["user"] or "", r["area"], r["finding"]))
    cols = [Col("user", "User", sens="person", link="/users/{user_id}"), Col("status", "Severity"), Col("area", "Area"),
            Col("finding", "Finding"), Col("detail", "Concerns", sens="text")]
    return Result(cols, rows)
