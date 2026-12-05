"""Dataset registry. Every table/chart in the UI and every export is one registered dataset,
so what is exported is exactly what is shown — including redaction."""
from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from ..db import sql_capture_paused
from ..filters import FAILED, Filters
from ..n8ndata import reduce_nodes, short_type


@dataclass
class Col:
    key: str
    label: str
    type: str = "text"  # text | int | num | ms | pct | datetime | bool | bytes | list
    sens: str | None = None  # redaction kind: text | json | person | email | wfname
    link: str | None = None  # e.g. "/workflows/{workflow_id}"


@dataclass
class Result:
    columns: list[Col]
    rows: list[dict]
    meta: dict = field(default_factory=dict)


@dataclass
class Dataset:
    name: str
    title: str
    fn: Callable[[Ctx], Result]


DATASETS: dict[str, Dataset] = {}


def dataset(name: str, title: str):
    def deco(fn):
        DATASETS[name] = Dataset(name, title, fn)
        return fn
    return deco


class Unavailable(Exception):
    """The connected n8n version / configuration cannot answer this analysis."""


class Ctx:
    def __init__(self, state, conn, f: Filters, args: dict[str, str], user: dict | None, export: bool = False):
        self.state = state
        self.conn = conn
        self.S = state.schema
        self.dia = state.dia
        self.settings = state.settings
        self.f = f
        self.args = args
        self.user = user or {}
        self.export = export
        self._src = None

    # the n8n database itself (execution payloads, storage) — same connection in direct mode
    @property
    def src(self):
        if self.state.source_engine is self.state.engine:
            return self.conn
        if self._src is None:
            self._src = self.state.source_engine.connect()
        return self._src

    @property
    def SS(self):
        return self.state.source_schema

    @property
    def sdia(self):
        return self.state.source_dia

    def close(self):
        if self._src is not None:
            self._src.close()

    def arg_int(self, name: str, default: int, lo: int, hi: int) -> int:
        try:
            return max(lo, min(hi, int(self.args.get(name, default))))
        except (TypeError, ValueError):
            return default

    def arg_float(self, name: str, default: float, lo: float, hi: float) -> float:
        try:
            return max(lo, min(hi, float(self.args.get(name, default))))
        except (TypeError, ValueError):
            return default

    def inventory(self) -> dict[str, dict]:
        return self.state.inventory(self.conn)

    def directory(self) -> dict:
        return self.state.directory(self.conn)

    def person(self, name: str | None) -> str | None:
        """A person's name as it is shown (initials unless redaction of persons is off)."""
        return self.state.redactor.person(name) if name else name

    def project_name(self, w: dict | None) -> str:
        """Display name of the project a workflow belongs to; personal projects are told apart by their owner."""
        if w is None:
            return "(deleted workflows)"
        if w["project_type"] == "personal":
            return "Personal · " + (self.person(w["owner"]) or w["project_id"][:6])
        return w["project"] or "(no project)"

    def user_link(self, key: str) -> str:
        """Where a person's name leads: their user page."""
        return f"/users/{{{key}}}"

    def wf_name(self, wid) -> str:
        w = self.inventory().get(str(wid))
        return w["name"] if w else f"(deleted) {wid}"

    def conds(self, **kw):
        return self.f.conds(self.S, self.dia, **kw)


def run_dataset(name: str, ctx: Ctx) -> Result:
    ds = DATASETS[name]
    res = ds.fn(ctx)
    red = ctx.state.redactor
    sens = [(c.key, c.sens) for c in res.columns if c.sens]
    for row in res.rows:
        for k, v in row.items():
            if isinstance(v, datetime):
                row[k] = ctx.dia.local(v)
            elif isinstance(v, Decimal):
                row[k] = float(v)
            elif isinstance(v, timedelta):
                row[k] = v.total_seconds() * 1000
        for key, kind in sens:
            v = row.get(key)
            if isinstance(v, list) and kind != "json":  # a list of names is masked item by item
                row[key] = [red.apply(kind, item) for item in v]
            elif v is not None:
                row[key] = red.apply(kind, v)
    res.meta.setdefault("title", ds.title)
    res.meta["redacted"] = bool(red.enabled)
    from .info import about  # what the dataset is for: behind the "i" of a card, in reports, in the API

    res.meta["info"] = about(name)
    return res


