"""Optional ETL: copy a narrow slice of n8n into a local replica (SQLite or PostgreSQL).

Why you might want it: zero analytical load on the production database, and history that
survives n8n's own pruning (the replica never deletes executions).

What is copied: execution and workflow *metadata* only. Never credential contents, never
node parameters, never execution payloads — from a failed execution's payload only the
error summary is kept, and its message is redacted before it is written.

The replica reuses n8n's table and column names, so every analysis runs unchanged on it.

    python -m app.etl            # one pass, from cron / a systemd timer
"""
from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    delete,
    func,
    inspect,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from .analytics.base import time_saved_setting
from .db import make_engine
from .n8ndata import summarize_error

log = logging.getLogger("ni.etl")


def strip_nodes(nodes) -> str:
    """Workflow nodes in n8n's own shape, minus everything except name/type/credential references."""
    if isinstance(nodes, (str, bytes)):
        try:
            nodes = json.loads(nodes)
        except ValueError:
            nodes = []
    out = []
    for n in nodes or []:
        if not isinstance(n, dict):
            continue
        creds = {}
        for ctype, ref in (n.get("credentials") or {}).items():
            if isinstance(ref, dict):
                creds[ctype] = {"id": ref.get("id"), "name": ref.get("name")}
        item = {"name": n.get("name"), "type": n.get("type")}
        if n.get("disabled"):
            item["disabled"] = True
        if creds:
            item["credentials"] = creds
        out.append(item)
    return json.dumps(out, ensure_ascii=False)


