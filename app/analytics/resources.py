"""What exists in n8n besides workflows: credentials, data tables, variables, community packages.

Inventory only. A credential's contents, a variable's value and the rows of a data table are never read: the
columns are never selected (every statement here names its columns).
"""
from __future__ import annotations

from collections import Counter, defaultdict

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from .base import Col, Ctx, Result, Unavailable, dataset

CORE_NODE_PREFIXES = ("n8n-nodes-base.", "@n8n/")


# ----------------------------------------------------------------------------- shared helpers
def need(ctx: Ctx, *roles: str, what: str, source: bool = False) -> None:
    S = ctx.SS if source else ctx.S
    if not all(S.has(r) for r in roles):
        raise Unavailable(f"The connected n8n has no {what}.")


def read(ctx: Ctx, stmt, what: str, *, optional: bool = False, source: bool = False) -> list[dict] | None:
    """Run one read on its own connection: a login that may not read the table must not poison the transaction of
    the caller.
    ``optional`` returns None instead of marking the whole card unavailable."""
    engine = ctx.state.source_engine if source else ctx.state.engine
    try:
        with engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]
    except SQLAlchemyError as exc:
        if optional:
            return None
        raise Unavailable(f"The database login cannot read {what}.") from exc


def pick(table, *names: str) -> list:
    return [table.c[n] for n in names if n in table.c]


def project_label(ctx: Ctx, pid) -> str | None:
    """Display name of a project by id; personal projects are told apart by their owner, as everywhere else."""
    people = ctx.directory()
    p = people["projects"].get(str(pid)) if pid else None
    if p is None:
        return None
    if p["type"] == "personal":
        owner = people["users"].get(people["owner_of"].get(p["id"]))
        return "Personal · " + (ctx.person(owner["name"]) if owner else p["id"][:6])
    return p["name"] or p["id"]


def count_by(rows: list[dict] | None, key: str) -> Counter:
    return Counter(str(r[key]) for r in rows or () if r.get(key) is not None)


def credential_use(ctx: Ctx) -> dict[str, dict]:
    """Workflows that reference each credential id (archived workflows left out)."""
    use: dict[str, dict] = defaultdict(lambda: {"workflows": set(), "active": set()})
    for w in ctx.inventory().values():
        if w["archived"]:
            continue
        for n in w["nodes"]:
            for cr in n["creds"]:
                if cr["id"]:
                    use[str(cr["id"])]["workflows"].add(w["id"])
                    if w["active"]:
                        use[str(cr["id"])]["active"].add(w["id"])
    return use


# ----------------------------------------------------------------------------- credentials
def _credential_rows(ctx: Ctx) -> tuple[list[dict], bool]:
    need(ctx, "cred", what="credentials table")
    S, c = ctx.S, ctx.S.cred
    base, dates, state = pick(c, "id", "name", "type"), pick(c, "createdAt", "updatedAt"), pick(c, "isManaged", "isGlobal")
    found = None
    for cols in (base + dates + state, base + dates, base):  # a restricted login may read fewer columns
        found = read(ctx, select(*cols), "credentials", optional=True)
        if found is not None:
            break
    if found is None:
        raise Unavailable("The database login cannot read credentials.")
    shares = read(ctx, select(S.scred.c.credentialsId, S.scred.c.projectId, S.scred.c.role), "credential sharing",
                  optional=True) if S.has("scred") else None
    by_agent = count_by(read(ctx, select(S.acred.c.credentialId), "agents", optional=True) if S.has("acred") else None,
                        "credentialId")
    people, use = ctx.directory(), credential_use(ctx)
    owner_of: dict[str, str] = {}
    shared: dict[str, list[str]] = defaultdict(list)
    for s in shares or ():
        if s["role"] == "credential:owner":
            owner_of[str(s["credentialsId"])] = str(s["projectId"])
        else:
            shared[str(s["credentialsId"])].append(str(s["projectId"]))
    rows = []
    for r in found:
        cid = str(r["id"])
        home = owner_of.get(cid)
        if ctx.f.project_id and ctx.f.project_id != home and ctx.f.project_id not in shared[cid]:
            continue
        person = people["users"].get(people["owner_of"].get(home or "", ""))
        u = use.get(cid, {"workflows": (), "active": ()})
        flags = []
        if not u["workflows"] and not by_agent.get(cid):
            flags.append("not used")
        if shares is not None and home is None:
            flags.append("no owner")
        if person and person["disabled"]:
            flags.append("owner disabled")
        if r.get("isGlobal"):
            flags.append("available to everyone")
        rows.append({
            "credential_id": cid, "name": r["name"], "type": r["type"], "project": project_label(ctx, home),
            "project_id": home or "", "owner": person["name"] if person else None, "owner_id": person["id"] if person else "",
            "shared_with": len(shared[cid]) if shares is not None else None,
            "shared_projects": sorted(filter(None, (project_label(ctx, p) for p in shared[cid]))),
            "workflows": len(u["workflows"]), "active_workflows": len(u["active"]), "agents": by_agent.get(cid, 0),
            "is_global": r.get("isGlobal"), "managed": r.get("isManaged"),
            "created": r.get("createdAt"), "updated": r.get("updatedAt"), "flags": flags})
    rows.sort(key=lambda r: (-len(r["flags"]), -r["workflows"], r["name"] or ""))
    return rows, shares is not None