# ----------------------------------------------------------------------------- shared helpers
def failed_c(ex):
    return ex.c.status.in_(FAILED)


def rate(part, whole) -> float | None:
    return (float(part) / float(whole) * 100.0) if whole else None


def fnum(v) -> float | None:
    return float(v) if v is not None else None


def bucket_keys(f: Filters, grain: str, tz) -> list[str]:
    start = f.start.astimezone(tz).replace(tzinfo=None, minute=0, second=0, microsecond=0)
    end = f.end.astimezone(tz).replace(tzinfo=None)
    if grain != "hour":
        start = start.replace(hour=0)
    if grain == "week":
        start -= timedelta(days=start.weekday())
    if grain == "month":
        start = start.replace(day=1)
    fmt = "%Y-%m-%d %H:%M" if grain == "hour" else "%Y-%m-%d"
    keys, cur = [], start
    while cur < end and len(keys) < 5000:
        keys.append(cur.strftime(fmt))
        if grain == "hour":
            cur += timedelta(hours=1)
        elif grain == "day":
            cur += timedelta(days=1)
        elif grain == "week":
            cur += timedelta(days=7)
        else:
            cur = (cur.replace(day=28) + timedelta(days=4)).replace(day=1)
    return keys


def bucket_of(dia, value, grain: str) -> str | None:
    """The key ``bucket_keys`` would give the bucket a timestamp falls into (for rows bucketed in Python)."""
    v = dia.aware(value)
    if v is None:
        return None
    v = v.astimezone(dia.tz).replace(tzinfo=None, minute=0, second=0, microsecond=0)
    if grain == "hour":
        return v.strftime("%Y-%m-%d %H:%M")
    v = v.replace(hour=0)
    if grain == "week":
        v -= timedelta(days=v.weekday())
    elif grain == "month":
        v = v.replace(day=1)
    return v.strftime("%Y-%m-%d")


class TTLCache:
    """Small thread-safe cache with a time-to-live and a size bound.

    Loaders run outside the lock: two threads may load the same key at once, which is harmless here
    (the loads are read-only queries) and keeps a slow query from blocking every other key.
    """

    def __init__(self, ttl: float, max_items: int = 512):
        self.ttl = ttl
        self.max_items = max_items
        self._data: dict[Any, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def peek(self, key):
        with self._lock:
            hit = self._data.get(key)
        return hit[1] if hit and time.monotonic() - hit[0] < self.ttl else None

    def put(self, key, value) -> None:
        now = time.monotonic()
        with self._lock:
            if len(self._data) >= self.max_items:
                self._data = {k: v for k, v in self._data.items() if now - v[0] < self.ttl}
                if len(self._data) >= self.max_items:
                    self._data.clear()
            self._data[key] = (now, value)

    def get(self, key, loader):
        value = self.peek(key)
        if value is None:
            with sql_capture_paused():  # a shared lookup is not part of the query of the card that happened to load it
                value = loader()
            self.put(key, value)
        return value

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


class LRU:
    """Thread-safe least-recently-used map (parsed error summaries: payloads never change once written)."""

    def __init__(self, size: int):
        self.size = size
        self._d: OrderedDict = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key):
        with self._lock:
            if key in self._d:
                self._d.move_to_end(key)
                return self._d[key]
        return None

    def put(self, key, value) -> None:
        with self._lock:
            self._d[key] = value
            self._d.move_to_end(key)
            while len(self._d) > self.size:
                self._d.popitem(last=False)


USER_COLS = ("id", "email", "firstName", "lastName", "roleSlug", "disabled", "mfaEnabled", "lastActiveAt", "createdAt")


