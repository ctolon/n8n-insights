# Configuration reference

Configuration is split in two, in code and on disk:

| | Class (`app/config.py`) | File | Path variable | Default path |
|---|---|---|---|---|
| Non-secret settings | `Config` | config file | `NI_CONFIG_FILE` | `config/config.json` |
| Credentials and keys | `Secrets` | secrets file | `NI_SECRETS_FILE` | `config/secrets.json` |

`Config.secrets` holds the `Secrets` object. Secret values are `SecretStr`: they print as `**********`, are
left out of dumps, and are read with `.get_secret_value()` only at the place they are used.

## Files

Both files are flat JSON objects. The keys are the setting names in the tables below.

```json
// config/config.json
{
  "timezone": "Europe/Istanbul",
  "auth_mode": "ldap",
  "ldap_url": "ldaps://ldap.example.com:636",
  "license_executions": 30000
}
```

```json
// config/secrets.json   (chmod 600, never committed)
{
  "database_url": "postgresql+psycopg://n8n:…@db:5432/n8n",
  "secret_key": "…at least 32 characters…",
  "ldap_bind_password": "…"
}
```

Start from `config/config.example.json` and `config/secrets.example.json`.

Rules the loader enforces at start-up:

- An **unknown key** is an error, so a typo cannot silently fall back to a default.
- A **secret in the config file** (or a setting in the secrets file) is an error that names the right file.
- Keys starting with `_` or `$` are ignored; use them for comments or a `$schema`. (The `//` lines above are
  for this page only — the files must be plain JSON.)
- A missing file at the default path is fine. A missing file named by `NI_CONFIG_FILE` / `NI_SECRETS_FILE` is
  an error.
- On Linux/macOS a secrets file readable by group or others logs a warning.

## Environment variables and precedence

Every setting can also be given as an environment variable: `NI_` + the upper-cased name
(`timezone` → `NI_TIMEZONE`, `database_url` → `NI_DATABASE_URL`). A `.env` file in the working directory is
read the same way.

Strongest first:

1. environment variables
2. `.env`
3. the JSON file
4. the default

This lets a container keep the files as the baseline and override single values (or inject secrets) through
the environment. `.env.example` lists the variables.

## Checking what is in effect

```bash
python -m app.config
```

Validates both files and the environment, then prints the effective configuration. Secrets are shown as
`**********` (set) or empty (not set). A mistake exits with `configuration error: …`.

Changes take effect after a restart; nothing is reloaded at runtime.

---

## Secrets

`config/secrets.json` · class `Secrets`

| Setting | Environment | Default | Description |
|---|---|---|---|
| `database_url` | `NI_DATABASE_URL` | **required** | SQLAlchemy URL of the n8n database. `postgresql+psycopg://user:pass@host:5432/n8n` or `sqlite:////path/database.sqlite`. Any login that can read the n8n tables works, n8n's own included: the connection is opened read-only by the application. |
| `secret_key` | `NI_SECRET_KEY` | **required** | Signs the session cookie and salts pseudonyms. At least 32 characters (`openssl rand -base64 48`). Changing it signs everyone out and changes the pseudonyms. |
| `ldap_bind_password` | `NI_LDAP_BIND_PASSWORD` | empty | Password of the LDAP service account named by `ldap_bind_dn`. |
| `local_users` | `NI_LOCAL_USERS` | empty | Local accounts: `user:hash,user2:hash`. Create a hash with `python -m app.auth`. Used when `auth_mode` is `local`, or as a break-glass account next to LDAP. |
| `replica_url` | `NI_REPLICA_URL` | `sqlite:///data/replica.db` | Where the optional ETL copy lives. SQLite or PostgreSQL; a secret because a PostgreSQL URL carries a password. |
| `api_tokens` | `NI_API_TOKENS` | empty | Bearer tokens of the data API: `name:token,name2:token`. Each token at least 32 characters (`python -m app.config --token`); the name labels the caller in the audit log. Used when `api_enabled` is on. |

## Settings

`config/config.json` · class `Config`

### n8n database

| Setting | Environment | Default | Description |
|---|---|---|---|
| `db_schema` | `NI_DB_SCHEMA` | none (`public`) | Schema that holds the n8n tables. |
| `db_table_prefix` | `NI_DB_TABLE_PREFIX` | empty | n8n's `DB_TABLE_PREFIX`, if it is set. |
| `db_statement_timeout_ms` | `NI_DB_STATEMENT_TIMEOUT_MS` | `30000` | A query running longer than this is cancelled; protects the production database. |
| `db_pool_size` | `NI_DB_POOL_SIZE` | `5` | Connections kept open to the n8n database. |
| `timezone` | `NI_TIMEZONE` | `UTC` | IANA time zone for day/hour buckets and displayed times, e.g. `Europe/Istanbul`. |
| `n8n_base_url` | `NI_N8N_BASE_URL` | empty | Base URL of the n8n editor. Enables the "Open in n8n" links. |

