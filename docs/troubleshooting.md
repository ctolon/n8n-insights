# Troubleshooting and FAQ

Find the symptom, read the cause, apply the fix. Two tools answer most questions:

- `python -m app.config` validates the configuration and prints what is in effect (secrets masked);
- the **System** page lists the data source, what the connected n8n supports and the privacy settings.

Log lines quoted here come from the `ni` and `ni.audit` loggers ([operations.md](operations.md#logs)).

## The application does not start

| Message | Cause | Fix |
|---|---|---|
| `unknown setting(s): …` | A key in a JSON file is misspelled, or was removed in this version (for example `redaction_allow_reveal`, `ldap_admin_group`). | Remove or correct the key. Every valid key is in [configuration.md](configuration.md). |
| `… belong(s) in the secrets file` / `… in the config file` | A secret is in `config.json`, or a setting is in `secrets.json`. | Move it to the file the message names. |
| `secret_key (NI_SECRET_KEY) must be at least 32 characters` | The key is too short. | `openssl rand -base64 48`. |
| `api_enabled needs at least one token …` / `every token must be at least 32 characters` | The data API is on without a usable token. | Add `name:token` to `api_tokens` (`python -m app.config --token`), or set `api_enabled` to `false`. |
| `NI_CONFIG_FILE=…: file not found` | The path variable points at a file that is not there. | Fix the path; a missing file at the *default* path is fine. |
| `not valid JSON` | A trailing comma or a `//` comment in the file. | The files are plain JSON. Use a key starting with `_` for comments. |
| A database error at start-up | `database_url` is wrong, the host is unreachable, or the login may not connect. | Test the same connection with `psql`. For PostgreSQL the URL starts with `postgresql+psycopg://`. |

## Signing in

| Symptom | Cause | Fix |
|---|---|---|
| "The authentication service is unreachable." (503) — log: `login unavailable: …` | The directory cannot be reached, StartTLS or certificate verification failed, or the service account could not bind. | The log line says which. Check `ldap_url`, `ldap_bind_dn` / `ldap_bind_password`, and `ldap_ca_file` for a private CA. Do not switch `ldap_tls_verify` off to "fix" a certificate. |
| "Invalid username or password." for a password you know is right | The search found no entry, or more than one. | Check `ldap_user_base` and `ldap_user_filter`. Active Directory needs `(sAMAccountName={username})`. Try the filter with `ldapsearch` as the service account. |
| "This account is not allowed to access the dashboard." (403) — audit: `login denied (not on the allowed users list)` | The login name is not in `ldap_allowed_users`. | Add it and restart. The list is compared with the attribute named by `ldap_attr_username` — on Active Directory set it to `sAMAccountName`. |
| The same message — audit: `login denied (not a member of the required group)` | `ldap_required_group` is set and the user is not in it. | Add the user to the group, or clear the setting. If the directory has no `memberOf`, set `ldap_group_base` and `ldap_group_filter`. |
| "Too many failed attempts. Try again later." (429) | The throttle: `login_max_attempts` failures within `login_window_minutes`, per user name and per client address. | Wait, or restart the process to clear the counters. Behind a proxy, start uvicorn with `--proxy-headers` so the real client address is used. |
| Signed in, then straight back at the sign-in page | The session cookie is not kept: `cookie_secure` is on but the site is served over plain HTTP; or several instances use different `secret_key` values. | Serve over HTTPS (or turn `cookie_secure` off for a local test); use one `secret_key` everywhere. |
| "CSRF validation failed" (403) | The sign-in form was open for longer than the session lasted, or cookies are blocked. | Reload the page and sign in again. |
| Everyone was signed out | `secret_key` changed, or the session lifetime passed. | Expected. |

## Pages and data

| Symptom | Cause | Fix |
|---|---|---|
| A card says "unavailable" | The connected n8n has no such table or column, or the database login may not read it. | Use a login that can read the n8n tables (n8n's own works). The System page shows each capability as yes or no. |
| A card on Roles & access, Resources or AI Agents says "unavailable" | The connected n8n version has no such table (agents, data tables and the role tables exist in newer versions only). | Nothing to fix; the card appears after an n8n upgrade. |
| Users page, owner columns and project members are unavailable | A restricted database login may not read the `"user"` table. | Let the login read it, or use n8n's own login. |
| `permission denied for table …` in the log | A restricted database login may not read that table. | Same as above. The dashboard never needs more than `SELECT`. |
| "The query timed out; narrow the range." (504) | A query ran longer than `db_statement_timeout_ms`. | Narrow the range or add a filter; for a permanent fix see [operations.md](operations.md#load-on-the-n8n-database). |
| "The query could not be run." | An unexpected database error; the traceback is in the log. | Read the log line `dataset <name> failed`. After an n8n upgrade, restart so the schema is read again. |
| Error groups look incomplete | In direct mode the newest `error_sample_limit` failures of the filter are parsed; the card says so. | Narrow the filter, raise the limit, or use the replica, which parses every failure. |
| Failures have no error message | The execution data was pruned, is stored outside the database (`storedAt` = fs/s3), or is larger than `error_payload_max_bytes`. | Nothing to fix in the dashboard; the count is still exact. |
| Node bottlenecks or AI token usage are empty | n8n does not keep data for successful runs. | Set `EXECUTIONS_DATA_SAVE_ON_SUCCESS=all` in n8n. |
| Long ranges show fewer executions than expected | n8n pruned the older ones. | The Overview fills the pruned part from n8n's insights totals when they exist (production executions only); the ETL replica keeps full history from the day it is turned on. Periods marked "partial history" are lower bounds. |
| Times are off by hours | The dashboard shows its configured time zone, not the browser's. | Set `timezone` (an IANA name such as `Europe/Berlin`). |
| A change in n8n is not visible | Responses are cached for `data_cache_seconds`, the workflow inventory for `cache_ttl_seconds`. | Use the refresh button, or wait a minute. |
| A configuration change has no effect | Nothing is reloaded at runtime. | Restart. |
| Names show as initials, values as `[REDACTED…]` | Redaction is on (the default); initials mean `redact_persons` was switched on. | Intended. `redact_persons`, `redact_workflow_names` and `redaction_enabled` control it — for everyone. |

## SQL viewer

| Symptom | Cause | Fix |
|---|---|---|
| There is no SQL button | `show_sql` is `false` (the default). | Set it and restart. |
| A copied query returns different numbers | The time range in the text is fixed at the moment the card loaded; or the card finishes its calculation in the application (sampling, fingerprints). | Adjust the timestamps; read the note under the card. |
| A copied query returns unmasked values | Masking happens in the application, not in SQL. | Expected. |
| "This card ran no query of its own" | The card is built from cached lookups shared by all cards. | Expected. |
| `permission denied` when running it yourself | Your own database login lacks access to a table. | Use a login that can read the n8n tables. |

## License usage

| Symptom | Cause | Fix |
|---|---|---|
| The page says the limit is "configured" although n8n has execution limits | A restricted database login may not read the limit tables, or `license_source` is `config`. | Let the login read them; check `license_source`. |
| No quota at all | n8n has no execution limit and `license_executions` is `0`. | Set `license_executions`, `license_period` and `license_period_start` from your contract. |
| "Counted here" and "Counted by n8n" differ slightly | n8n counts per UTC day at the moment an execution starts; the dashboard counts from the executions it can still see. | Expected. Large differences mean pruned executions or a different counting rule — see [analytics.md](analytics.md#license-usage). |

## Exports and reports

| Symptom | Cause | Fix |
|---|---|---|
| Boxes instead of letters in a PDF | The PDF font lacks the glyphs. | Install DejaVu (the container image has it) or set `pdf_font_path` to a TrueType font. |
| A PDF or HTML report has fewer rows than the page | Reports keep each table to `report_max_rows`; the table says "First N of M rows". | Use Excel or CSV for the full tables, or raise the setting. |
| A table in a report says "Not included" | That dataset is unavailable on the connected n8n, or its query failed. | Same causes as an unavailable card; the rest of the report is unaffected. |
| An export stops at 50,000 rows | `export_max_rows`. | Narrow the filter or raise the setting. |
| A cell starts with an apostrophe in Excel | Text that begins with `=`, `+`, `-` or `@` is neutralised so it cannot run as a formula. | Intended. |

## Data API

| Symptom | Cause | Fix |
|---|---|---|
| 404 on every `/api/v1` path | `api_enabled` is `false`. | Switch it on and restart. |
| 401 | No `Authorization: Bearer …` header, or the token is not in `api_tokens`. | Check for whitespace and for a proxy that strips the header. |
| 429 | Too many failed attempts from this address. | Fix the token, wait `login_window_minutes`. |
| 400 on `/api/v1/report` | An unknown section in `s`. | `/api/v1/datasets` lists the section keys. |

## Behind a reverse proxy

| Symptom | Cause | Fix |
|---|---|---|
| The page loads without styles, links point to the wrong place | The application is served under a sub-path it does not know about. | Set `root_path` to the sub-path and let the proxy strip it (see [deployment.md](deployment.md)). |
| Scripts are blocked (browser console: Content-Security-Policy) | Something in front injects inline scripts — an analytics snippet, a "challenge" page. | Exclude this site from the injection; the policy is deliberate. |
| All sign-ins come from one address in the audit log | The proxy does not pass the client address, or uvicorn ignores it. | Send `X-Forwarded-For` and start uvicorn with `--proxy-headers`. |

## ETL replica

| Symptom | Cause | Fix |
|---|---|---|
| Pages are empty after switching to `analytics_source: replica` | The copy is not filled yet. | Leave `analytics_source` on `direct` with `etl_enabled: true` until the ETL rows on the System page show no backlog, then switch. |
| The replica is behind | A large backlog, or the passes fail. | Look for `etl pass ok` in the log; run `python -m app.etl` once to see the error directly. |
| "another ETL pass is running" on every pass | Another instance holds the lock, or (SQLite) a lock file was left by a killed process on a shared volume. | PostgreSQL: the advisory lock goes away with the connection — check for a stuck instance. SQLite: stop the instances and remove `etl.lock` next to the replica file. |
| Time saved shows "Estimated" although n8n has insights | A status, trigger, duration or retry filter is set, or the replica has not mirrored the totals yet (once an hour). | Clear those filters; see [analytics.md](analytics.md#time-saved). |
| Old rows are still masked the old way after a redaction change | Rows are masked when they are copied. | Delete the replica; it is rebuilt from what n8n still holds. |

## Dev stack

| Symptom | Cause | Fix |
|---|---|---|
| `verify.py` fails on "open executions listed" | The dev n8n container restarted and marked the seeded running executions as crashed. | `bash devstack/reseed.sh`. |
| The server ignores a code change | `serve.sh` does not reload. | Stop it and start it again. Do not `pkill uvicorn` inside WSL. |
| LDAP changes in `glauth.cfg` are ignored | GLAuth reads a private copy made by `up.sh`. | Run `devstack/up.sh` again. |

## FAQ

**Can the dashboard change anything in n8n?** No. The connection is opened read-only by the driver, sessions are
read-only, and the application refuses every statement that is not a read. See
[security.md](security.md#read-only-guarantee).

**Does it need its own database?** No. Sessions are signed cookies and every number is a query against n8n.
The ETL replica is optional.

**Does a workflow need a special node?** No. Nothing is installed in n8n.

**Which n8n versions and databases?** It is verified against the n8n 3.4.4 schema on PostgreSQL 16. The
schema is read at start-up, and analyses that need something a version lacks say "unavailable". SQLite as
the n8n database is experimental.

**Can I show each team only its own projects?** No. There are no roles and no scoping by project membership:
whoever may sign in sees everything. Limit who may sign in with `ldap_allowed_users`.

**Who started this execution?** n8n does not store that. Per-user figures are about the workflows a user
owns; editing activity comes from saved workflow versions.

**Can it send an e-mail or a chat message when something breaks?** Not by itself. Switch on the data API
and let a scheduler — cron, or an n8n workflow — read a dataset and send the message. Examples are in
[api.md](api.md#examples).

**Can one installation watch several n8n instances?** One installation reads one n8n database. Run one per
instance.

**Does it read credentials, or what flows through my workflows?** Credential data is never read, and neither
are node parameters. Execution payloads are read only to extract error messages, node timings and token
counters; item contents are shown only if `show_payload_preview` is on, and then masked. See
[security.md](security.md#what-is-read-and-what-never-is).

**Is the licence figure the one n8n bills?** It follows the counting rule in n8n's own code and, where n8n has
execution limits, shows n8n's own counter next to it. Confirm the rule and the period against your contract.

**Where do I report a number that looks wrong?** Note the page, the filters (copy the URL) and the dataset
name from the card's export link; [analytics.md](analytics.md) says how each number is calculated.
