# Operations

Running n8n Insights after it is installed: what to watch, what to back up, and the routine tasks.
Installation is in [deployment.md](deployment.md); when something is wrong, see
[troubleshooting.md](troubleshooting.md).

## What the process is

One Python process (uvicorn) with no database of its own.

| It keeps | Where | Lost on restart? |
|---|---|---|
| Sessions | A signed cookie in each browser | No — as long as `secret_key` stays the same |
| Caches (responses, workflow inventory, user directory, parsed errors) | Memory | Yes; rebuilt on demand |
| Sign-in and API throttle counters | Memory | Yes |
| The ETL replica, if enabled | `replica_url` (SQLite under `data/` by default, or a PostgreSQL database) | No |

Nothing else is written. A restart is always safe, and so is running a second copy for a rolling update.

## Health and monitoring

| Endpoint | Meaning | Use as |
|---|---|---|
| `GET /healthz` | The process answers. No I/O. | Liveness probe |
| `GET /readyz` | The analytics database answered `SELECT 1` within the last 20 seconds; 503 otherwise. | Readiness probe |

Both are unauthenticated and return a small JSON body. Worth alerting on: `/readyz` failing, HTTP 5xx from
the application, `login unavailable` in the log (the directory cannot be reached) and, with the ETL on, no
`etl pass ok` line for longer than a few intervals.

The System page shows the same things for a human: data source, what the connected n8n supports, privacy
settings and the state of the ETL.

## Logs

Everything goes to standard error in one format: `time LEVEL logger message`. Set the verbosity with
`log_level`. Two loggers matter:

- `ni` — application messages: configuration warnings at start-up, failed queries (with a traceback),
  directory problems, ETL passes.
- `ni.audit` — who did what. Route it to your audit pipeline.

Audit lines:

| Line | Written when |
|---|---|
| `login ok user=<name> ip=<address>` | Someone signed in. |
| `login failed user=<name> ip=<address>` | Wrong password or unknown user. |
| `login denied (<reason>) user=<name> ip=<address>` | The password was right but the account is not on the allowed list, or not in the required group. The reason says which. |
| `logout user=<name>` | Someone signed out. |
| `export user=<name> dataset=<dataset> fmt=<format> rows=<n> redacted=<True\|False>` | A single table was exported. |
| `report user=<name> fmt=<format> sections=<keys> tables=<n> redacted=<True\|False>` | A combined report was produced. |
| `api user=api:<token name> dataset=<dataset> format=<format>` | The data API served a dataset. |
| `api denied ip:<address> path=<path>` | An API call came without a valid token. |
| `etl sync requested user=<name>` | Someone started an ETL pass from the System page. |

Passwords, tokens and secret values never appear in any log line. uvicorn's own access log (one line per
request) can be switched off with `--no-access-log` if the reverse proxy already logs requests.

## Backup

| What | Why | How |
|---|---|---|
| `config/config.json`, `config/secrets.json` | They are the whole installation. | With your configuration management or secret store. |
| The replica (`replica_url`) | Only if you rely on it for history that n8n has already pruned. | SQLite: copy the file while the process is stopped, or use `sqlite3 replica.db ".backup …"`. PostgreSQL: your usual dump. |

If the replica is lost, the next ETL pass rebuilds everything n8n still holds; only history older than n8n's
own retention is gone.

## Routine tasks

**Let someone in / remove someone.** Edit `ldap_allowed_users` and restart. A removed user keeps a running
session until it expires (`session_hours`); to end every session at once, change `secret_key` as well.

**Rotate `secret_key`.** Set a new value (at least 32 characters) and restart. Everyone is signed out. If
`redact_workflow_names` is on, the pseudonyms change too, because the key salts them.

**Rotate the LDAP service account password.** Update `ldap_bind_password` and restart. Sign-in fails with
"The authentication service is unreachable" while the old password is in place.

**Rotate or revoke an API token.** `python -m app.config --token` prints a new one. Add it to `api_tokens`
next to the old one, restart, move the callers over, then remove the old entry and restart again.

**Rotate the database password.** Change it for the login, update `database_url`, restart.

**Change a setting.** Edit the file or the environment, run `python -m app.config` to validate, restart.
Nothing is reloaded at runtime.

**Upgrade.** See [deployment.md](deployment.md#upgrading): deploy, validate
the configuration, restart.

**After upgrading n8n.** Restart n8n Insights so the schema is reflected again, and look at the capability
list on the System page. A dataset whose table or column is gone shows "unavailable"; it does not fail.

## Load on the n8n database

Every connection is read-only, and every statement is cancelled after `db_statement_timeout_ms` (30 s).
What keeps the load down by default:

- identical queries are answered from memory for `data_cache_seconds` (20 s);
- widgets below the fold are loaded only when scrolled to;
- error parsing and node timings read a bounded sample of payloads (`error_sample_limit`,
  `node_sample_per_workflow`, `node_sample_limit`, `error_payload_max_bytes`).

If the dashboard still weighs on n8n — large instances, long ranges, many viewers — the options are, in this
order:

1. Point `database_url` at a read replica of the n8n database, if you have one.
2. Turn on the ETL replica (`etl_enabled`, then `analytics_source: replica`): the dashboards then read the
   copy and n8n only sees the incremental ETL reads.
3. Lower the sample limits and `max_range_days`, raise `data_cache_seconds`.

The dashboard never creates an index or any other object in the n8n database.

## Sizing

Run one worker: requests are short and mostly wait on the database. Memory use is dominated by the caches
of parsed errors and node statistics, which are bounded (20,000 and 5,000 executions). A second worker is
safe but has its own caches and its own throttle counters.

The combined report runs every dataset of the chosen sections once. On a large instance prefer a short range
for PDF and HTML, and generate long-range Excel or CSV reports outside peak hours.

## The ETL replica in operation

- A pass runs every `etl_interval_minutes`; a pass that leaves a backlog is followed after 15 seconds.
- Each pass re-reads the last `etl_refresh_days` to pick up executions that finished or changed status.
- One-off run from a shell: `python -m app.etl`. From the interface: *Sync now* on the System page.
- The copy holds metadata and already-masked error summaries only. Changing redaction settings does not
  re-mask rows that were copied earlier; delete the replica to rebuild it with the new settings.
- A large instance needs several passes to catch up at first; the ETL rows on the System page show the state.
