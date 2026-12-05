"""Configuration, in two classes with two sources.

``Config``   non-secret settings  <- config file  (NI_CONFIG_FILE,  default config/config.json)
``Secrets``  credentials and keys <- secrets file (NI_SECRETS_FILE, default config/secrets.json)

Both files are flat JSON objects whose keys are the field names below. Every field can also be set with an
environment variable (NI_ + the upper-cased name) or in .env; the environment wins over the files.
Reference: docs/configuration.md.   Check what is in effect: ``python -m app.config``
"""
from __future__ import annotations

import json
import logging
import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, InitSettingsSource, SettingsConfigDict

log = logging.getLogger("ni")

CONFIG_FILE = ("NI_CONFIG_FILE", "config/config.json")
SECRETS_FILE = ("NI_SECRETS_FILE", "config/secrets.json")


def csv(value: str) -> list[str]:
    return [p.strip() for p in (value or "").split(",") if p.strip()]


def file_path(source: tuple[str, str]) -> Path:
    env_var, default = source
    return Path(os.environ.get(env_var) or default)


def read_json_file(source: tuple[str, str], allowed: set[str], elsewhere: set[str], other: str) -> dict:
    """The settings in one JSON file. A missing default file is fine; a missing file that was asked for is not.

    Unknown keys are an error (a typo would otherwise silently fall back to the default). Keys that start
    with "_" or "$" are ignored so a file can carry comments or a $schema.
    """
    path = file_path(source)
    if not path.is_file():
        if os.environ.get(source[0]):
            raise FileNotFoundError(f"{source[0]}={path}: file not found")
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}: not valid JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object of settings")
    data = {k: v for k, v in data.items() if not k.startswith(("_", "$"))}
    misplaced = sorted(set(data) & elsewhere)
    if misplaced:
        raise ValueError(f"{path}: {', '.join(misplaced)} belong(s) in the {other} file")
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ValueError(f"{path}: unknown setting(s): {', '.join(unknown)}")
    return data


class _Base(BaseSettings):
    """Source order, strongest first: constructor arguments, environment, .env, JSON file, defaults."""
    model_config = SettingsConfigDict(env_file=".env", env_prefix="NI_", extra="ignore")

    @classmethod
    def file_values(cls) -> dict:
        raise NotImplementedError

    @classmethod
    def settings_customise_sources(cls, settings_cls, init_settings, env_settings, dotenv_settings, file_secret_settings):
        return init_settings, env_settings, dotenv_settings, InitSettingsSource(settings_cls, init_kwargs=cls.file_values())


class Secrets(_Base):
    """Everything that grants access. Values are SecretStr: they print as '**********' and are read with
    ``.get_secret_value()`` only where they are used."""

    database_url: SecretStr  # postgresql+psycopg://user:pass@host:5432/n8n  |  sqlite:////path/database.sqlite
    secret_key: SecretStr  # signs the session cookie and salts pseudonyms; at least 32 characters
    ldap_bind_password: SecretStr = SecretStr("")  # password of the LDAP service account (ldap_bind_dn)
    local_users: SecretStr = SecretStr("")  # user:scrypt$salt$hash,user2:scrypt$...   (python -m app.auth)
    replica_url: SecretStr = SecretStr("sqlite:///data/replica.db")  # ETL replica; may carry a password
    api_tokens: SecretStr = SecretStr("")  # name:token,name2:token — bearer tokens of the data API (api_enabled)

    @classmethod
    def file_values(cls) -> dict:
        values = read_json_file(SECRETS_FILE, set(cls.model_fields), CONFIG_FIELDS, "config")
        path = file_path(SECRETS_FILE)
        if values and os.name == "posix" and path.stat().st_mode & 0o077:
            log.warning("%s is readable by other users; restrict it with: chmod 600 %s", path, path)
        return values

    @field_validator("secret_key")
    @classmethod
    def _secret_len(cls, v: SecretStr) -> SecretStr:
        if len(v.get_secret_value()) < 32:
            raise ValueError("secret_key (NI_SECRET_KEY) must be at least 32 characters")
        return v