def build_metadata() -> MetaData:
    md = MetaData()
    ts = lambda: DateTime(timezone=True)  # noqa: E731
    Table("execution_entity", md,
          Column("id", BigInteger, primary_key=True, autoincrement=False),
          Column("workflowId", String(64)), Column("finished", Boolean), Column("mode", String(32)),
          Column("retryOf", String(64)), Column("retrySuccessId", String(64)),
          Column("startedAt", ts()), Column("stoppedAt", ts()), Column("waitTill", ts()),
          Column("status", String(32)), Column("createdAt", ts()), Column("deletedAt", ts()),
          Column("workflowVersionId", String(64)), Column("jsonSizeBytes", BigInteger),
          Column("binaryDataSizeBytes", BigInteger),
          Index("ix_ni_ex_started", "startedAt"), Index("ix_ni_ex_wf_started", "workflowId", "startedAt"),
          Index("ix_ni_ex_status", "status"))
    Table("workflow_entity", md,
          Column("id", String(64), primary_key=True), Column("name", String(255)), Column("active", Boolean),
          Column("isArchived", Boolean), Column("nodes", Text), Column("createdAt", ts()), Column("updatedAt", ts()),
          Column("parentFolderId", String(64)), Column("versionId", String(64)),
          Column("activeVersionId", String(64)), Column("triggerCount", Integer),
          Column("settings", Text))  # only the two time-saved keys of n8n's workflow settings
    Table("tag_entity", md, Column("id", String(64), primary_key=True), Column("name", String(255)))
    Table("workflows_tags", md, Column("workflowId", String(64), primary_key=True),
          Column("tagId", String(64), primary_key=True))
    Table("folder", md, Column("id", String(64), primary_key=True), Column("name", String(255)),
          Column("parentFolderId", String(64)), Column("projectId", String(64)))
    Table("project", md, Column("id", String(64), primary_key=True), Column("name", String(255)),
          Column("type", String(32)))
    Table("shared_workflow", md, Column("workflowId", String(64), primary_key=True),
          Column("projectId", String(64), primary_key=True), Column("role", String(64)))
    Table("project_relation", md, Column("projectId", String(64), primary_key=True),
          Column("userId", String(64), primary_key=True), Column("role", String(64)))
    Table("user", md, Column("id", String(64), primary_key=True), Column("email", String(255)),
          Column("firstName", String(64)), Column("lastName", String(64)), Column("roleSlug", String(128)),
          Column("disabled", Boolean), Column("mfaEnabled", Boolean), Column("lastActiveAt", ts()),
          Column("createdAt", ts()), Column("kind", String(16)))  # deliberately no password / MFA / settings columns
    Table("workflow_statistics", md, Column("id", BigInteger, primary_key=True, autoincrement=False),
          Column("workflowId", String(64)), Column("name", String(128)), Column("count", BigInteger),
          Column("rootCount", BigInteger), Column("latestEvent", ts()))
    # n8n's execution limits: the one settings row, project limits, daily counters, audit trail (no login names)
    Table("ni_execution_limit_settings", md, Column("id", Integer, primary_key=True, autoincrement=False), Column("value", Text))
    Table("project_execution_limit", md, Column("projectId", String(64), primary_key=True), Column("maxExecutions", BigInteger))
    Table("execution_limit_usage", md, Column("projectId", String(64), primary_key=True),
          Column("day", String(10), primary_key=True), Column("entityType", String(16), primary_key=True),
          Column("startedCount", BigInteger), Column("blockedCount", BigInteger))
    Table("execution_limit_instance_usage", md, Column("day", String(10), primary_key=True),
          Column("entityType", String(16), primary_key=True), Column("startedCount", BigInteger),
          Column("blockedCount", BigInteger))
    Table("execution_limit_audit", md, Column("id", BigInteger, primary_key=True, autoincrement=False),
          Column("projectId", String(64)), Column("field", String(32)), Column("oldValue", Text), Column("newValue", Text),
          Column("updatedBy", String(64)), Column("createdAt", ts()))
    Table("workflow_history", md, Column("versionId", String(64), primary_key=True),
          Column("workflowId", String(64), index=True), Column("authors", String(255)), Column("createdAt", ts()),
          Column("autosaved", Boolean))
    Table("credentials_entity", md, Column("id", String(64), primary_key=True), Column("name", String(255)),
          Column("type", String(128)), Column("createdAt", ts()), Column("updatedAt", ts()),
          Column("isManaged", Boolean), Column("isGlobal", Boolean))  # deliberately no "data" column
    # resources and access: what exists and who may use it — never a value, a key or a definition
    Table("shared_credentials", md, Column("credentialsId", String(64), primary_key=True),
          Column("projectId", String(64), primary_key=True), Column("role", String(64)))
    Table("data_table", md, Column("id", String(64), primary_key=True), Column("name", String(255)),
          Column("projectId", String(64)), Column("createdAt", ts()), Column("updatedAt", ts()))
    Table("data_table_column", md, Column("id", String(64), primary_key=True), Column("name", String(255)),
          Column("type", String(32)), Column("index", Integer), Column("dataTableId", String(64)))
    Table("variables", md, Column("id", String(64), primary_key=True), Column("key", String(255)),
          Column("type", String(64)), Column("projectId", String(64)))  # deliberately no "value" column
    Table("installed_packages", md, Column("packageName", String(255), primary_key=True),
          Column("installedVersion", String(64)), Column("createdAt", ts()), Column("updatedAt", ts()))
    Table("installed_nodes", md, Column("name", String(255), primary_key=True), Column("type", String(255)),
          Column("package", String(255)))
    Table("agents", md, Column("id", String(64), primary_key=True), Column("name", String(255)),
          Column("projectId", String(64)), Column("scope", String(32)), Column("activeVersionId", String(64)),
          Column("availableInMCP", Boolean), Column("isArchived", Boolean), Column("createdAt", ts()),
          Column("updatedAt", ts()))  # deliberately no schema / tools / skills / integrations
    Table("agent_workflow_dependency", md, Column("agentId", String(64), primary_key=True),
          Column("workflowId", String(64), primary_key=True))
    Table("agent_credential_dependency", md, Column("agentId", String(64), primary_key=True),
          Column("credentialId", String(64), primary_key=True))
    Table("role", md, Column("slug", String(128), primary_key=True), Column("displayName", Text),
          Column("description", Text), Column("roleType", String(64)), Column("systemRole", Boolean))
    Table("role_scope", md, Column("roleSlug", String(128), primary_key=True),
          Column("scopeSlug", String(128), primary_key=True))
    Table("user_api_keys", md, Column("id", String(64), primary_key=True), Column("userId", String(64)),
          Column("label", String(255)), Column("scopes", Text), Column("createdAt", ts()), Column("updatedAt", ts()),
          Column("lastUsedAt", ts()))  # deliberately no "apiKey" column
    Table("auth_identity", md, Column("userId", String(64), primary_key=True),
          Column("providerType", String(32), primary_key=True))  # deliberately no "providerId" column
    Table("execution_metadata", md, Column("id", BigInteger, primary_key=True, autoincrement=False),
          Column("executionId", BigInteger, index=True), Column("key", String(255)), Column("value", Text))
    Table("ni_execution_error", md,
          Column("executionId", BigInteger, primary_key=True, autoincrement=False),
          Column("message", Text), Column("error_name", String(128)), Column("http_code", String(16)),
          Column("node_name", String(255)), Column("node_type", String(255)), Column("category", String(64)),
          Column("fingerprint", String(16), index=True))
    # n8n's insights totals: ids and numbers only (the workflow and project names n8n stores beside them are left out)
    Table("insights_metadata", md, Column("metaId", Integer, primary_key=True, autoincrement=False),
          Column("workflowId", String(64)), Column("projectId", String(64)))
    Table("insights_by_period", md, Column("id", BigInteger, primary_key=True, autoincrement=False),
          Column("metaId", Integer, index=True), Column("type", Integer), Column("value", BigInteger),
          Column("periodUnit", Integer), Column("periodStart", ts(), index=True))
    Table("ni_sync_state", md, Column("key", String(64), primary_key=True), Column("value", Text))
    return md