### Web and session

| Setting | Environment | Default | Description |
|---|---|---|---|
| `session_hours` | `NI_SESSION_HOURS` | `8` | Lifetime of a sign-in. |
| `cookie_secure` | `NI_COOKIE_SECURE` | `false` | Send the session cookie over HTTPS only. Set `true` in production. |
| `root_path` | `NI_ROOT_PATH` | empty | Path prefix when served under a sub-path by a reverse proxy, e.g. `/insights`. |
| `log_level` | `NI_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR`. |

### Authentication

| Setting | Environment | Default | Description |
|---|---|---|---|
| `auth_mode` | `NI_AUTH_MODE` | `ldap` | `ldap`, `local` (accounts from `local_users`) or `none` (no sign-in; logs a warning). |
| `login_max_attempts` | `NI_LOGIN_MAX_ATTEMPTS` | `10` | Failed sign-ins per user name before it is blocked for the window. Per process. |
| `login_window_minutes` | `NI_LOGIN_WINDOW_MINUTES` | `15` | Length of that window. |

### LDAP

Two ways to find the user. **Search-then-bind** (recommended): set `ldap_bind_dn`, `ldap_bind_password`,
`ldap_user_base` and `ldap_user_filter`. **Direct bind**: set `ldap_user_dn_template` instead.

| Setting | Environment | Default | Description |
|---|---|---|---|
| `ldap_url` | `NI_LDAP_URL` | empty | `ldaps://host:636` or `ldap://host:389`. |
| `ldap_start_tls` | `NI_LDAP_START_TLS` | `false` | Upgrade an `ldap://` connection with StartTLS. |
| `ldap_tls_verify` | `NI_LDAP_TLS_VERIFY` | `true` | Verify the server certificate. Leave on. |
| `ldap_ca_file` | `NI_LDAP_CA_FILE` | empty | CA bundle for a private certificate authority. |
| `ldap_timeout` | `NI_LDAP_TIMEOUT` | `8` | Seconds before a directory call gives up. |
| `ldap_bind_dn` | `NI_LDAP_BIND_DN` | empty | DN of the service account that searches for users. |
| `ldap_user_base` | `NI_LDAP_USER_BASE` | empty | Where to search for users. |
| `ldap_user_filter` | `NI_LDAP_USER_FILTER` | `(uid={username})` | Search filter. Active Directory: `(sAMAccountName={username})`. |
| `ldap_user_dn_template` | `NI_LDAP_USER_DN_TEMPLATE` | empty | Direct bind: `uid={username},ou=people,dc=example,dc=com`. |
| `ldap_attr_name` | `NI_LDAP_ATTR_NAME` | `cn` | Attribute shown as the user's name. |
| `ldap_attr_mail` | `NI_LDAP_ATTR_MAIL` | `mail` | Attribute with the e-mail address. |
| `ldap_group_attr` | `NI_LDAP_GROUP_ATTR` | `memberOf` | User attribute that lists group DNs. |
| `ldap_group_base` | `NI_LDAP_GROUP_BASE` | empty | For directories without `memberOf`: where to search for groups. |
| `ldap_group_filter` | `NI_LDAP_GROUP_FILTER` | empty | … and how: `(&(objectClass=groupOfNames)(member={user_dn}))`. |
| `ldap_attr_username` | `NI_LDAP_ATTR_USERNAME` | `uid` | The login attribute compared with `ldap_allowed_users`. Active Directory: `sAMAccountName`. |
| `ldap_allowed_users` | `NI_LDAP_ALLOWED_USERS` | empty | Login names that may sign in: `jdoe,asmith`, or a JSON list in the config file. Case-insensitive. Empty = no list. |
| `ldap_required_group` | `NI_LDAP_REQUIRED_GROUP` | empty | Optional: DN of a group the user must also be in. |

Who may sign in: a user the directory authenticates, whose login name is on `ldap_allowed_users` (when the list
is set) and who is in `ldap_required_group` (when that is set). With both empty, every user the filter finds
can sign in. There are no roles: whoever signs in sees everything. Changing the list needs a restart; people
who are already signed in keep their session until it expires (`session_hours`).

### Sensitive data (redaction)

