"""Reflects the n8n tables that exist and exposes them by role.

Nothing is assumed about the n8n version: optional tables and columns are probed, and
every analysis checks for what it needs (``S.has("ex.createdAt")``).
"""
from __future__ import annotations

from sqlalchemy import Engine, MetaData, Table

# role -> n8n table name
TABLES = {
    "ex": "execution_entity",
    "exd": "execution_data",
    "wf": "workflow_entity",
    "tag": "tag_entity",
    "wft": "workflows_tags",
    "folder": "folder",
    "project": "project",
    "swf": "shared_workflow",
    "hist": "workflow_history",
    "cred": "credentials_entity",
    "meta": "execution_metadata",
    "user": "user",
    "prel": "project_relation",
    "wstat": "workflow_statistics",
    # resources and access (all optional; the analyses select named columns only, never the secret ones noted here)
    "scred": "shared_credentials",
    "dtable": "data_table",
    "dcol": "data_table_column",
    "var": "variables",                # key, type and project only — never the value
    "pkg": "installed_packages",
    "pnode": "installed_nodes",
    "agent": "agents",                 # name, project and state only — never the definition (prompt, tools)
    "awf": "agent_workflow_dependency",
    "acred": "agent_credential_dependency",
    "athread": "agent_execution_threads",
    "aexec": "agent_execution",        # counters only — never the message, the timeline or the error text
    "roledef": "role",
    "rscope": "role_scope",
    "apikey": "user_api_keys",         # label and dates only — never the key
    "authid": "auth_identity",         # which sign-in provider an account uses — never the provider's id of the person
    # n8n's own execution limits (newer n8n versions; all optional)
    "limitcfg": "ni_execution_limit_settings",  # the one settings row, as a table in the replica
    "setting": "settings",                      # n8n itself: read for that one key only
    "plimit": "project_execution_limit",
    "lusage": "execution_limit_usage",
    "liusage": "execution_limit_instance_usage",
    "laudit": "execution_limit_audit",
    # n8n's own insights totals (newer n8n versions; optional): counts, runtime and time saved per workflow and period
    "imeta": "insights_metadata",      # which workflow a total belongs to — ids only, the stored names are not read
    "iperiod": "insights_by_period",
    "iraw": "insights_raw",            # the events n8n has not folded into a period yet
    "err": "ni_execution_error",   # replica only
    "state": "ni_sync_state",      # replica only
}
REQUIRED = ("ex", "wf")


class Schema:
    def __init__(self, engine: Engine, schema: str | None = None, prefix: str = ""):
        self.metadata = MetaData(schema=schema)
        names = {}
        for role, name in TABLES.items():
            names[role] = name if role in ("err", "state", "limitcfg") else prefix + name
        wanted = set(names.values())
        self.metadata.reflect(engine, only=lambda n, _m: n in wanted, resolve_fks=False, views=True)
        by_name = {t.name: t for t in self.metadata.tables.values()}
        self._t: dict[str, Table | None] = {role: by_name.get(name) for role, name in names.items()}
        missing = [names[r] for r in REQUIRED if self._t[r] is None]
        if missing:
            raise RuntimeError(f"not an n8n database? missing table(s): {', '.join(missing)}")

    def __getattr__(self, role: str) -> Table:
        try:
            t = self._t[role]
        except KeyError:
            raise AttributeError(role) from None
        if t is None:
            raise AttributeError(f"table for '{role}' does not exist in this database")
        return t

    def has(self, spec: str) -> bool:
        """has('folder') or has('ex.createdAt')."""
        role, _, col = spec.partition(".")
        t = self._t.get(role)
        if t is None:
            return False
        return (col in t.c) if col else True

    def features(self) -> dict[str, bool]:
        return {
            "queue_lag": self.has("ex.createdAt"),
            "retries": self.has("ex.retryOf") and self.has("ex.retrySuccessId"),
            "tags": self.has("tag") and self.has("wft"),
            "folders": self.has("folder") and self.has("wf.parentFolderId"),
            "projects": self.has("project") and self.has("swf.projectId"),
            "versions": self.has("hist"),
            "credentials": self.has("cred"),
            "metadata": self.has("meta"),
            "archived": self.has("wf.isArchived"),
            "users": self.has("user") and self.has("prel"),
            "credential_sharing": self.has("scred"),
            "data_tables": self.has("dtable"),
            "variables": self.has("var"),
            "agents": self.has("agent"),
            "roles": self.has("roledef") and self.has("rscope"),
            "api_keys": self.has("apikey"),
            "community_packages": self.has("pkg"),
            "error_store": self.has("err"),
            "insights_totals": self.has("iperiod") and self.has("imeta"),
            "time_saved": self.has("wf.settings"),
            "execution_limits": self.has("liusage") and (self.has("limitcfg") or self.has("setting")),
        }