@dataset("credentials", "Credentials")
def credentials(ctx: Ctx) -> Result:
    """Every credential: who owns it, who it is shared with and what uses it. Its contents are never read."""
    rows, sharing = _credential_rows(ctx)
    cols = [Col("name", "Credential", sens="text"), Col("type", "Type"), Col("flags", "Needs attention", "list"),
            Col("project", "Owning project", link="/projects/{project_id}"),
            Col("owner", "Owner", sens="person", link=ctx.user_link("owner_id")),
            Col("shared_with", "Shared with projects", "int"), Col("shared_projects", "Shared with", "list"),
            Col("workflows", "Workflows", "int"), Col("active_workflows", "Active workflows", "int"),
            Col("agents", "Agents", "int"), Col("is_global", "Global", "bool"), Col("managed", "Managed by n8n", "bool"),
            Col("created", "Created", "datetime"), Col("updated", "Updated", "datetime")]
    meta = {} if sharing else {"note": "Ownership and sharing are not available: the database login cannot read "
                                       "shared_credentials."}
    return Result(cols, rows, meta)


@dataset("credential_types", "Credentials by type")
def credential_types(ctx: Ctx) -> Result:
    rows, _sharing = _credential_rows(ctx)
    per: dict[str, dict] = {}
    for r in rows:
        t = per.setdefault(r["type"], {"type": r["type"], "credentials": 0, "used": 0, "unused": 0, "shared": 0})
        t["credentials"] += 1
        t["unused" if "not used" in r["flags"] else "used"] += 1
        t["shared"] += int(bool(r["shared_with"]))
    cols = [Col("type", "Type"), Col("credentials", "Credentials", "int"), Col("used", "In use", "int"),
            Col("unused", "Not used", "int"), Col("shared", "Shared with another project", "int")]
    return Result(cols, sorted(per.values(), key=lambda t: (-t["credentials"], t["type"])))


# ----------------------------------------------------------------------------- data tables
@dataset("data_tables", "Data tables")
def data_tables(ctx: Ctx) -> Result:
    """The data tables defined in n8n and their columns. The rows stored in them are never read."""
    need(ctx, "dtable", what="data tables")
    S, t = ctx.S, ctx.S.dtable
    found = read(ctx, select(*pick(t, "id", "name", "projectId", "createdAt", "updatedAt")), "data tables")
    per: dict[str, list[dict]] = defaultdict(list)
    if S.has("dcol"):
        d = S.dcol
        for c in read(ctx, select(d.c.dataTableId, d.c.name, d.c.type, d.c.index).order_by(d.c.index),
                      "data table columns", optional=True) or ():
            per[str(c["dataTableId"])].append(c)
    rows = []
    for r in found:
        pid = str(r.get("projectId") or "")
        if ctx.f.project_id and pid != ctx.f.project_id:
            continue
        cols_ = per[str(r["id"])]
        kinds = Counter(c["type"] for c in cols_)
        rows.append({"table_id": str(r["id"]), "name": r["name"], "project": project_label(ctx, pid), "project_id": pid,
                     "columns": len(cols_), "column_names": [c["name"] for c in cols_],
                     "column_types": ", ".join(f"{n} {k}" for k, n in sorted(kinds.items())),
                     "created": r.get("createdAt"), "updated": r.get("updatedAt")})
    rows.sort(key=lambda r: (r["project"] or "", r["name"] or ""))
    cols = [Col("name", "Data table", sens="text"), Col("project", "Project", link="/projects/{project_id}"),
            Col("columns", "Columns", "int"), Col("column_types", "Column types"),
            Col("column_names", "Column names", "list", sens="text"),
            Col("created", "Created", "datetime"), Col("updated", "Definition updated", "datetime")]
    return Result(cols, rows, {"note": "Definitions only: the rows stored in a data table are never read, so row counts "
                                       "and sizes are not shown."})