| Setting | Environment | Default | Description |
|---|---|---|---|
| `redaction_enabled` | `NI_REDACTION_ENABLED` | `true` | Mask sensitive values on screen and in exports. `false` switches all masking off for every user (a warning is logged). There is no switch in the interface. |
| `redact_workflow_names` | `NI_REDACT_WORKFLOW_NAMES` | `false` | Replace workflow names with stable pseudonyms. |
| `redact_persons` | `NI_REDACT_PERSONS` | `false` | Reduce the names of n8n users to initials and mask their e-mail addresses. Off by default: who owns or changed a workflow is not treated as secret. E-mail addresses inside error messages and other free text are masked either way. |
| `redact_ips` | `NI_REDACT_IPS` | `false` | Mask IP addresses. |
| `redact_extra_keys` | `NI_REDACT_EXTRA_KEYS` | empty | Extra JSON field names to treat as sensitive. JSON list in the file, `a,b,c` in the environment. |
| `redact_extra_patterns` | `NI_REDACT_EXTRA_PATTERNS` | empty | Extra regular expressions to mask. JSON list (in the environment: a JSON list as a string). |
| `show_payload_preview` | `NI_SHOW_PAYLOAD_PREVIEW` | `false` | Show a redacted preview of the first item in the execution trace. |

### Analytics