class Config(_Base):
    """Non-secret settings. ``secrets`` holds the Secrets object and is never read from the config file."""

    secrets: Secrets = Field(default_factory=lambda: Secrets(), exclude=True, repr=False)  # type: ignore[call-arg]

    # --- n8n database (read-only) ---
    db_schema: str | None = None
    db_table_prefix: str = ""
    db_statement_timeout_ms: int = 30_000
    db_pool_size: int = 5
    timezone: str = "UTC"
    n8n_base_url: str = ""  # enables "open in n8n" links

    # --- web / session ---
    session_hours: int = 8
    cookie_secure: bool = False
    root_path: str = ""
    log_level: str = "INFO"

    # --- auth ---
    auth_mode: Literal["ldap", "local", "none"] = "ldap"
    login_max_attempts: int = 10
    login_window_minutes: int = 15

    ldap_url: str = ""  # ldap://host:389 or ldaps://host:636
    ldap_start_tls: bool = False
    ldap_tls_verify: bool = True
    ldap_ca_file: str = ""
    ldap_timeout: int = 8
    ldap_bind_dn: str = ""  # service account (search-then-bind); its password is Secrets.ldap_bind_password
    ldap_user_base: str = ""
    ldap_user_filter: str = "(uid={username})"
    ldap_user_dn_template: str = ""  # direct bind, e.g. uid={username},ou=people,dc=example,dc=com
    ldap_attr_name: str = "cn"
    ldap_attr_mail: str = "mail"
    ldap_group_attr: str = "memberOf"
    ldap_group_base: str = ""
    ldap_group_filter: str = ""  # e.g. (&(objectClass=groupOfNames)(member={user_dn}))
    ldap_attr_username: str = "uid"  # the login attribute checked against ldap_allowed_users (AD: sAMAccountName)
    ldap_allowed_users: str = ""  # login names that may sign in, comma separated or a JSON list; empty = no list
    ldap_required_group: str = ""  # DN; empty = no group requirement

    # --- redaction ---
    redaction_enabled: bool = True  # the only switch: false shows and exports everything as stored, for everyone
    redact_workflow_names: bool = False
    redact_persons: bool = False  # names and e-mails of n8n users are shown as stored unless this is on
    redact_ips: bool = False
    redact_extra_keys: str = ""  # comma separated, or a JSON list in the config file
    redact_extra_patterns: str = ""  # JSON list of regexes
    show_payload_preview: bool = False  # redacted item preview on the execution page

    # --- analytics ---
    analytics_source: Literal["direct", "replica"] = "direct"
    error_sample_limit: int = 500
    error_payload_max_bytes: int = 8_000_000
    node_sample_per_workflow: int = 20   # node timings / token usage read the newest N executions of each workflow
    node_sample_limit: int = 400         # ... and at most this many payloads per request
    slo_target: float = 99.0             # success-rate objective (%) used on the Reliability page
    cache_ttl_seconds: int = 60
    data_cache_seconds: int = 20         # identical dashboard queries are answered from memory for this long (0 = off)
    max_range_days: int = 400
    show_sql: bool = False               # a SQL button on every table and chart shows the queries behind it

    # --- licence tracking (n8n does not store the quota in a readable form, so it is configured here) ---
    license_source: Literal["auto", "n8n", "config"] = "auto"  # the quota: n8n's own limit, else the settings below
    license_executions: int = 0          # production executions the plan allows per period; 0 = no quota configured
    license_period: Literal["month", "year"] = "month"
    license_period_start: str = ""       # YYYY-MM-DD the contract started; the period renews on that day (default: the 1st)
    license_excluded_modes: str = "manual,integrated,internal,error,chat,agent"  # execution modes that do not count

    # --- exports ---
    export_max_rows: int = 50_000
    pdf_max_rows: int = 2_000
    pdf_font_path: str = ""
    report_max_rows: int = 200           # rows per table in a PDF or HTML report (Excel and CSV hold up to export_max_rows)

    # --- optional data API for scripts and integrations (its tokens are Secrets.api_tokens) ---
    api_enabled: bool = False

    # --- optional ETL replica (its URL is Secrets.replica_url) ---
    etl_enabled: bool = False
    etl_interval_minutes: int = 5
    etl_batch_size: int = 5_000
    etl_max_batches: int = 20
    etl_refresh_days: int = 2
    etl_error_batch: int = 300

    @classmethod
    def file_values(cls) -> dict:
        return read_json_file(CONFIG_FILE, CONFIG_FIELDS, set(Secrets.model_fields), "secrets")

    @field_validator("redact_extra_keys", "license_excluded_modes", "ldap_allowed_users", mode="before")
    @classmethod
    def _join_list(cls, v):
        return ",".join(str(x) for x in v) if isinstance(v, list) else v  # a JSON list is as good as a,b,c

    @field_validator("redact_extra_patterns", mode="before")
    @classmethod
    def _dump_list(cls, v):
        return json.dumps(v) if isinstance(v, list) else v

    @model_validator(mode="after")
    def _api_tokens(self):
        if self.api_enabled:
            tokens = api_tokens(self.secrets)
            if not tokens:
                raise ValueError("api_enabled needs at least one token in api_tokens (NI_API_TOKENS), as name:token")
            if any(len(t) < 32 for t in tokens.values()):
                raise ValueError("api_tokens: every token must be at least 32 characters (python -m app.config --token)")
        return self

    @property
    def use_replica(self) -> bool:
        return self.analytics_source == "replica"


CONFIG_FIELDS = set(Config.model_fields) - {"secrets"}


def api_tokens(secrets: Secrets) -> dict[str, str]:
    """{name: token} from Secrets.api_tokens. The name only labels the caller in the audit log."""
    out = {}
    for entry in csv(secrets.api_tokens.get_secret_value()):
        name, sep, token = entry.partition(":")
        if sep and name.strip() and token.strip():
            out[name.strip()] = token.strip()
    return out


@lru_cache
def get_config() -> Config:
    return Config()


def main() -> None:
    """python -m app.config — validate the configuration and print what is in effect (secrets are masked).
    python -m app.config --token — print a new random token for api_tokens."""
    if "--token" in sys.argv:
        import secrets as random
        print(random.token_urlsafe(32))
        return
    try:
        config = get_config()
    except (ValueError, OSError) as exc:
        sys.exit(f"configuration error: {exc}")
    for label, source in (("config file ", CONFIG_FILE), ("secrets file", SECRETS_FILE)):
        path = file_path(source)
        print(f"# {label}: {path} ({'loaded' if path.is_file() else 'not present'}; set {source[0]} to change)")
    secrets = {k: "**********" if v.get_secret_value() else "" for k, v in config.secrets}
    print(json.dumps({"config": config.model_dump(), "secrets": secrets}, indent=2))


if __name__ == "__main__":
    main()
