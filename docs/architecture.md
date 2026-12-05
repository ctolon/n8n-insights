# Architecture

n8n Insights is one FastAPI process. It has no database of its own: sessions live in a signed cookie and
every analysis is a read-only query against the n8n database (or, optionally, against an ETL copy).

```
browser ──► FastAPI (app/main.py)
              │  pages:    Jinja templates with empty widgets
              │  data:     GET /api/data/{dataset}?filters   ──► dataset function ──► SQL ──► n8n database
              │  exports:  GET /export/{dataset}/{csv|xlsx|pdf}      (same function, same filters)
              │  report:   GET /report?fmt=xlsx|pdf|html|csv          (many datasets in one file)
              │  optional: GET /api/v1/...  with a bearer token       (the same datasets, for scripts)
              └─ optional: ETL thread ──► replica (SQLite/PostgreSQL) ◄── analyses when analytics_source=replica
```

## Design decisions

- **Query n8n directly.** No collector, no agent, no node in a workflow: the n8n database already holds what
  is needed. The price is that queries must be cheap and strictly read-only, which shapes the rest.
- **No database of its own.** Sessions are signed cookies and caches live in memory, so there is nothing to
  migrate or back up. The replica is an opt-in copy, not a requirement.
- **One contract for all data.** Pages, exports, the combined report and the API all call the same dataset
  function with the same filters, so they cannot disagree — and redaction is applied in exactly one place.
- **Schema by reflection.** The n8n tables are read at start-up and addressed by role; an analysis that needs
  something a version lacks reports "unavailable" instead of failing the page.
- **No front-end build.** Templates declare widgets, one JavaScript file draws them. A strict
  Content-Security-Policy is affordable because nothing is inline.

## Start-up

1. `Config` and `Secrets` are read and validated (`app/config.py`); a mistake stops the process with a message.
2. `AppState` opens the read-only engine to the n8n database, reflects the tables that exist and builds the
   redactor from the settings.
3. With the ETL enabled, the replica tables are created if missing and a background task starts the passes.
4. In replica mode a second read-only engine is opened on the copy and the analyses use that one.

## Request flow

1. A page route (`/`, `/workflows`, …) renders a template. The template only declares widgets:
   `data-widget="chart" data-src="timeline"`. No data is in the HTML.
2. `app/static/js/app.js` finds the widgets, fetches `/api/data/<dataset>` with the page's filters, and draws
   them (Chart.js for charts, plain DOM for tables, KPI tiles and heatmaps). Widgets below the fold load when
   they come near the viewport; widgets that share a dataset fetch it once.
3. `/api/data/{name}` looks the dataset up in the registry, builds a `Ctx`, runs the function, localises
   datetimes, redacts columns by their `sens` kind and returns `{columns, rows, meta}`.
4. `/export/{name}/{fmt}` runs the same function with the same filters and renders CSV, Excel or PDF — an
   export is always exactly what the screen shows.

## Modules

| File | Responsibility |
|---|---|
| `app/main.py` | App factory, routes, navigation, session, CSRF, security headers, data and export endpoints |
| `app/config.py` | `Config` and `Secrets`: JSON files + environment ([configuration.md](configuration.md)) |
| `app/state.py` | Process-wide state: engines, reflected schema, caches, filter options |
| `app/db.py` | Read-only engine with the statement guard; `Dia`, the dialect helper (time buckets, percentiles, time zones) |
| `app/schema.py` | Reflects the n8n tables that exist and exposes them by role (`S.ex`, `S.wf`, …); feature probes |
| `app/filters.py` | The global filter set, parsed once from the query string |
| `app/analytics/base.py` | `Col`, `Result`, the `@dataset` registry, `Ctx`, `run_dataset`, inventory and user directory loaders |
| `app/analytics/*.py` | The datasets, grouped by topic (see below) |
| `app/analytics/info.py` | What each dataset is for (`INFO`): the text behind a card's "i", in reports and in the API |
| `app/analytics/search.py` | Global search behind `/api/search` (workflows, projects, users, execution ids) |
| `app/n8ndata.py` | Parses n8n's execution payload format: error extraction, fingerprints, node timings, token counters |
| `app/redaction.py` | Pattern- and key-based masking of sensitive values |
| `app/auth.py` | LDAP (search-then-bind or direct bind) and local users; sign-in throttle |
| `app/exports.py` | CSV, Excel and PDF rendering |
| `app/charts.py` | Charts for PDF and HTML output, drawn on the server as shapes (inline SVG / ReportLab); `CHARTS` per dataset |
| `app/reports.py` | The combined report: sections, and one Excel / PDF / HTML / zip of CSV from many datasets |
| `app/etl.py` | Optional replica: tables, incremental copy, error parsing at rest |
| `app/analytics/value.py` | Time saved, and n8n's insights totals for the part of a range that is no longer stored |
| `app/templates/` | One template per page; `_w.html` holds the widget macros, `base.html` the shell and filters |
| `app/static/` | `js/app.js`, `css/app.css`, vendored Chart.js |