| Setting | Environment | Default | Description |
|---|---|---|---|
| `analytics_source` | `NI_ANALYTICS_SOURCE` | `direct` | `direct` reads the n8n database; `replica` reads the ETL copy. |
| `error_sample_limit` | `NI_ERROR_SAMPLE_LIMIT` | `500` | Newest failures parsed by Error Intelligence in direct mode. |
| `error_payload_max_bytes` | `NI_ERROR_PAYLOAD_MAX_BYTES` | `8000000` | Execution payloads larger than this are skipped. |
| `node_sample_per_workflow` | `NI_NODE_SAMPLE_PER_WORKFLOW` | `20` | Newest executions per workflow read for node timings and token usage. |
| `node_sample_limit` | `NI_NODE_SAMPLE_LIMIT` | `400` | Upper bound of payloads read per request for the same analyses. |
| `slo_target` | `NI_SLO_TARGET` | `99.0` | Success-rate objective in percent (Reliability and Projects pages). |
| `cache_ttl_seconds` | `NI_CACHE_TTL_SECONDS` | `60` | How long workflow inventory, user directory and filter options are cached. |
| `data_cache_seconds` | `NI_DATA_CACHE_SECONDS` | `20` | Identical dashboard queries are answered from memory this long. `0` = off. |
| `max_range_days` | `NI_MAX_RANGE_DAYS` | `400` | Longest time range a request may ask for. |
| `show_sql` | `NI_SHOW_SQL` | `false` | Add a **SQL** button to every table and chart that shows the queries behind it, with the current filters written in. For analysts; see [analytics.md](analytics.md#sql-viewer). |

### Licence tracking

The execution limit is read from n8n when the instance has one (n8n's own execution limits: instance
limit, period and usage counters). When n8n has none — an older version, no limit set, or the database login
may not read it — the quota configured here is used. See [analytics.md](analytics.md#license-usage) for the
sources and the counting rule.

| Setting | Environment | Default | Description |
|---|---|---|---|
| `license_source` | `NI_LICENSE_SOURCE` | `auto` | Where the limit comes from. `auto`: n8n's instance limit if it has one, otherwise the settings below. `n8n`: only n8n's limit. `config`: only the settings below (use it when the contract quota differs from the limit set in n8n). |
| `license_executions` | `NI_LICENSE_EXECUTIONS` | `0` | Executions the plan allows per period. `0` = show usage without a quota. |
| `license_period` | `NI_LICENSE_PERIOD` | `month` | `month` or `year`. A limit read from n8n brings its own period (day, week or month). |
| `license_period_start` | `NI_LICENSE_PERIOD_START` | empty | Contract start, `YYYY-MM-DD`. The period renews on that day; empty = the 1st (or 1 January). Not used with n8n's limit, whose periods follow the calendar. |
| `license_excluded_modes` | `NI_LICENSE_EXCLUDED_MODES` | `manual,integrated,internal,error,chat,agent` | Execution modes that do not count (n8n's own billing rule by default). JSON list in the file, `a,b,c` in the environment. Cancelled executions never count. |

### Exports

| Setting | Environment | Default | Description |
|---|---|---|---|
| `export_max_rows` | `NI_EXPORT_MAX_ROWS` | `50000` | Row limit of a CSV or Excel export. |
| `pdf_max_rows` | `NI_PDF_MAX_ROWS` | `2000` | Row limit of a PDF export. |
| `pdf_font_path` | `NI_PDF_FONT_PATH` | empty | TrueType font for PDFs (needed for non-Latin-1 characters), e.g. DejaVuSans.ttf. |
| `report_max_rows` | `NI_REPORT_MAX_ROWS` | `200` | Rows per table in a PDF or HTML report. Excel and CSV reports hold up to `export_max_rows` per table. |

### Data API (optional)

| Setting | Environment | Default | Description |
|---|---|---|---|
| `api_enabled` | `NI_API_ENABLED` | `false` | Serve every dataset and the combined report under `/api/v1` to callers with a token from `api_tokens`. Needs at least one token. See [api.md](api.md). |

### ETL replica (optional)

The replica URL is a secret: `replica_url` above.

| Setting | Environment | Default | Description |
|---|---|---|---|
| `etl_enabled` | `NI_ETL_ENABLED` | `false` | Copy metadata to the replica in the background. |
| `etl_interval_minutes` | `NI_ETL_INTERVAL_MINUTES` | `5` | Pause between passes. |
| `etl_batch_size` | `NI_ETL_BATCH_SIZE` | `5000` | Executions copied per batch. |
| `etl_max_batches` | `NI_ETL_MAX_BATCHES` | `20` | Batches per pass; a pass that leaves a backlog is followed after 15 seconds. |
| `etl_refresh_days` | `NI_ETL_REFRESH_DAYS` | `2` | Recent days re-read each pass to pick up status changes. |
| `etl_error_batch` | `NI_ETL_ERROR_BATCH` | `300` | Failed executions whose error is parsed per pass. |

---

## Complete examples

**Smallest working set-up** — direct bind, everyone in the directory may sign in:

```json
// config/config.json
{
  "timezone": "Europe/Berlin",
  "cookie_secure": true,
  "ldap_url": "ldaps://ldap.example.com:636",
  "ldap_user_dn_template": "uid={username},ou=people,dc=example,dc=com"
}
```

```json
// config/secrets.json
{
  "database_url": "postgresql+psycopg://n8n:…@db.internal:5432/n8n",
  "secret_key": "…"
}
```

**Active Directory with a bind user and a list of allowed users:**

```json
{
  "timezone": "Europe/Istanbul",
  "n8n_base_url": "https://n8n.example.com",
  "cookie_secure": true,
  "ldap_url": "ldaps://dc01.corp.example.com:636",
  "ldap_bind_dn": "CN=svc-n8n-insights,OU=Service Accounts,DC=corp,DC=example,DC=com",
  "ldap_user_base": "OU=Staff,DC=corp,DC=example,DC=com",
  "ldap_user_filter": "(&(objectCategory=person)(sAMAccountName={username}))",
  "ldap_attr_username": "sAMAccountName",
  "ldap_attr_name": "displayName",
  "ldap_allowed_users": ["jdoe", "asmith"]
}
```

with `ldap_bind_password` in the secrets file.

**Replica, licence quota from the contract, and the data API:**

```json
{
  "etl_enabled": true,
  "analytics_source": "replica",
  "license_source": "config",
  "license_executions": 50000,
  "license_period": "year",
  "license_period_start": "2026-03-15",
  "api_enabled": true
}
```

with `api_tokens` (and, for a PostgreSQL replica, `replica_url`) in the secrets file.

**Container with secrets from the environment** — keep `config.json` mounted, leave `secrets.json` out:

```bash
podman run -p 8000:8000 -v ./config:/srv/config:ro \
  -e NI_DATABASE_URL -e NI_SECRET_KEY -e NI_LDAP_BIND_PASSWORD n8n-insights
```

## Which setting for which goal

| Goal | Settings |
|---|---|
| Decide who may sign in | `ldap_allowed_users`, `ldap_attr_username`, optionally `ldap_required_group` |
| Use a service account to find users | `ldap_bind_dn`, `ldap_bind_password`, `ldap_user_base`, `ldap_user_filter` |
| Show everything unmasked, to everyone | `redaction_enabled: false` |
| Hide workflow names as well | `redact_workflow_names: true` |
| Mask an organisation-specific id format | `redact_extra_patterns`, `redact_extra_keys` |
| Take analytics load off n8n, keep history | `etl_enabled`, `analytics_source`, `replica_url` |
| Track a contractual execution quota | `license_source`, `license_executions`, `license_period`, `license_period_start` |
| Let scripts read the data | `api_enabled`, `api_tokens` |
| Let analysts see and reuse the queries | `show_sql` |
| Serve under a sub-path | `root_path` |
| Make queries cheaper | `data_cache_seconds`, `max_range_days`, `error_sample_limit`, `node_sample_limit`, `db_statement_timeout_ms` |
| Longer or shorter sessions | `session_hours` |

## Adding a setting

1. Add the field to `Config` (or `Secrets`, as `SecretStr`) in `app/config.py` with a default.
2. Add its row to the right table on this page — `tests/test_config.py` fails when the two disagree.
3. If operators will usually set it, add it to `config/config.example.json` and `.env.example`.
