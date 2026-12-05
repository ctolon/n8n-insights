"""Process-wide state: engines, reflected schema, caches."""
from __future__ import annotations

import logging

from sqlalchemy import column, func, select, table
from sqlalchemy.exc import SQLAlchemyError

from .analytics.base import LRU, TTLCache, load_directory, load_inventory, load_limits
from .config import Config
from .db import Dia, make_engine
from .redaction import Redactor
from .schema import Schema

log = logging.getLogger("ni")

KNOWN_MODES = ["trigger", "webhook", "manual", "retry", "error", "internal", "integrated", "cli", "evaluation", "chat"]


class AppState:
    def __init__(self, settings: Config):
        self.settings = settings
        self.redactor = Redactor.from_settings(settings)
        secrets = settings.secrets
        self.source_engine = make_engine(secrets.database_url.get_secret_value(), read_only=True,
                                         timezone_name=settings.timezone,
                                         statement_timeout_ms=settings.db_statement_timeout_ms,
                                         pool_size=settings.db_pool_size)
        self.source_schema = Schema(self.source_engine, settings.db_schema, settings.db_table_prefix)
        self.source_dia = Dia(self.source_engine, settings.timezone)
        self.etl = None
        if settings.etl_enabled or settings.use_replica:
            from .etl import ETL
            self.etl = ETL(settings, self.source_engine, self.source_schema, self.redactor)
        if settings.use_replica:
            # analyses read the replica — through a read-only engine as well
            self.engine = make_engine(secrets.replica_url.get_secret_value(), read_only=True, timezone_name=settings.timezone,
                                      statement_timeout_ms=settings.db_statement_timeout_ms)
            self.schema = Schema(self.engine)
            self.dia = Dia(self.engine, settings.timezone)
        else:
            self.engine, self.schema, self.dia = self.source_engine, self.source_schema, self.source_dia
        self._cache = TTLCache(settings.cache_ttl_seconds)
        self._slow_cache = TTLCache(600)
        self.response_cache = TTLCache(settings.data_cache_seconds, max_items=400)
        self.error_cache = LRU(20_000)
        self.node_cache = LRU(5_000)
        if settings.auth_mode == "none":
            log.warning("NI_AUTH_MODE=none: the dashboard is open to anyone who can reach it")
        if not settings.redaction_enabled:
            log.warning("NI_REDACTION_ENABLED=false: sensitive data is shown and exported as stored, to every user")

    def directory(self, conn) -> dict:
        return self._cache.get("directory", lambda: load_directory(self.engine, self.schema))

    def n8n_version(self) -> dict:
        """The version of the connected n8n, as n8n itself records it (``instance_version_history``, newer versions
        only). Older ones leave only the name of their last schema migration. Read from the n8n database, each on its
        own connection: a missing table must not break anything."""
        def one(stmt):
            try:
                with self.source_engine.connect() as conn:
                    return conn.execute(stmt).first()
            except SQLAlchemyError:
                return None

        def load():
            prefix = self.settings.db_table_prefix
            schema = self.settings.db_schema or None
            hist = table(prefix + "instance_version_history", column("major"), column("minor"), column("patch"),
                         column("createdAt"), schema=schema)
            row = one(select(hist.c.major, hist.c.minor, hist.c.patch, hist.c.createdAt)
                      .order_by(hist.c.createdAt.desc()).limit(1))
            if row is not None:
                return {"version": f"{row.major}.{row.minor}.{row.patch}", "since": row.createdAt, "migration": ""}
            mig = table(prefix + "migrations", column("timestamp"), column("name"), schema=schema)
            row = one(select(mig.c.name).order_by(mig.c.timestamp.desc()).limit(1))
            return {"version": "", "since": None, "migration": str(row.name) if row is not None else ""}
        return self._slow_cache.get("n8n_version", load)

    def execution_limits(self) -> dict:
        return self._cache.get("limits", lambda: load_limits(self.engine, self.schema))

    def inventory(self, conn) -> dict:
        def load():
            inv, people = load_inventory(conn, self.schema), self.directory(conn)
            for w in inv.values():  # the owner of a workflow is the person whose personal project holds it
                uid = people["owner_of"].get(w["project_id"])
                if uid and uid in people["users"]:
                    w["owner_id"], w["owner"] = uid, people["users"][uid]["name"]
            return inv
        return self._cache.get("inventory", load)

    def last_runs(self, conn) -> dict:
        """Last execution per workflow over everything n8n still retains (a full scan, so cached for 10 minutes)."""
        def load():
            ex = self.schema.ex
            stmt = select(ex.c.workflowId, func.max(ex.c.startedAt)).group_by(ex.c.workflowId)
            return {str(w): t for w, t in conn.execute(stmt)}
        return self._slow_cache.get("last_runs", load)

    def oldest_execution(self, conn):
        """Start of the execution history n8n (or the replica) still holds — the limit of every long-range count."""
        ex = self.schema.ex
        return self._slow_cache.get("oldest", lambda: conn.execute(select(func.min(ex.c.startedAt))).scalar())

    def options(self, conn) -> dict:
        """Choices for the filter bar."""
        def load():
            S = self.schema
            inv = self.inventory(conn)
            red = self.redactor
            out = {"workflows": sorted(({"id": w["id"], "name": red.wfname(w["name"]) or w["id"]} for w in inv.values()),
                                       key=lambda w: (w["name"] or "").lower()),
                   "tags": [], "projects": [], "folders": [], "owners": []}
            people = self.directory(conn)
            owners = {w["owner_id"] for w in inv.values() if w["owner_id"]}
            out["owners"] = sorted(({"id": i, "name": red.person(people["users"][i]["name"])} for i in owners),
                                   key=lambda o: o["name"].lower())
            if S.has("tag"):
                out["tags"] = [{"id": i, "name": n} for i, n in conn.execute(
                    select(S.tag.c.id, S.tag.c.name).order_by(S.tag.c.name))]
            if S.has("project"):
                def label(pid, name, ptype):
                    if ptype != "personal":
                        return name or pid
                    owner = people["users"].get(people["owner_of"].get(str(pid)))
                    return "Personal · " + (red.person(owner["name"]) if owner else str(pid)[:6])
                out["projects"] = sorted(({"id": i, "name": label(i, n, t)} for i, n, t in conn.execute(
                    select(S.project.c.id, S.project.c.name, S.project.c.type))), key=lambda p: p["name"].lower())
            if S.has("folder"):
                out["folders"] = [{"id": i, "name": n} for i, n in conn.execute(
                    select(S.folder.c.id, S.folder.c.name).order_by(S.folder.c.name))]
            return out
        opts = dict(self._cache.get("options", load))
        opts["modes"] = self._slow_cache.get("modes", lambda: self._modes(conn))
        return opts

    def _modes(self, conn) -> list[str]:
        ex = self.schema.ex
        try:
            seen = [m for (m,) in conn.execute(select(ex.c.mode).distinct().limit(50)) if m]
        except Exception:  # noqa: BLE001 — a slow DISTINCT must not break the page
            seen = []
        return [m for m in KNOWN_MODES if m in seen] + sorted(set(seen) - set(KNOWN_MODES)) or KNOWN_MODES

    def folder_descendants(self, conn, folder_id: str) -> list[str]:
        S = self.schema
        if not S.has("folder"):
            return [folder_id]

        def load():
            children: dict = {}
            for fid, parent in conn.execute(select(S.folder.c.id, S.folder.c.parentFolderId)):
                children.setdefault(parent, []).append(fid)
            return children
        children = self._cache.get("folders", load)
        out, stack = [], [folder_id]
        while stack and len(out) < 5000:
            cur = stack.pop()
            out.append(cur)
            stack.extend(children.get(cur, []))
        return out

    def dispose(self):
        self.source_engine.dispose()
        if self.engine is not self.source_engine:
            self.engine.dispose()
        if self.etl is not None:
            self.etl.engine.dispose()