def load_directory(engine, S) -> dict:
    """n8n users and project memberships. Only the columns in USER_COLS are ever selected — never the password
    hash, MFA secrets or personal settings. Returns ``available: False`` when the role may not read them."""
    out = {"available": False, "users": {}, "members": {}, "owner_of": {}, "projects": {}}
    if S.has("project"):
        p = S.project
        with engine.connect() as conn:
            out["projects"] = {str(i): {"id": str(i), "name": n, "type": t}
                               for i, n, t in conn.execute(select(p.c.id, p.c.name, p.c.type))}
    if not (S.has("user") and S.has("prel")):
        return out
    u, rel = S.user, S.prel
    kind = None  # person / service (newer n8n; read on its own so an older or restricted database still works)
    if "kind" in u.c:
        try:
            with engine.connect() as conn:
                kind = {str(i): k for i, k in conn.execute(select(u.c.id, u.c.kind))}
        except SQLAlchemyError:
            kind = None
    try:
        with engine.connect() as conn:  # its own connection: an unreadable user table must not poison the caller's transaction
            for r in conn.execute(select(*[u.c[c] for c in USER_COLS if c in u.c])).mappings():
                name = " ".join(x for x in (r.get("firstName"), r.get("lastName")) if x)
                service = (kind or {}).get(str(r["id"]), "person") != "person"
                fallback = f"Service account {str(r['id'])[-6:]}" if service else f"user {str(r['id'])[:8]}"
                out["users"][str(r["id"])] = {
                    "id": str(r["id"]), "name": name or r.get("email") or fallback, "email": r.get("email"),
                    "kind": "service" if service else "person",
                    "role": (r.get("roleSlug") or "").replace("global:", ""), "disabled": bool(r.get("disabled")),
                    "mfa": bool(r.get("mfaEnabled")), "last_active": r.get("lastActiveAt"), "created": r.get("createdAt")}
            for pid, uid, role in conn.execute(select(rel.c.projectId, rel.c.userId, rel.c.role)):
                out["members"].setdefault(str(pid), []).append((str(uid), (role or "").replace("project:", "")))
                if role == "project:personalOwner":
                    out["owner_of"][str(pid)] = str(uid)
        out["available"] = True
    except SQLAlchemyError:
        out["users"], out["members"], out["owner_of"] = {}, {}, {}
    return out


LIMITS_KEY = "features.executionLimits"  # the settings row n8n keeps its execution limits in
LIMIT_UNITS = ("day", "week", "month")


def load_limits(engine, S) -> dict:
    """n8n's own execution limits and usage counters, where the connected n8n has them and the role may read them.

    ``configured``: the limit settings were readable. ``days`` / ``project_days``: n8n's daily counters
    ({day: (started, blocked)}), which survive execution pruning. Every part is optional and read on its own
    connection, so a missing or unreadable table only leaves that part empty."""
    out = {"configured": False, "unit": "month", "instance": None, "default_project": None,
           "projects": {}, "days": {}, "project_days": {}}

    def read(stmt):
        try:
            with engine.connect() as conn:
                return list(conn.execute(stmt))
        except SQLAlchemyError:
            return None

    def limit(v):
        return int(v) if isinstance(v, int | float) and not isinstance(v, bool) and v > 0 else None

    got = read(select(S.limitcfg.c.value)) if S.has("limitcfg") else None
    if got is None and S.has("setting"):  # only this key is ever selected from n8n's settings
        got = read(select(S.setting.c.value).where(S.setting.c.key == LIMITS_KEY))
    if got:
        try:
            cfg = got[0][0] if isinstance(got[0][0], dict) else json.loads(got[0][0])
        except (TypeError, ValueError):
            cfg = None
        if isinstance(cfg, dict):
            out.update(configured=True, unit=cfg.get("periodUnit") if cfg.get("periodUnit") in LIMIT_UNITS else "month",
                       instance=limit(cfg.get("instanceMaxExecutions")),
                       default_project=limit(cfg.get("defaultProjectMaxExecutions")))
    if S.has("plimit"):
        p = S.plimit
        out["projects"] = {str(i): int(n) for i, n in read(select(p.c.projectId, p.c.maxExecutions)) or ()}
    if S.has("liusage"):
        t = S.liusage
        for d, started, blocked in read(select(t.c.day, t.c.startedCount, t.c.blockedCount)) or ():
            a = out["days"].get(str(d)[:10], (0, 0))  # one row per entity type (workflow, agent): add them up
            out["days"][str(d)[:10]] = (a[0] + int(started or 0), a[1] + int(blocked or 0))
    if S.has("lusage"):
        t = S.lusage
        for pid, d, started, blocked in read(select(t.c.projectId, t.c.day, t.c.startedCount, t.c.blockedCount)) or ():
            per = out["project_days"].setdefault(str(pid), {})
            a = per.get(str(d)[:10], (0, 0))
            per[str(d)[:10]] = (a[0] + int(started or 0), a[1] + int(blocked or 0))
    return out


