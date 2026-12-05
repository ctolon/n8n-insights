# Development

## Dev stack

`devstack/` builds a throwaway n8n + PostgreSQL + GLAuth (LDAP) stack with podman, in one pod
(`n8n-insights-dev`: PostgreSQL on 55432, n8n on 55678, LDAP on 53893). The scripts expect a virtualenv at
`~/.venvs/n8n-insights` (`pip install -e '.[dev]'`). On Windows, run them inside WSL.

```bash
bash devstack/up.sh                  # start the pod
bash devstack/run_real_workflows.sh  # run a few real workflows in n8n (real payloads to parse)
bash devstack/prepare.sh             # seed demo data, check the dev LDAP
bash devstack/serve.sh               # http://localhost:8765
bash devstack/reseed.sh              # replace the demo data
```

The dev configuration is `devstack/config.json` and `devstack/secrets.json` (`devstack/env.sh` points
`NI_CONFIG_FILE` / `NI_SECRETS_FILE` at them). Test accounts are listed at the top of `devstack/serve.sh`.
All values there are for the throwaway stack only.

The server does not reload: stop and start `serve.sh` after a Python or template change.

## Checks

Run all three before calling a change done.

```bash
ruff check app tests devstack   # lint
bash devstack/t.sh              # unit tests (no services needed)
bash devstack/v.sh              # end to end against the dev stack: direct mode, then a SQLite and a PostgreSQL replica
```

`devstack/verify.py` drives the real app through a test client: read-only guarantees, sign-in, every dataset
and page, the allowed-users list, exports, and a leak check — a list of planted secrets (`FORBIDDEN`) must never
appear in any response.

What the end-to-end run covers, in order: the read-only guarantees (connected with n8n's own login, a write is
refused by the guard and by the driver session; no statement sent to n8n selects a secret column), sign-in (wrong password, injection, allowed users, required group, CSRF), every
dataset under eight filter combinations with the leak check, numbers compared with independent SQL counts,
every page, drill-down and search, the combined report in all four formats, the data API, exports, and the
same again on the SQLite replica after an ETL pass.

Unit tests (`tests/`) need no services: redaction patterns, payload parsing, configuration loading and its
error messages, the statement guard, exports, the report renderers, licence periods.

A UI change is also looked at in a browser, at desktop width and at 375 px, in both themes.

## Documentation

- Prose pages are written by hand. A change in behaviour updates the page that describes it in the same
  change: a setting → `configuration.md` (a test enforces it), a dataset → `analytics.md`, an operational
  fact → `operations.md`, a new failure mode → `troubleshooting.md`.
- `datasets.md` is generated: `bash devstack/docs.sh` runs every dataset against the dev stack and writes the
  columns it returns. Run it after adding a dataset or changing columns.
- Everything is English and addressed to the reader who will act on it. Say what was sampled or estimated.

## Conventions

- Everything in the project is English: UI, code, comments, docs, demo data.
- The app never writes to the n8n database. Only `devstack/seed_demo.py` writes, and only to the dev database.
- SQL is SQLAlchemy Core through the reflected schema (`ctx.S`) and the `Dia` helper, so it runs on
  PostgreSQL and SQLite. No raw dialect-specific SQL in datasets.
- No `SAVEPOINT` / `begin_nested()` on read-only engines — the guard refuses it. For an optional read that
  may fail, use a separate connection.
- No inline scripts or styles (CSP). Behaviour goes through `data-*` attributes, styling through classes.
- No front-end build step and no new runtime dependency without a strong reason.
- Line length 130; lint rules in `pyproject.toml`.
- Prefer a small honest note in `meta.note` ("sampled: …") over a number that looks exact and is not.

## Add a dataset

1. Write the function in the fitting `app/analytics/*.py` module:

   ```python
   @dataset("slow_starts", "Slow starts")
   def slow_starts(ctx: Ctx) -> Result:
       ex = ctx.S.ex
       if not ctx.S.has("ex.createdAt"):
           raise Unavailable("this n8n version does not record createdAt")
       stmt = select(ex.c.workflowId, func.count().label("total")).where(*ctx.conds()).group_by(ex.c.workflowId)
       rows = [{"workflow_id": str(r.workflowId), "workflow": ctx.wf_name(r.workflowId), "total": r.total}
               for r in ctx.conn.execute(stmt)]
       return Result([Col("workflow", "Workflow", sens="wfname", link="/workflows/{workflow_id}"),
                      Col("total", "Executions", "int")], rows)
   ```