Dataset modules: `overview` (KPIs, timeline, heatmap), `health` (attention strip), `workflows`, `executions`,
`errors`, `reliability` (SLO, incidents, anomalies, cleanup), `nodes` (node timings, AI tokens), `insights`
(queue lag, concurrency, versions, credentials, storage), `people` (projects, owners, users), `license`,
`system`.

## Sign-in and session

`POST /login` checks the CSRF token and the throttle, then calls `authenticate()` (`app/auth.py`). For LDAP
with a bind user that is: the service account searches for one entry, the application binds as that entry
with the typed password, then the allowed-users list and the optional group are checked. On success the
session is cleared and a new signed cookie is issued, holding the login name, the display name, the e-mail
address and the time of sign-in — nothing else. Every page and data request reads the cookie; there are no
roles to evaluate.

## Filters

`Filters.from_query()` (`app/filters.py`) turns the query string into one object: a time window (preset or
custom, capped at `max_range_days`), id lists, a status set, and so on. `ctx.conds()` turns that object into
SQLAlchemy conditions for the reflected tables, so every dataset filters the same way. Invalid values fall
back to defaults rather than failing, which keeps shared links robust.

## The dataset contract

A dataset is a function registered by name:

```python
@dataset("project_stats", "Projects")
def project_stats(ctx: Ctx) -> Result:
    ...
    return Result(columns=[Col("project", "Project"), Col("total", "Executions", "int")], rows=rows, meta={})
```

- `Col(key, label, type, sens, link)` — `type` drives formatting (`int`, `num`, `ms`, `pct`, `datetime`,
  `bytes`, …); `sens` drives redaction (`text`, `json`, `person`, `wfname`); `link` makes the cell a link.
- `Result.meta` carries notes and chart hints (`note`, `series`, `markers`, `unavailable`). **Meta is not
  redacted automatically** — anything sensitive placed there must be redacted in the dataset.
- `Ctx` gives the connection, the reflected schema (`ctx.S`), the dialect helper (`ctx.dia`), the filters
  (`ctx.f`), ready-made WHERE conditions (`ctx.conds()`), the cached workflow inventory and user directory,
  and the settings.
- A dataset that needs a table or column the connected n8n does not have raises `Unavailable`; the widget
  shows "unavailable" instead of failing.

Because every widget, export and drill-down goes through this one contract, adding an analysis is: write the
function, drop a widget into a template.

## How an ETL pass works

The ETL is off by default. With `etl_enabled` a background thread runs a pass every `etl_interval_minutes`;
`python -m app.etl` runs one pass and exits. Only one pass runs at a time: a thread lock inside the process, plus a
lock file (SQLite replica) or a PostgreSQL advisory lock (PostgreSQL replica) across processes. A pass reads the n8n
database through the same read-only engine as the pages and writes only to the replica:

1. **Workflows** are upserted. Nodes are reduced to name, type and credential references, the settings to the two
   time-saved keys.