def time_saved_setting(settings) -> tuple[float | None, str | None]:
    """(minutes saved per run, "fixed" | "dynamic" | None) from a workflow's settings. Nothing else of the settings
    is used. "dynamic" means the workflow measures it per run with Time Saved nodes, so there is no fixed number."""
    if isinstance(settings, str | bytes):
        try:
            settings = json.loads(settings)
        except ValueError:
            settings = None
    if not isinstance(settings, dict):
        return None, None
    if settings.get("timeSavedMode") == "dynamic":
        return None, "dynamic"
    v = settings.get("timeSavedPerExecution")
    if isinstance(v, int | float) and not isinstance(v, bool) and v > 0:
        return float(v), "fixed"
    return None, None


def load_inventory(conn, S) -> dict[str, dict]:
    """All workflows with reduced node lists, tags and owning project. Node parameters are never read out."""
    wf = S.wf
    cols = [wf.c.id, wf.c.name, wf.c.active, wf.c.nodes, wf.c.createdAt, wf.c.updatedAt]
    for opt in ("isArchived", "parentFolderId", "triggerCount", "versionId", "activeVersionId", "settings"):
        if opt in wf.c:
            cols.append(wf.c[opt])
    inv: dict[str, dict] = {}
    for r in conn.execute(select(*cols)).mappings():
        nodes = reduce_nodes(r["nodes"])
        per_run, saved_mode = time_saved_setting(r.get("settings"))
        inv[str(r["id"])] = {
            "time_saved": per_run, "time_saved_mode": saved_mode,
            "id": str(r["id"]), "name": r["name"], "active": bool(r["active"]),
            "archived": bool(r.get("isArchived")), "folder_id": r.get("parentFolderId"),
            "created": r["createdAt"], "updated": r["updatedAt"], "nodes": nodes,
            "version_id": str(r.get("activeVersionId") or r.get("versionId") or "").strip(),
            "triggers": sorted({short_type(n["type"]) for n in nodes if n["trigger"] and not n["disabled"]}),
            "tags": [], "project": None, "project_id": None, "project_type": None, "folder": None,
            "owner": None, "owner_id": None,
        }
    if S.has("tag") and S.has("wft"):
        q = select(S.wft.c.workflowId, S.tag.c.name).join(S.tag, S.tag.c.id == S.wft.c.tagId)
        for wid, name in conn.execute(q):
            if str(wid) in inv:
                inv[str(wid)]["tags"].append(name)
    if S.has("project") and S.has("swf.projectId"):
        q = select(S.swf.c.workflowId, S.project.c.id, S.project.c.name, S.project.c.type) \
            .join(S.project, S.project.c.id == S.swf.c.projectId)
        for wid, pid, name, ptype in conn.execute(q):
            if str(wid) in inv:
                # n8n names a personal project "First Last <e-mail>": the person is shown in the owner column instead
                inv[str(wid)]["project"] = "Personal" if ptype == "personal" else (name or pid)
                inv[str(wid)]["project_id"] = pid
                inv[str(wid)]["project_type"] = ptype
    if S.has("folder"):
        folders = {r.id: r.name for r in conn.execute(select(S.folder.c.id, S.folder.c.name))}
        for w in inv.values():
            w["folder"] = folders.get(w["folder_id"])
    for w in inv.values():
        w["tags"].sort()
    return inv