2. Mark every column that can hold sensitive text with `sens` (`text`, `json`, `person`, `email`, `wfname`). Redact
   by hand anything sensitive you put in `meta`.
3. New module? Import it in `app/analytics/__init__.py`.
4. Add a check to `devstack/verify.py`. To have it in the combined report, add its name to a section in
   `SECTIONS` (`app/reports.py`).
5. Say what it is for in `INFO` (`app/analytics/info.py`): what it shows, how to read it, why it matters. A test
   fails when a dataset has no entry. This text is the "i" of the card, the line above the table in a report and
   `about` in the data API.
6. Document it in [analytics.md](analytics.md).

`ctx.conds()` returns the WHERE conditions for the current filters; `ctx.conds(start=…, end=…)` for another
window (previous period), `status=False` to ignore the status filter.

## Add a widget or page

Widgets are declared in templates with the macros in `app/templates/_w.html`:

| Widget | Use |
|---|---|
| `kpis` | Tiles from the first row of a dataset; a tile can carry a `note`. |
| `chart` | Line, bar, stacked bar or `donut` (a ring with a list of values and shares; `palette='state'` colours execution states). `data-series` lists the columns (or `auto` to take `meta.series`). |
| `table` | Sortable table with a quick row filter and export buttons. |
| `heatmap`, `attention` | Weekday × hour grid; the attention strip. |

Which filters a page offers is set in `filter_sets` in `app/main.py` (template name → field names and an optional
note under the bar); a page that is not listed gets every execution filter. A card gets its own filters with `controls='param|Label|options;…'` on the `chart` / `table` macro
(`data-controls` on a hand-written card). `options` is `value:Text,value:Text` (the first is the default and sends
nothing), `@modes`, `@statuses`, or `@ds:<dataset>:<value key>:<label key>` to list what another dataset returns.
The choice is sent as a query parameter of that card's requests and exports, so the dataset must read it (a filter
field such as `mode` or `status`, or `ctx.args`). Ranked bar charts get a *Show: top N* control by themselves.
Table filters need nothing: the script
offers a drop-down for every text, yes/no or list column whose values repeat.

A widget is one macro call: `{{ chart('timeline', 'Executions', 'stacked', 'bucket', 'auto', click='bucket') }}`
(dataset, title, kind, x column, series). The macro renders its arguments as `data-*` attributes.

Chart options: `data-prev="key:Legend"` draws a dashed previous-period line, `data-markers="1"` draws
`meta.markers`, `data-click="bucket"` / `"bucket:failed"` / `"/workflows/{workflow_id}"` makes it clickable,
`data-sort` and `data-top` order and limit bars.

A chart that should also appear in the PDF / HTML report and in the PDF export is repeated in `CHARTS`
(`app/charts.py`) under its dataset, with the same series string as the template. That module draws it on the
server; keep the two declarations in step.

A table opens with 25 rows per page (`page=` in the macro sets another first size); the reader can switch to 25,
50, 100 or All.

For a new page: add the template, a route in `app/main.py`, and an entry in `NAV`. Check it at 1500 px and 375 px wide, in both themes.

## Add a setting

See [configuration.md](configuration.md#adding-a-setting). A test fails when a setting is missing from the
reference.

## Support a new n8n table

1. Add its role to `TABLES` in `app/schema.py` (and a feature probe if analyses depend on it).
2. Select named columns only. If the table has a column that must never be read (a secret, a value, free text),
   add it to `NEVER_SELECTED` in `devstack/verify.py`, which checks every statement sent to n8n.
3. If replica mode should have it, add it to the ETL (`app/etl.py`), storing only what the analyses need and
   masking personal data at rest.
4. Seed it in `devstack/seed_demo.py` and cover it in `devstack/verify.py`.