2. **Small tables** (projects, users, tags, folders, credentials without their data, roles, …) are mirrored whole.
3. **Workflow history** is copied incrementally by `createdAt`.
4. **Executions** are copied incrementally by id, `etl_batch_size` rows at a time and at most `etl_max_batches`
   batches per pass, so a first fill is spread over several passes. Executions of the last `etl_refresh_days` and
   those still open are read again, because their status changes after the first copy.
5. **Execution metadata** is copied incrementally.
6. **Error summaries**: for failed executions not yet parsed (`etl_error_batch` per pass) the payload is read, the
   error message, node and category are extracted, redacted and stored. The payload itself is not copied.
7. **n8n's insights totals** are mirrored at most once an hour; hourly rows older than a few days are stored by the
   day.

Where each step stopped is kept in `ni_sync_state` in the replica, so a pass continues where the last one ended and
a restart loses nothing. Executions are never deleted from the replica: that is how it keeps history n8n has pruned.
The replica uses n8n's table and column names, so the analyses run on it unchanged.

## Two sources: direct and replica

`ctx.conn` / `ctx.S` are the *analytics* source. In direct mode that is the n8n database. With
`analytics_source=replica` it is the ETL copy, which uses n8n's own table and column names so the same
dataset code runs on both. Payload-level reads (execution data for traces, node timings) always go to the
n8n database through `ctx.src` / `ctx.SS`.

SQL is written with SQLAlchemy Core and the `Dia` helper so it runs on PostgreSQL and SQLite.

## Reports and the data API

`/report` collects the datasets of the chosen sections (`SECTIONS` in `app/reports.py`), each through the
same `load_dataset()` the pages use, and renders them into one Excel workbook, PDF, HTML file or zip of CSV
files. A dataset that is unavailable or fails is listed with the reason; the report still completes.

`/api/v1/…` exists only when `api_enabled` is set. It resolves a bearer token to a caller name and then
calls the very same response functions as `/api/data`, `/export` and `/report` — there is no second
implementation to keep in step, and no way for the API to return something a page would not.

## Errors

| Situation | Behaviour |
|---|---|
| A table or column is missing | The dataset raises `Unavailable`; the card says why. |
| A query times out | 504 with "The query timed out; narrow the range." |
| Any other database error | 500 with a generic message; the traceback goes to the log, never to the browser. |
| An unknown dataset, workflow, project, user or execution | 404. |
| Not signed in | Pages redirect to the sign-in form; data endpoints answer 401. |

## Caching

| Cache | Lifetime | Holds |
|---|---|---|
| Response cache | `data_cache_seconds` (20 s) | Dataset responses, keyed by dataset and filters |
| State cache | `cache_ttl_seconds` (60 s) | Workflow inventory, user directory, filter options |
| Error / node caches | process lifetime (LRU) | Parsed errors and node statistics per execution id — a finished execution never changes |

The refresh button sends `Cache-Control: no-cache` and skips the response cache.

## Front end

Plain JavaScript, no build step. The Content-Security-Policy allows no inline scripts or styles, so behaviour
is declared with `data-*` attributes and styling with classes. Static files are served with a content hash
in the URL and cached for a year.

## Source tree

```
app/
  main.py            routes, navigation, session, CSRF, headers; data, export, report and API endpoints
  config.py          Config + Secrets, files and environment, validation
  state.py           engines, reflected schema, caches, the redactor
  db.py              read-only engine, statement guard, Dia (dialect helper)
  schema.py          n8n tables by role, feature probes
  filters.py         the shared filter set
  auth.py            LDAP and local sign-in, allowed users, throttle
  redaction.py       masking by pattern, key and column kind
  n8ndata.py         n8n execution payloads: errors, fingerprints, node timings, tokens
  exports.py         one dataset as CSV, Excel or PDF
  charts.py          charts for PDF and HTML, drawn without a browser
  reports.py         many datasets as one file
  etl.py             the optional replica
  analytics/         the datasets, one module per topic; base.py holds the contract
  templates/         one page each; _w.html has the widget macros, base.html the shell
  static/            js/app.js, css/app.css, vendored Chart.js
config/              example config and secrets files
devstack/            throwaway n8n + PostgreSQL + LDAP, demo data, end-to-end verification
tests/               unit tests
docs/                these pages
```