# ----------------------------------------------------------------------------- variables
@dataset("variables", "Variables")
def variables(ctx: Ctx) -> Result:
    """Which variables exist and where they apply. The value column is never selected."""
    need(ctx, "var", what="variables")
    v = ctx.S.var
    found = read(ctx, select(*pick(v, "id", "key", "type", "projectId")), "variables")
    global_keys = {r["key"] for r in found if not r.get("projectId")}
    rows = []
    for r in found:
        pid = str(r.get("projectId") or "")
        if ctx.f.project_id and pid and pid != ctx.f.project_id:
            continue  # global variables apply to every project, so they stay
        rows.append({"variable_id": str(r["id"]), "key": r["key"], "type": r["type"],
                     "scope": "project" if pid else "global", "project": project_label(ctx, pid), "project_id": pid,
                     "overrides_global": bool(pid) and r["key"] in global_keys})
    rows.sort(key=lambda r: (r["scope"] != "global", r["project"] or "", r["key"] or ""))
    cols = [Col("key", "Variable", sens="text"), Col("type", "Type"), Col("scope", "Scope"),
            Col("project", "Project", link="/projects/{project_id}"),
            Col("overrides_global", "Overrides a global variable", "bool")]
    return Result(cols, rows, {"note": "Names only: the value of a variable is never read. Where a variable is used "
                                       "cannot be shown, because node parameters are never read either."})


# ----------------------------------------------------------------------------- community packages
@dataset("community_packages", "Community packages")
def community_packages(ctx: Ctx) -> Result:
    """Installed community node packages and the workflows that depend on them, plus community node types that
    workflows use although no installed package provides them."""
    need(ctx, "pkg", what="community package list")
    S, p = ctx.S, ctx.S.pkg
    found = read(ctx, select(*pick(p, "packageName", "installedVersion", "createdAt", "updatedAt")), "installed packages")
    provided: dict[str, list[str]] = defaultdict(list)
    if S.has("pnode"):
        for n in read(ctx, select(S.pnode.c.type, S.pnode.c.package), "installed nodes", optional=True) or ():
            provided[n["package"]].append(n["type"])
    use: dict[str, dict] = defaultdict(lambda: {"workflows": set(), "active": set(), "types": set()})
    for w in ctx.inventory().values():
        if w["archived"]:
            continue
        for n in w["nodes"]:
            t = n["type"] or ""
            if "." in t and not t.startswith(CORE_NODE_PREFIXES):
                u = use[t.rsplit(".", 1)[0]]
                u["workflows"].add(w["id"])
                u["types"].add(t)
                if w["active"]:
                    u["active"].add(w["id"])
    rows = []
    for r in found:
        name = r["packageName"]
        u = use.pop(name, {"workflows": (), "active": ()})
        rows.append({"package": name, "version": r.get("installedVersion"), "nodes": len(provided[name]),
                     "node_types": sorted(provided[name]), "workflows": len(u["workflows"]),
                     "active_workflows": len(u["active"]), "installed": r.get("createdAt"), "updated": r.get("updatedAt"),
                     "flags": [] if u["workflows"] else ["not used"]})
    for name, u in use.items():  # used by a workflow, provided by nothing that is installed
        rows.append({"package": name, "version": None, "nodes": len(u["types"]), "node_types": sorted(u["types"]),
                     "workflows": len(u["workflows"]), "active_workflows": len(u["active"]), "installed": None,
                     "updated": None, "flags": ["used but not installed"]})
    rows.sort(key=lambda r: (-len([f for f in r["flags"] if f != "not used"]), -r["workflows"], r["package"]))
    cols = [Col("package", "Package"), Col("version", "Installed version"), Col("flags", "Needs attention", "list"),
            Col("nodes", "Node types", "int"), Col("workflows", "Workflows", "int"),
            Col("active_workflows", "Active workflows", "int"), Col("node_types", "Node types", "list"),
            Col("installed", "Installed", "datetime"), Col("updated", "Updated", "datetime")]
    return Result(cols, rows)


# ----------------------------------------------------------------------------- summary
def _count(ctx: Ctx, role: str, *conds) -> int | None:
    if not ctx.S.has(role):
        return None
    got = read(ctx, select(func.count().label("n")).select_from(getattr(ctx.S, role)).where(*conds), role, optional=True)
    return int(got[0]["n"]) if got else None