# small tables mirrored wholesale every pass (a removal in n8n must disappear here too)
WHOLESALE = ("tag", "wft", "folder", "project", "swf", "cred", "prel", "user", "wstat",
             "plimit", "lusage", "liusage", "laudit",
             "scred", "dtable", "dcol", "var", "pkg", "pnode", "agent", "awf", "acred", "roledef", "rscope", "apikey", "authid")
ROLE_TABLE = {"tag": "tag_entity", "wft": "workflows_tags", "folder": "folder", "project": "project",
              "swf": "shared_workflow", "cred": "credentials_entity", "prel": "project_relation", "user": "user",
              "wstat": "workflow_statistics", "plimit": "project_execution_limit", "lusage": "execution_limit_usage",
              "liusage": "execution_limit_instance_usage", "laudit": "execution_limit_audit",
              "scred": "shared_credentials", "dtable": "data_table", "dcol": "data_table_column", "var": "variables",
              "pkg": "installed_packages", "pnode": "installed_nodes", "agent": "agents",
              "awf": "agent_workflow_dependency", "acred": "agent_credential_dependency", "roledef": "role",
              "rscope": "role_scope", "apikey": "user_api_keys", "authid": "auth_identity"}


# columns only newer n8n versions fill, read apart from the rest: the table is copied without them when the
# login may not read them
OPTIONAL_COLUMNS = {"user": ("kind",), "cred": ("isManaged", "isGlobal")}


LOCK_KEY = 7_231_099_001  # the advisory lock a PostgreSQL replica is written under
INSIGHTS_EVERY = timedelta(hours=1)  # n8n folds its totals once an hour; copying them more often gains nothing
INSIGHTS_HOURLY_DAYS = 4  # newer totals keep their hour; older ones are stored by the day


