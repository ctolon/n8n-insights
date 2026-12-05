# n8n Insights

Read-only analytics dashboard for self-hosted n8n. FastAPI + SQLAlchemy Core (read-only) + Jinja + plain
JavaScript, querying the n8n database directly. No database of its own; an ETL replica is optional.

Full docs are in `docs/` — read the relevant page before a non-trivial change:
`architecture.md` (how it fits together), `configuration.md` (every setting), `security.md`,
`analytics.md` (what each number means), `api.md` (reports, the optional data API), `development.md` (how to
add things), `deployment.md`, `operations.md`, `troubleshooting.md`, `user-guide.md`. `datasets.md` is generated
(`bash devstack/docs.sh`) — never edit it by hand; rerun the script after changing a dataset's columns.

## Hard rules

1. **Never write to the n8n database.** No INSERT/UPDATE/DELETE/DDL from `app/` against the source engine.
   The only writer in the app is the ETL, to its own replica. Only `devstack/seed_demo.py` writes to n8n
   tables, and only in the throwaway dev database.
2. **Never read secrets from n8n**: `credentials_entity.data`, user password / MFA secret / recovery codes /
   personal settings, node parameters, the licence certificate (from `settings` only the execution-limit row),
   variable values, API keys, data table rows, agent definitions / messages / error texts, sign-in provider ids.
   No database role stands in the way (the app must work with n8n's own login), so this rests on the code:
   select named columns, never `select(table)`, and list a new forbidden column in `NEVER_SELECTED` (`devstack/verify.py`).
3. **Everything that can hold sensitive text is redacted on the server.** Every `Col` carrying free text,
   names or JSON declares `sens`. `Result.meta` is not redacted automatically.
4. **Secrets stay in `Secrets`** (`app/config.py`, `SecretStr`). Never log, print, return or template a
   secret value; unwrap with `.get_secret_value()` only at the point of use. Never read or edit
   `config/secrets.json` or `.env`.
5. **Everything in the project is English** — UI, code, comments, docs, demo data — whatever language the
   conversation is in.

## Layout

| Path | What |
|---|---|
| `app/main.py` | App factory, routes, `NAV`, data/export endpoints |
| `app/config.py` | `Config` (settings) and `Secrets`; JSON files + `NI_*` environment |
| `app/analytics/base.py` | `Col`, `Result`, `@dataset`, `Ctx`, `run_dataset` |
| `app/analytics/*.py` | Datasets by topic |
| `app/db.py`, `app/schema.py` | Read-only engine + statement guard, `Dia` dialect helper; reflected n8n schema by role |
| `app/n8ndata.py`, `app/redaction.py` | n8n payload parsing; masking |
| `app/exports.py`, `app/reports.py` | Single-table exports; the combined report (`SECTIONS`) |
| `app/charts.py` | Charts in PDF / HTML output, drawn on the server; `CHARTS` repeats the charts the templates declare |
| `app/etl.py` | Optional replica |
| `app/templates/`, `app/static/` | Pages (`_w.html` = widget macros), `js/app.js`, `css/app.css` |
| `config/*.example.json` | Example config and secrets files |
| `devstack/` | Throwaway n8n + PostgreSQL + LDAP stack, seed data, end-to-end verification |
| `tests/` | Unit tests |

## Commands

The Python environment and the dev stack live in WSL (`~/.venvs/n8n-insights`, podman). From Windows, wrap
commands: `wsl -- bash -lc "cd '<project path under /mnt/c>' && <command>"`.

```bash
ruff check app tests devstack   # lint
bash devstack/t.sh              # unit tests
bash devstack/v.sh              # end to end (needs the dev stack): direct mode + SQLite and PostgreSQL replicas
bash devstack/serve.sh          # http://localhost:8765 — no auto-reload, restart after changes
python -m app.config            # validate configuration, print what is in effect (secrets masked)
```

A change is done when all three checks pass, and UI changes have been looked at in a browser at desktop and
375 px width. Say plainly what was and was not verified.

## How the code works (short)

- A page template only declares widgets (`data-widget`, `data-src`). `app.js` fetches
  `/api/data/<dataset>` with the page filters and draws them. Exports call the same dataset.
- A dataset is `@dataset(name, title)` on a function `(ctx: Ctx) -> Result`. Use `ctx.S`
  (tables by role), `ctx.dia` (portable SQL helpers), `ctx.conds()` (filter conditions),
  `ctx.inventory()` / `ctx.directory()` (cached workflows / users). Raise `Unavailable` when the connected
  n8n lacks a table or column.
- SQL must run on PostgreSQL and SQLite: SQLAlchemy Core + `Dia`, no dialect-specific raw SQL.
- The statement guard refuses everything but SELECT/WITH/SHOW — including `SAVEPOINT`. Do not use
  `begin_nested()`; for an optional read that may fail, open a separate connection.
- CSP forbids inline scripts and styles. Use `data-*` attributes and CSS classes.
- `show_sql` (optional) returns the statements a dataset ran as `meta.sql`, collected in `app/db.py` by an engine
  event. It only displays SQL; never add a way to execute SQL that comes from the browser.
- `/api/v1` (optional, bearer tokens) serves the same datasets through the same code path as the pages: never give
  it data, or an unredacted view, that a page does not have. It stays read-only.
- No roles: whoever signs in sees everything. Access is decided at sign-in (`ldap_allowed_users`). Redaction is
  on or off for everyone through `redaction_enabled`; never add a per-request or per-user way around it.

## Conventions

- Keep it simple: no new runtime dependency, no front-end build step, no abstraction for one caller.
- Line length 130. Comments explain why, not what.
- Sampled or estimated numbers say so in `meta.note`.
- A new setting goes in `Config` or `Secrets` **and** in `docs/configuration.md` (a test enforces it).
- A new dataset gets a check in `devstack/verify.py`, an entry in `INFO` (`app/analytics/info.py`, a test enforces it)
  and a line in `docs/analytics.md`; then regenerate `docs/datasets.md`.
- A change in behaviour updates the doc page that describes it in the same change (see `docs/development.md`).
- A new n8n table: role in `app/schema.py`, ETL if the replica needs it. Nothing is set up in the n8n database.

## Gotchas

- n8n does not store who started an execution; "per user" means "workflows the user owns".
- Read-only is enforced on the connection (driver flag, session setting, statement guard), never by a database role:
  do not add a role or grant file, and do not make a feature depend on one. A DBA may still hand the app a restricted
  login, so optional reads go through `resources.read(..., optional=True)`, which uses its own connection.
- n8n creates a service account (`user.kind = 'service'`) per agent; do not count or flag those as people.
- Restarting the dev n8n container marks seeded running executions as crashed — run `devstack/reseed.sh`.
- Do not `pkill uvicorn` inside WSL; stop the serve task instead.
- `.claude/` holds project rules, skills, agents and hooks; see `.claude/README.md`.
