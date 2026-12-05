# n8n Insights

A **read-only** analytics dashboard for self-hosted n8n. It runs directly on the n8n database:
FastAPI + SQLAlchemy (read-only) + Jinja + plain JavaScript. No node has to be added to any workflow.

Inspired by the ideas in [giorgoskoufos/n8n-analytics](https://github.com/giorgoskoufos/n8n-analytics)
(error fingerprints, queue lag, silent-workflow detection, blast radius, deploy correlation). The code is
written from scratch and the architecture differs:

| | n8n-analytics | n8n Insights |
|---|---|---|
| Data path | mandatory ETL → SQLite | **the n8n database, directly** (ETL optional) |
| Sign-in | n8n users | **LDAP** (bind user or direct bind) with a list of allowed users; local users |
| Export | — | **CSV, Excel, PDF** for every table and chart; one combined report (Excel, PDF, HTML, CSV) |
| Integration | — | optional **read-only API** with bearer tokens, for alerts and scheduled mails |
| Sensitive data | — | **redaction** on screen and in exports |
| Source database | PostgreSQL only | PostgreSQL; SQLite (experimental) |

## Quick start

```bash
python -m venv .venv && . .venv/bin/activate && pip install .
cp config/config.example.json  config/config.json          # settings: time zone, LDAP, licence quota, ...
cp config/secrets.example.json config/secrets.json         # secrets: database URL, session key, LDAP password
chmod 600 config/secrets.json && python -m app.config      # validate and print what is in effect
uvicorn app.main:app_factory --factory --host 0.0.0.0 --port 8000
```

Container: `podman build -t n8n-insights . && podman run -p 8000:8000 -v ./config:/srv/config:ro -v ni-data:/srv/data n8n-insights`

Settings and secrets are separate classes read from separate JSON files; every value can also come from an
`NI_*` environment variable, which wins over the files. Reference: [docs/configuration.md](docs/configuration.md).

The application needs no database of its own: sessions live in a signed cookie and every analysis is a
query against n8n. The ETL replica is an opt-in extra.

## Documentation

| | |
|---|---|
| [User guide](docs/user-guide.md) | Filters, search, drill-down, exports |
| [Deployment](docs/deployment.md) | Database role, container, reverse proxy, LDAP, production checklist |
| [Configuration](docs/configuration.md) | Every setting, with complete examples |
| [Operations](docs/operations.md) | Logs and audit trail, backups, rotating secrets, load on n8n |
| [Troubleshooting and FAQ](docs/troubleshooting.md) | Symptom → cause → fix |
| [Security](docs/security.md) | Read-only guarantee, access, redaction, threat table |
| [Analytics](docs/analytics.md) | What each page shows and how each number is calculated |
| [Reports and data API](docs/api.md) | The combined report; reading data from scripts for alerts and mails |
| [Dataset reference](docs/datasets.md) | Every dataset and its columns (generated) |
| [Architecture](docs/architecture.md) · [Development](docs/development.md) | How it works; how to change it |

## Pages

- **Overview** — a "needs attention" strip (failure streaks, anomalies, new error types, regressions, silent
  workflows, executions running over an hour), KPIs with trend lines compared with the previous period,
  execution timeline by status, error rate with the previous period drawn behind it, p50/p95 duration, top
  failing and slowest workflows, duration distribution, weekday × hour heatmap, breakdown by trigger, open
  executions. Dashed vertical markers show when a workflow version was saved.
- **Workflows** — inventory including workflows that never ran, regressions and improvements against the
  previous period, workflows that went silent, and cleanup candidates (never-ran or long-idle workflows,
  unused credentials, disabled nodes); the workflow page adds error groups, incidents, node timings, versions
  and nodes.
- **Executions** — server-side paging and sorting, with the workflow, project and owner of every execution
  as links; the execution page shows a per-node trace and the error.
- **Error Intelligence** — failures are grouped by *what broke* (a fingerprint), not by message wording; each
  group is marked new or recurring against the previous period, and a stacked trend shows which groups grow;
  breakdowns by category, node, node type and workflow.
- **Reliability** — success-rate objective and error budget per workflow (`NI_SLO_TARGET`, 99 % by default),
  anomalies in the last 24 hours against the same weekday of the four previous weeks, incident history
  (three or more consecutive failures) with time to recover (MTTR), raw vs. after-retry error rate.
- **Insights** — node bottlenecks (slowest and most failing nodes, share of workflow time), AI token usage per
  model node, queue lag p50/p95/p99, true peak concurrency, error rate per version (deploy), execution
  metadata keys.
- **AI Agents** — n8n's agents: runs, failures, tokens and cost over time and per model; every agent with its
  state, the workflows and credentials it depends on and its run counters. Prompts, messages and errors are never read.
- **Dependencies** — which workflows use which credential or node type; community nodes.
- **Projects** — executions, failures, success rate, p95 and error budget per project (team projects and
  personal spaces), a stacked timeline by project, the same breakdown per workflow owner, and who saves
  workflow versions. A project name anywhere opens the **project page**: its members, workflows, metrics,
  error groups and executions.
- **Users** — n8n accounts with instance role, status, MFA, last activity, the workflows
  they own and the executions of those workflows; flags for disabled accounts that still own active
  workflows, accounts that never signed in or have been idle for 90+ days, and admins without MFA; team
  project membership. A user name opens the **user page**: the projects they can access, their API keys, and
  the workflows they own with their executions.
- **Roles & access** — n8n's instance, project, credential and workflow roles with their scopes and how often
  each is assigned; per account the sign-in method, project roles and the workflows and credentials in reach;
  per team project the members by role, with projects that hang on a single admin; API keys with owner,
  scopes and last use (never the key). Flags leftovers such as a disabled account that still holds an API key.
- **Resources** — what the instance holds besides workflows: credentials (owner, sharing, use; never the
  contents), data tables (definitions; never the rows), variables (names; never the values), community
  packages, and the totals per project.
- **License usage** — production executions in the current period against the execution limit. The limit
  is read from n8n (instance and per-project execution limits, with n8n's own usage and blocked counters);
  when n8n has none, the configured quota (`NI_LICENSE_EXECUTIONS`) is used. Shown: used, daily burn, projection to the end of the period, the day the quota runs
  out, consumption per project, workflow and trigger mode, and previous periods.
- **Reports** — every analysis in one file for the filters on screen: an Excel workbook (a sheet per table), a
  PDF, a self-contained HTML page or a zip of CSV files; plus a CSV / Excel / PDF link for every single table.
- **Storage** — table sizes, the workflows that fill the storage, growth rate and a 30-day projection.
- **System** — data source, schema capabilities, privacy settings, ETL status.

Charts are clickable: a time bucket opens the executions behind it (a failed segment adds the status
filter), a workflow bar opens that workflow.

**Filters** are the same on every page and live in the URL (shareable): time range (preset or custom),
workflow, name search, status, trigger, tag, project, owner, folder (with sub-folders), active/inactive, retries,
min/max duration, bucket size. Workflow, project and owner are type-to-search boxes. Exports are produced
with the filters on screen.

**Search** (`Ctrl K`, top bar) jumps to a workflow, project, user or execution id from any page.

The interface is dark by default; the switch in the top bar toggles a light theme. The sidebar collapses
to an icon rail (the choice is remembered) and becomes an off-canvas menu on phones. Pages can refresh themselves (30 s / 1 min /
5 min, off by default), applied filters show as removable chips, and tables have a quick row filter.

## SQL viewer (optional)

With `NI_SHOW_SQL=true` every table and chart gets a **SQL** button that shows the queries behind it with the
current filters written in, ready to copy into a SQL client for further analysis. Off by default.

## Data API (optional)

With `NI_API_ENABLED=true` and a token in `NI_API_TOKENS`, scripts read every dataset (JSON, CSV, Excel, PDF) and
the combined report under `/api/v1` — the base for a chat alert or a weekly mail. Off by default; the dashboard
itself sends nothing. See [docs/api.md](docs/api.md).

## Performance

- Responses are gzip-compressed; static files carry a content hash and are cached for a year.
- Identical dashboard queries are answered from memory for `NI_DATA_CACHE_SECONDS` (20 s by default, `0`
  turns it off). The cache is keyed by dataset and filters; the refresh button skips it.
- Widgets below the fold load when they come near the viewport, and widgets that share a dataset fetch it once.

## Read-only guarantee

No code path writes to the n8n database. No database role has to be created: any login works, n8n's own
included, because the application enforces read-only on its own connection:

1. the driver connection is flagged read-only (psycopg `read_only`; SQLite `mode=ro`);
2. sessions open with `default_transaction_read_only=on`; every transaction is `BEGIN READ ONLY`;
3. a guard inside the application rejects any statement other than `SELECT/WITH/SHOW`;
4. `statement_timeout` (30 s by default) protects the production database from long queries.

## Sensitive data

- **Never read:** `credentials_entity.data`, variable values, API keys, data table rows, agent definitions,
  messages and errors, user passwords, MFA secrets and personal settings, node
  parameters, execution item contents (only with `NI_SHOW_PAYLOAD_PREVIEW=true`, and then redacted).
- **User table:** only id, e-mail, name, instance role, disabled, MFA on/off, last activity and creation date
  are read; no other column is ever selected. Names and e-mails of n8n users are shown as stored; with
  `NI_REDACT_PERSONS=true` names show as initials and e-mail addresses are masked.
- **Redacted** (error messages, node and credential names, metadata): e-mail addresses, phone numbers,
  Turkish national ids (checksum-verified), IBANs, card numbers (Luhn), JWTs, Bearer/Basic tokens, passwords
  in URLs and `?token=`, `password=...`, known API-key formats, long hex strings, and JSON fields whose name
  looks sensitive. Extend with `NI_REDACT_EXTRA_KEYS` / `NI_REDACT_EXTRA_PATTERNS`.
- Exports contain exactly the redacted data shown on screen; CSV/Excel cells are neutralised against formula
  injection. Redaction is switched on or off for everyone with `NI_REDACTION_ENABLED`; the interface has no switch.
- Sign-in, sign-out, exports and raw views go to the `ni.audit` logger.

Redaction is pattern based: it catches known formats, not every piece of personal data in free text
(a plainly written full name, for example). Describe formats specific to your organisation with extra patterns.

## Optional ETL

`NI_ETL_ENABLED=true` keeps a narrow copy in the background (execution/workflow *metadata* and redacted error
summaries only; no parameters, payloads or credentials). With `NI_ANALYTICS_SOURCE=replica` the analyses read
the copy: n8n carries no analytics load and history that n8n prunes is kept. The copy uses n8n's own table and
column names, so the same analytics code runs on both sources. The copy is a SQLite file by default or a PostgreSQL
database (`NI_REPLICA_URL`). One-off run: `python -m app.etl`.

## Verification

`devstack/` builds a real n8n + PostgreSQL + GLAuth (LDAP) stack with podman:

```bash
bash devstack/up.sh && bash devstack/run_real_workflows.sh && bash devstack/prepare.sh
bash devstack/v.sh      # end to end: 383 checks (direct, SQLite replica, PostgreSQL replica)
bash devstack/t.sh      # unit tests
ruff check app tests devstack   # lint (configured in pyproject.toml)
bash devstack/serve.sh  # http://localhost:8765 (test accounts are listed at the top of serve.sh)
bash devstack/reseed.sh # replace the demo data
```

Verified against the n8n 3.4.4 / PostgreSQL 16 schema. The schema is reflected at start-up; analyses that
depend on a missing table or column report "unavailable" instead of failing (see the capability list on the
System page).

## Known limits

- In direct mode, Error Intelligence parses the newest `NI_ERROR_SAMPLE_LIMIT` (500) failures in the filter
  and says so on the page. The failures-by-workflow table is an exact count. In ETL mode every failure is parsed.
- Node bottlenecks and AI token usage read stored execution data, so they are sampled: the newest
  `NI_NODE_SAMPLE_PER_WORKFLOW` (20) executions of each workflow, at most `NI_NODE_SAMPLE_LIMIT` (400) per request.
  They need n8n to keep data for successful runs (`EXECUTIONS_DATA_SAVE_ON_SUCCESS=all`).
- Token usage is read from `tokenUsage` on AI model nodes. That reader is covered by unit tests and demo data,
  but has not been checked against a payload written by a real n8n AI run; model names and cost are not shown.
- “New” error groups are judged against the previous period of equal length, which is sampled too.
- Anomalies need at least two earlier weeks of history; cleanup's “never ran” means no execution is retained.
- n8n does not store who started an execution. “Per user” figures are the executions of the workflows a user
  owns (personal project); team-project workflows are attributed to the project, and editing activity comes
  from saved versions.
- License usage: the limit comes from n8n's execution limits when the instance has them, otherwise from the
  configuration. The licence certificate is not read (it holds no execution quota). The counting rule (every
  execution except the modes in `NI_LICENSE_EXCLUDED_MODES` and cancelled ones) should be confirmed with your contract. Periods
  that start before the oldest execution n8n still holds are lower bounds (marked “partial history”); the ETL
  replica keeps history that n8n prunes. License usage does not use n8n's `insights_*` totals; the Overview and the
  time-saved cards do (production executions only).
- When execution data is stored outside the database (`storedAt` = fs/s3) the error message cannot be read.
- There are no roles and no scoping by n8n project membership: everyone who can sign in sees everything. Who can
  sign in is limited with `NI_LDAP_ALLOWED_USERS`.
- On SQLite the time zone is applied as a fixed UTC offset (daylight-saving changes are not considered).
- The sign-in throttle is per process; with several workers, rate-limit at the reverse proxy as well.

## License

MIT — see [LICENSE](LICENSE). Use it, change it and redistribute it freely; keep the copyright notice.
The bundled Chart.js (`app/static/vendor/`) is MIT licensed as well. n8n is a trademark of its owner; this project
is not affiliated with or endorsed by n8n.