class ETL:
    def __init__(self, settings, source_engine, source_schema, redactor):
        self.s = settings
        self.src_engine = source_engine
        self.SS = source_schema
        self.redactor = redactor
        replica_url = settings.secrets.replica_url.get_secret_value()
        url = make_url(replica_url)
        if url.get_backend_name() == "sqlite" and url.database:
            os.makedirs(os.path.dirname(os.path.abspath(url.database)), exist_ok=True)
        self.engine = make_engine(replica_url, read_only=False, timezone_name="UTC")
        self.pg = self.engine.dialect.name == "postgresql"
        self.md = build_metadata()
        self.md.create_all(self.engine)
        self._add_missing_columns()
        self.t = self.md.tables
        self._lockconn = None
        self._lock = threading.Lock()
        self._lockfile = None
        self.running = False

    def _add_missing_columns(self) -> None:
        """A replica made by an earlier version lacks the columns added since: add them (create_all only makes tables)."""
        insp = inspect(self.engine)
        quote = self.engine.dialect.identifier_preparer.quote
        with self.engine.begin() as conn:
            for t in self.md.sorted_tables:
                have = {c["name"] for c in insp.get_columns(t.name)}
                for c in t.c:
                    if c.name not in have:
                        kind = c.type.compile(dialect=self.engine.dialect)
                        conn.execute(text(f"ALTER TABLE {quote(t.name)} ADD COLUMN {quote(c.name)} {kind}"))
                        log.info("replica: added column %s.%s", t.name, c.name)

    # -- helpers -------------------------------------------------------
    def _dt(self, v):
        if isinstance(v, uuid.UUID):
            return str(v)
        if isinstance(v, date) and not isinstance(v, datetime):  # user.lastActiveAt is a plain date
            v = datetime(v.year, v.month, v.day, tzinfo=UTC)
        if isinstance(v, datetime) and not self.pg and v.tzinfo is not None:
            return v.astimezone(UTC).replace(tzinfo=None)
        return v

    def _row(self, table: Table, src_row) -> dict:
        return {c.name: self._dt(src_row.get(c.name)) for c in table.c}

    def _upsert(self, conn, table: Table, rows: list[dict]) -> None:
        if not rows:
            return
        pk = [c.name for c in table.primary_key.columns]
        ins = (pg_insert if self.pg else sqlite_insert)(table)
        others = {c.name: ins.excluded[c.name] for c in table.c if c.name not in pk}
        stmt = ins.on_conflict_do_update(index_elements=pk, set_=others) if others \
            else ins.on_conflict_do_nothing(index_elements=pk)
        for i in range(0, len(rows), 500):
            conn.execute(stmt, rows[i:i + 500])

    def _common(self, src: Table, dst: Table) -> list:
        return [src.c[c.name] for c in dst.c if c.name in src.c]

    def _get(self, conn, key: str, default: str = "") -> str:
        st = self.t["ni_sync_state"]
        v = conn.execute(select(st.c.value).where(st.c.key == key)).scalar()
        return default if v is None else v

    def _set(self, conn, **kv) -> None:
        self._upsert(conn, self.t["ni_sync_state"], [{"key": k, "value": str(v)} for k, v in kv.items()])

    def status(self) -> dict:
        with self.engine.connect() as conn:
            st = self.t["ni_sync_state"]
            state = dict(conn.execute(select(st.c.key, st.c.value)).all())
            n = conn.execute(select(func.count()).select_from(self.t["execution_entity"])).scalar_one()
        return {"Running": "yes" if self.running else "no", "Last successful sync": state.get("last_ok", "—"),
                "Last attempt": state.get("last_run", "—"), "Last failure": state.get("last_error", "") or "—",
                "Executions in replica": n, "Last execution id": state.get("last_execution_id", "0"),
                "Backlog": state.get("backlog", "0")}

    # -- single-writer lock (threads + processes) ------------------------
    def _acquire(self) -> bool:
        if not self._lock.acquire(blocking=False):
            return False
        if self.pg:  # no file needed: an advisory lock, held by a connection of its own until the pass ends
            try:
                conn = self.engine.connect()
                if conn.execute(select(func.pg_try_advisory_lock(LOCK_KEY))).scalar():
                    self._lockconn = conn
                    return True
                conn.close()
            except SQLAlchemyError:
                log.exception("etl: could not take the replica lock")
            self._lock.release()
            return False
        try:
            import fcntl
            url = make_url(self.s.secrets.replica_url.get_secret_value())
            base = os.path.dirname(os.path.abspath(url.database)) if url.get_backend_name() == "sqlite" and url.database \
                else os.path.abspath("data")
            os.makedirs(base, exist_ok=True)
            self._lockfile = open(os.path.join(base, "etl.lock"), "w")  # noqa: SIM115 — held until _release()
            fcntl.flock(self._lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:
            pass
        except OSError:
            self._lock.release()
            return False
        return True

    def _release(self) -> None:
        if self._lockconn is not None:
            self._lockconn.invalidate()  # really end the session (not back to the pool): that frees its advisory lock
            self._lockconn.close()
            self._lockconn = None
        if self._lockfile is not None:
            self._lockfile.close()
            self._lockfile = None
        self._lock.release()

    # -- the pass --------------------------------------------------------
    def run_once(self) -> dict:
        if not self._acquire():
            return {"skipped": "another sync is running"}
        self.running = True
        stats: dict = {}
        now = datetime.now(UTC)
        try:
            with self.src_engine.connect() as src, self.engine.begin() as dst:
                self._set(dst, last_run=now.isoformat(timespec="seconds"))
                stats["workflows"] = self._workflows(src, dst)
                stats["organisation"] = self._wholesale(src, dst)
                stats["versions"] = self._history(src, dst)
                stats["executions"], backlog = self._executions(src, dst, now)
                stats["metadata"] = self._metadata(src, dst)
                stats["errors"], err_backlog = self._errors(src, dst)
                stats["insights"] = self._insights(dst, now)
                stats["backlog"] = int(backlog) + err_backlog
                self._set(dst, last_ok=now.isoformat(timespec="seconds"), last_error="", backlog=stats["backlog"])
            log.info("etl pass ok: %s", stats)
        except Exception as exc:
            log.exception("etl pass failed")
            stats["error"] = type(exc).__name__
            try:
                with self.engine.begin() as dst:
                    self._set(dst, last_error=f"{type(exc).__name__}: {str(exc)[:300]}")
            except Exception:  # noqa: BLE001
                pass
        finally:
            self.running = False
            self._release()
        return stats

    def _workflows(self, src, dst) -> int:
        wf, t = self.SS.wf, self.t["workflow_entity"]
        rows = []
        for r in src.execute(select(*self._common(wf, t))).mappings():
            row = self._row(t, r)
            row["nodes"] = strip_nodes(r["nodes"])  # parameters never reach the replica
            if "settings" in row:  # of the settings, only what the time saved needs
                per_run, mode = time_saved_setting(r.get("settings"))
                keep = {"timeSavedMode": "dynamic"} if mode == "dynamic" else {"timeSavedPerExecution": per_run} if mode else {}
                row["settings"] = json.dumps(keep)
            for k in ("versionId", "activeVersionId"):
                if row.get(k):
                    row[k] = str(row[k]).strip()
            rows.append(row)
        self._upsert(dst, t, rows)  # upsert only: a workflow deleted in n8n keeps its name here
        return len(rows)

    def _wholesale(self, src, dst) -> int:
        n = 0
        for role in WHOLESALE:
            t = self.t[ROLE_TABLE[role]]
            dst.execute(delete(t))
            if not self.SS.has(role):
                continue
            s = getattr(self.SS, role)
            rows = None
            for leave_out in ((), OPTIONAL_COLUMNS.get(role, ())):  # second try: without the optional columns
                cols = [c for c in self._common(s, t) if c.name not in leave_out]
                try:
                    # its own connection: a restricted login may not read this table — skip, don't fail the pass
                    with self.src_engine.connect() as probe:
                        rows = [self._row(t, r) for r in probe.execute(select(*cols)).mappings()]
                    break
                except SQLAlchemyError:
                    if not OPTIONAL_COLUMNS.get(role):
                        break
            if rows is None:
                continue
            if role == "authid":  # an account without a user is of no use here (and has no key)
                rows = [r for r in rows if r["userId"]]
            # with redact_persons on, e-mail addresses of users are masked at rest too
            # (n8n names a personal project "First Last <e-mail>")
            field = {"user": "email", "project": "name"}.get(role)
            for r in rows if field and self.redactor.persons else ():
                r[field] = self.redactor.text(r[field])
            for r in rows:  # days are kept as text, JSON values as their text form
                if "day" in r:
                    r["day"] = str(r["day"])[:10]
                for k in ("oldValue", "newValue", "scopes"):
                    if k in r and not isinstance(r[k], str | type(None)):
                        r[k] = json.dumps(r[k])
            self._upsert(dst, t, rows)
            n += len(rows)
        return n + self._limit_settings(dst)

    def _limit_settings(self, dst) -> int:
        """n8n's execution limit settings: one row: that one key of n8n's settings table."""
        from .analytics.base import LIMITS_KEY
        t = self.t["ni_execution_limit_settings"]
        dst.execute(delete(t))
        SS = self.SS
        stmts = [select(SS.limitcfg.c.value)] if SS.has("limitcfg") else []
        if SS.has("setting"):
            stmts.append(select(SS.setting.c.value).where(SS.setting.c.key == LIMITS_KEY))
        for stmt in stmts:
            try:
                with self.src_engine.connect() as probe:
                    value = probe.execute(stmt).scalar()
            except SQLAlchemyError:
                continue
            if value is not None:
                self._upsert(dst, t, [{"id": 1, "value": value if isinstance(value, str) else json.dumps(value)}])
                return 1
            break
        return 0

    def _insights(self, dst, now) -> int:
        """n8n's insights totals, mirrored at most once an hour. Hours older than a few days are added up by the day,
        which keeps the copy small; n8n itself does the same later."""
        SS = self.SS
        if not (SS.has("iperiod") and SS.has("imeta")):
            return 0
        last = self._get(dst, "insights_synced")
        if last and now - datetime.fromisoformat(last) < INSIGHTS_EVERY:
            return 0
        p, m = SS.iperiod, SS.imeta
        try:  # its own connection: a login that may not read these tables must not fail the pass
            with self.src_engine.connect() as probe:
                meta = [{"metaId": r.metaId, "workflowId": r.workflowId, "projectId": r.projectId}
                        for r in probe.execute(select(m.c.metaId, m.c.workflowId, m.c.projectId))]
                keep_hours_from = now - timedelta(days=INSIGHTS_HOURLY_DAYS)
                totals: dict[tuple, int] = {}
                for r in probe.execute(select(p.c.metaId, p.c.type, p.c.value, p.c.periodUnit, p.c.periodStart)):
                    start = r.periodStart
                    if isinstance(start, str):
                        start = datetime.fromisoformat(start)
                    if start is None:
                        continue
                    start = start.replace(tzinfo=UTC) if start.tzinfo is None else start.astimezone(UTC)
                    unit = r.periodUnit
                    if unit == 0 and start < keep_hours_from:
                        unit, start = 1, start.replace(hour=0, minute=0, second=0, microsecond=0)
                    key = (r.metaId, r.type, unit, start)
                    totals[key] = totals.get(key, 0) + int(r.value or 0)
        except SQLAlchemyError:
            log.warning("etl: n8n insights totals could not be read; skipped")
            return 0
        tm, tp = self.t["insights_metadata"], self.t["insights_by_period"]
        dst.execute(delete(tp))
        dst.execute(delete(tm))
        self._upsert(dst, tm, meta)
        self._upsert(dst, tp, [{"id": i, "metaId": k[0], "type": k[1], "periodUnit": k[2], "periodStart": self._dt(k[3]),
                                "value": v} for i, (k, v) in enumerate(sorted(totals.items()), 1)])
        self._set(dst, insights_synced=now.isoformat(timespec="seconds"))
        return len(totals)

    def _history(self, src, dst) -> int:
        if not self.SS.has("hist"):
            return 0
        h, t = self.SS.hist, self.t["workflow_history"]
        since = self._get(dst, "history_since")
        stmt = select(*self._common(h, t)).order_by(h.c.createdAt).limit(20_000)
        if since:
            stmt = stmt.where(h.c.createdAt >= datetime.fromisoformat(since))
        rows = []
        last = None
        for r in src.execute(stmt).mappings():
            row = self._row(t, r)
            row["versionId"] = str(row["versionId"]).strip()
            rows.append(row)
            last = r["createdAt"]
        self._upsert(dst, t, rows)
        if last is not None:
            self._set(dst, history_since=last.isoformat() if isinstance(last, datetime) else last)
        return len(rows)

    def _executions(self, src, dst, now) -> tuple[int, bool]:
        ex, t = self.SS.ex, self.t["execution_entity"]
        cols = self._common(ex, t)
        last = int(self._get(dst, "last_execution_id", "0") or 0)
        copied, backlog = 0, False
        for _ in range(self.s.etl_max_batches):
            rows = src.execute(select(*cols).where(ex.c.id > last).order_by(ex.c.id).limit(self.s.etl_batch_size)) \
                .mappings().all()
            if not rows:
                break
            self._upsert(dst, t, [self._row(t, r) for r in rows])
            copied += len(rows)
            last = rows[-1]["id"]
            backlog = len(rows) == self.s.etl_batch_size
        self._set(dst, last_execution_id=last)
        # rows that can still change: recent ones (status, stoppedAt, retrySuccessId) and anything left open
        since = now - timedelta(days=self.s.etl_refresh_days)
        if self.src_engine.dialect.name != "postgresql":
            since = since.replace(tzinfo=None)
        recent = src.execute(select(*cols).where(ex.c.startedAt >= since, ex.c.id <= last)).mappings().all()
        self._upsert(dst, t, [self._row(t, r) for r in recent])
        open_ids = [i for (i,) in dst.execute(select(t.c.id).where(t.c.status.in_(("new", "running", "waiting")))
                                               .limit(5000))]
        for i in range(0, len(open_ids), 500):
            fresh = src.execute(select(*cols).where(ex.c.id.in_(open_ids[i:i + 500]))).mappings().all()
            self._upsert(dst, t, [self._row(t, r) for r in fresh])
        return copied, backlog

    def _metadata(self, src, dst) -> int:
        if not self.SS.has("meta"):
            return 0
        m, t = self.SS.meta, self.t["execution_metadata"]
        last = int(self._get(dst, "last_metadata_id", "0") or 0)
        rows = src.execute(select(*self._common(m, t)).where(m.c.id > last).order_by(m.c.id).limit(50_000)).mappings().all()
        self._upsert(dst, t, [self._row(t, r) for r in rows])
        if rows:
            self._set(dst, last_metadata_id=rows[-1]["id"])
        return len(rows)

    def _errors(self, src, dst) -> tuple[int, int]:
        """Extract the error summary of failed executions that have none yet (newest first, bounded)."""
        ex, er = self.t["execution_entity"], self.t["ni_execution_error"]
        todo_q = select(ex.c.id, ex.c.status).select_from(ex.outerjoin(er, er.c.executionId == ex.c.id)) \
            .where(ex.c.status.in_(("error", "crashed")), er.c.executionId.is_(None))
        todo = dst.execute(todo_q.order_by(ex.c.startedAt.desc()).limit(self.s.etl_error_batch)).all()
        if not todo:
            return 0, 0
        status_of = dict(todo)
        ids = list(status_of)
        payloads: dict[int, str] = {}
        if self.SS.has("exd"):
            exd = self.SS.exd
            size = func.pg_column_size(exd.c.data) if self.src_engine.dialect.name == "postgresql" \
                else func.length(exd.c.data)
            for i in range(0, len(ids), 40):
                q = select(exd.c.executionId, exd.c.data).where(exd.c.executionId.in_(ids[i:i + 40]),
                                                                size <= self.s.error_payload_max_bytes)
                payloads.update(dict(src.execute(q).all()))
        rows = []
        for eid in ids:
            info = summarize_error(payloads.get(eid), status_of[eid])  # fingerprint from the raw text
            rows.append({"executionId": eid, "message": self.redactor.text((info["message"] or "")[:2000]) or None,
                         "error_name": info["error_name"], "http_code": info["http_code"],
                         "node_name": self.redactor.text(info["node_name"]), "node_type": info["node_type"],
                         "category": info["category"], "fingerprint": info["fingerprint"]})
        self._upsert(dst, er, rows)
        remaining = dst.execute(select(func.count()).select_from(todo_q.subquery())).scalar_one()
        return len(rows), remaining


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    from .config import get_config
    from .redaction import Redactor
    from .schema import Schema
    s = get_config()
    engine = make_engine(s.secrets.database_url.get_secret_value(), read_only=True, timezone_name=s.timezone,
                         statement_timeout_ms=max(s.db_statement_timeout_ms, 120_000))
    etl = ETL(s, engine, Schema(engine, s.db_schema, s.db_table_prefix), Redactor.from_settings(s))
    print(json.dumps(etl.run_once(), ensure_ascii=False))


if __name__ == "__main__":
    main()
