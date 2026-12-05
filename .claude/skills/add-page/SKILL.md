---
name: add-page
description: Add a page or widgets to the n8n Insights UI - template, route, navigation, chart and table options, responsive check. Use when asked for a new page, chart, table or KPI row.
---

# Add a page or widget

Pages hold no data: a template declares widgets, `app/static/js/app.js` loads `/api/data/<dataset>` and
draws them. Look at `app/templates/projects.html` for a compact, current example.

## Page

1. Template in `app/templates/<page>.html`, extending `base.html`, using the macros in `_w.html`.
2. Route in `app/main.py` next to the other page routes; add the page to `NAV` in the right group with an
   icon name that exists in `_w.html`. Every page is open to everyone who is signed in.
3. A page that should ignore the time filter (like License usage) hides the filter bar in its template.

## Widgets

| Widget | Shows |
|---|---|
| `kpis` | Tiles from the first row of a dataset; a column can supply a `note` line |
| `chart` | Line, bar or stacked bar over a dataset |
| `table` | Sortable table with row filter and CSV/Excel/PDF buttons |
| `heatmap` | Weekday by hour grid |
| `attention` | The signal strip on the Overview |

A widget is one macro call, for example
`{{ chart('project_stats', 'Failures by project', 'hbar', 'project', 'failed:Failures:critical', top=10, click='/errors?project={project_id}') }}`
(dataset, title, kind, x column, series as `key:Label:colour`). The macro arguments below are rendered as
`data-*` attributes, which is what `app.js` reads.

Chart attributes: `data-series` (column keys, or `auto` to use `meta.series`), `data-prev="key:Legend"`
(dashed previous-period line), `data-markers="1"` (vertical markers from `meta.markers`), `data-click`
(`bucket`, `bucket:failed`, or a link template such as `/workflows/{workflow_id}`), `data-sort`, `data-top`.

## Rules

- No inline script, style or event handler (CSP). New behaviour goes into `app.js`, new looks into `app.css`
  using the existing variables.
- One y-axis per chart. A legend for two or more series. Status colours only for status.
- English labels that say what the number is; keep KPI labels short enough for the narrow tiles.

## Check

Restart the server, open the page at about 1500 px and at 375 px, in dark and light theme: no widget stuck
loading, no console error, no horizontal page scroll. Add the page to the page checks in
`devstack/verify.py` and to the Pages list in `README.md`. Then run the `verify` skill.