@dataset("resource_kpis", "Resources")
def resource_kpis(ctx: Ctx) -> Result:
    """How many of each thing the instance holds right now."""
    S, people = ctx.S, ctx.directory()
    wfs = [w for w in ctx.inventory().values() if not w["archived"]]
    persons = [u for u in people["users"].values() if u["kind"] == "person"]
    agents = None
    if S.has("agent"):
        agents = _count(ctx, "agent", *([S.agent.c.isArchived.isnot(True)] if "isArchived" in S.agent.c else []))
    spec = [
        ("workflows", "Workflows", len(wfs), f"{sum(1 for w in wfs if w['active'])} active"),
        ("credentials", "Credentials", _count(ctx, "cred"), "Names and types only"),
        ("data_tables", "Data tables", _count(ctx, "dtable"), "Definitions only"),
        ("variables", "Variables", _count(ctx, "var"), "Names only"),
        ("agents", "Agents", agents, "Not archived"),
        ("projects", "Team projects", sum(1 for p in people["projects"].values() if p["type"] == "team"),
         "Personal spaces excluded"),
        ("users", "Users", len(persons) if people["available"] else None,
         f"{sum(1 for u in persons if not u['disabled'])} active"),
        ("folders", "Folders", _count(ctx, "folder"), "All projects"),
        ("tags", "Tags", _count(ctx, "tag"), "Workflow tags"),
        ("packages", "Community packages", _count(ctx, "pkg"), "Installed"),
        ("api_keys", "API keys", _count(ctx, "apikey"), "Keys are never read"),
    ]
    rows = [{"key": k, "label": label, "value": float(v), "prev": None, "type": "int", "better": None, "note": note}
            for k, label, v, note in spec if v is not None]
    cols = [Col("label", "Resource"), Col("value", "Count", "num"), Col("note", "Note")]
    return Result(cols, rows)


@dataset("resource_projects", "Resources by project")
def resource_projects(ctx: Ctx) -> Result:
    """What each project holds: workflows, credentials, data tables, variables, agents, folders."""
    S, people = ctx.S, ctx.directory()
    wf, active = Counter(), Counter()
    for w in ctx.inventory().values():
        if not w["archived"]:
            wf[w["project_id"] or ""] += 1
            active[w["project_id"] or ""] += int(w["active"])
    shares = None
    if S.has("scred"):
        shares = read(ctx, select(S.scred.c.projectId, S.scred.c.role), "credential sharing", optional=True)
    owned = count_by([s for s in shares or () if s["role"] == "credential:owner"], "projectId")
    borrowed = count_by([s for s in shares or () if s["role"] != "credential:owner"], "projectId")

    def per_project(role: str, *conds) -> tuple[Counter, int, bool]:
        """(count per project, count without a project, readable)"""
        if not (S.has(role) and "projectId" in getattr(S, role).c):
            return Counter(), 0, False
        got = read(ctx, select(getattr(S, role).c.projectId).where(*conds), role, optional=True)
        return count_by(got, "projectId"), sum(1 for r in got or () if r["projectId"] is None), got is not None

    tables, _n, has_tables = per_project("dtable")
    variables_, global_vars, has_vars = per_project("var")
    live = [S.agent.c.isArchived.isnot(True)] if S.has("agent") and "isArchived" in S.agent.c else []
    agents, instance_agents, has_agents = per_project("agent", *live)
    folders, _n, has_folders = per_project("folder")
    rows = []
    for pid, p in people["projects"].items():
        if ctx.f.project_id and pid != ctx.f.project_id:
            continue
        owner = people["users"].get(people["owner_of"].get(pid, ""))
        row = {"project_id": pid, "project": project_label(ctx, pid), "type": p["type"],
               "owner": owner["name"] if owner and p["type"] == "personal" else None,
               "members": len(people["members"].get(pid, [])) if people["available"] else None,
               "workflows": wf[pid], "active": active[pid],
               "credentials": owned[pid] if shares is not None else None,
               "shared_credentials": borrowed[pid] if shares is not None else None,
               "data_tables": tables[pid] if has_tables else None, "variables": variables_[pid] if has_vars else None,
               "agents": agents[pid] if has_agents else None, "folders": folders[pid] if has_folders else None}
        row["total"] = sum(row[k] or 0 for k in ("workflows", "credentials", "data_tables", "variables", "agents"))
        if p["type"] == "team" or row["total"]:  # an empty personal space is not worth a line
            rows.append(row)
    if (global_vars or instance_agents) and not ctx.f.project_id:
        rows.append({"project_id": "", "project": "(instance-wide)", "type": "instance", "owner": None, "members": None,
                     "workflows": 0, "active": 0, "credentials": None, "shared_credentials": None, "data_tables": None,
                     "variables": global_vars, "agents": instance_agents, "folders": None,
                     "total": global_vars + instance_agents})
    rows.sort(key=lambda r: (-r["total"], r["project"] or ""))
    cols = [Col("project", "Project", link="/projects/{project_id}"), Col("type", "Type"),
            Col("owner", "Owner", sens="person"), Col("members", "Members", "int"), Col("workflows", "Workflows", "int"),
            Col("active", "Active workflows", "int"), Col("credentials", "Credentials owned", "int"),
            Col("shared_credentials", "Credentials shared in", "int"), Col("data_tables", "Data tables", "int"),
            Col("variables", "Variables", "int"), Col("agents", "Agents", "int"), Col("folders", "Folders", "int"),
            Col("total", "Resources", "int")]
    return Result(cols, rows)
