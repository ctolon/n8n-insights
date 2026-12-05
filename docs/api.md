# Reports and the data API

## Reports page

**Reports** (sidebar, Platform) produces one file with every analysis, for the filters set on the page.

| Format | What you get |
|---|---|
| Excel | One workbook: a *Summary* sheet (filters, who generated it, a linked list of tables) and one sheet per table. |
| PDF | One document, a chapter per section: what each table is for, its charts, then the table. At most `report_max_rows` (200) rows per table. |
| HTML | One self-contained file with a table of contents: no scripts, no external requests; charts are inline SVG. Prints well. Same row limit. |
| CSV | A zip archive with one CSV file per table (`01_overview/kpis.csv`, …) and a `README.txt`. |

Sections: Overview, Workflows, Errors, Reliability, Performance, Dependencies, AI agents, Projects and users,
Roles and access, Resources, License usage,
Storage, and — opt-in because it is large — the raw Executions list. With no section chosen the standard set
(everything but Executions) is used. Excel and CSV hold the full tables, up to `export_max_rows` rows each.

A report runs each dataset exactly as its page does, so the numbers, sampling notes and masking are the same.
A table the connected n8n cannot provide is listed as "not included" with the reason; it never fails the
report. Reports are written to the audit log.

### Charts in PDF and HTML

The PDF and HTML report, and the PDF export of a single table, draw the charts the pages show for that table
(execution timeline, error rate, top lists, …) above it. They are drawn on the server as vector shapes from the
same, already masked rows, so they need no browser and show exactly what the table shows.

- A chart uses every row of its table, also when the table below it is cut at `report_max_rows`.
- They are static: no tooltips, no click-through. Bar charts over names show at most 30 bars and say so.
- Not drawn: the weekday × hour heatmap, the KPI sparklines and the version markers on timelines.
- Excel and CSV hold data only. Build charts there from the sheets.

The page also lists every table with its own CSV / Excel / PDF link.

## Data API (optional)

Off by default. When it is on, scripts can read every dataset and the combined report with a bearer token —
the building block for a scheduled mail, a chat alert or your own tooling. The dashboard itself sends nothing.

### Switching it on

```json
// config/config.json
{ "api_enabled": true }

// config/secrets.json
{ "api_tokens": "alerts:<token>,weekly-mail:<another token>" }
```

Create a token with `python -m app.config --token`. Each entry is `name:token`; the name labels the caller in
the audit log (`api:alerts`). Tokens must be at least 32 characters; with `api_enabled` and no token the
application refuses to start. To revoke a token, remove it and restart.

A token gives read access to everything a signed-in user sees, masked the same way. It does not open the
pages, and it cannot start an ETL pass. While `api_enabled` is `false` the `/api/v1` paths answer 404.

### Endpoints

All are `GET`, all take the same filter parameters as the pages (`range=24h|7d|30d|…`, or `range=custom&from=…&to=…`,
`workflow`, `project`, `status`, `mode`, `tag`, `owner`, …), and all need `Authorization: Bearer <token>`.

| Endpoint | Returns |
|---|---|
| `/api/v1/datasets` | The names and titles of all datasets, the report sections and the formats. |
| `/api/v1/datasets/{name}` | `{columns, rows, meta}` as JSON. With `format=csv`, `xlsx` or `pdf`: the same data as a file. |
| `/api/v1/report?fmt=xlsx\|pdf\|html\|csv&s=overview&s=errors` | The combined report; `s` repeats per section, none = the standard set. |

With `show_sql` on, `meta.sql` holds the statements behind the response. `rows` is a list of objects keyed by the `key` of each column; `meta.note` says when a number is sampled, and
`meta.unavailable` is set when the connected n8n cannot provide the dataset. What each dataset means:
[analytics.md](analytics.md). Paged datasets (`executions`) take `page` and `size`.

Errors: 401 without a valid token (repeated failures from one address are throttled, 429), 404 for an unknown
dataset or when the API is off, 400 for an unknown report section, 504 when a query times out.

### A response

```bash
curl -s -H "Authorization: Bearer $NI_TOKEN" "https://insights.example.com/api/v1/datasets/broken_now"
```

```json
{
  "columns": [
    {"key": "workflow", "label": "Workflow", "type": "text", "sens": "wfname", "link": "/workflows/{workflow_id}"},
    {"key": "streak", "label": "Consecutive failures", "type": "int", "sens": null, "link": null}
  ],
  "rows": [
    {"workflow": "Order sync", "workflow_id": "wf123", "streak": 7}
  ],
  "meta": {"title": "Workflows on a failure streak", "redacted": true}
}
```

The shape is always the same; the columns of each dataset are listed in [datasets.md](datasets.md) (the
example above is shortened). `meta.info` holds three sentences about the dataset — `what` it shows, how to `read`
it and `why` it matters — the text behind the "i" button of a card; `/api/v1/datasets` lists the same as `about`. `link` tells the interface where a cell leads and can be ignored by a script.

### Filters

| Parameter | Values |
|---|---|
| `range` | `1h` `6h` `24h` `3d` `7d` (default) `14d` `30d` `90d` `180d` `365d`, or `custom` with `from` and `to` (`2026-03-01` or `2026-03-01T08:00`, in the configured time zone) |
| `workflow` | Workflow id; repeat the parameter or separate ids with commas |
| `project`, `folder`, `owner`, `tag` | Ids as n8n has them; a folder includes its sub-folders |
| `status` | `success` `error` `crashed` `canceled` `running` `waiting` `new`, or `failed` (error + crashed) |
| `mode` | `trigger` `webhook` `manual` `retry` `error` … |
| `q` | Part of a workflow name |
| `active` | `1` or `0` |
| `retry` | `only` or `none` |
| `min_ms`, `max_ms` | Duration bounds in milliseconds |
| `grain` | `hour` `day` `week` `month` for time series |

An invalid value is ignored and the default applies; it is not an error.

### Paging

`executions` is paged: `page` (from 1) and `size`; `meta.total` is the number of matching rows.

```bash
curl -s -H "$T" "$URL/api/v1/datasets/executions?range=24h&status=failed&size=100&page=2"
```

With `format=csv` or `format=xlsx` the same call returns every matching row in one file, up to `export_max_rows`.

### Examples

```bash
T="Authorization: Bearer $NI_TOKEN"
curl -s -H "$T" "https://insights.example.com/api/v1/datasets/attention?range=24h"
curl -s -H "$T" "https://insights.example.com/api/v1/datasets/error_groups?range=7d&format=csv" -o errors.csv
curl -s -H "$T" "https://insights.example.com/api/v1/report?fmt=pdf&range=7d" -o weekly.pdf
```

A chat alert when the licence is nearly used up, run from cron (or from an n8n workflow with an HTTP Request
node and a Schedule trigger):

```python
import json, os, urllib.request

BASE, TOKEN, HOOK = os.environ["NI_URL"], os.environ["NI_TOKEN"], os.environ["SLACK_WEBHOOK"]

def get(path):
    req = urllib.request.Request(BASE + path, headers={"Authorization": f"Bearer {TOKEN}"})
    return json.load(urllib.request.urlopen(req, timeout=60))

kpi = {r["key"]: r["value"] for r in get("/api/v1/datasets/license_kpis")["rows"]}
if (kpi.get("used_pct") or 0) >= 80:
    text = f"n8n executions: {kpi['used_pct']:.0f}% of the limit used ({kpi['used']:,} of {kpi['limit']:,})."
    body = json.dumps({"text": text}).encode()
    urllib.request.urlopen(urllib.request.Request(HOOK, body, {"Content-Type": "application/json"}), timeout=30)
```

Useful datasets for alerts: `attention` (failure streaks, anomalies, new error types, silent workflows),
`broken_now`, `anomalies`, `license_kpis`, `license_limits`, `slo`. For a weekly mail, attach
`/api/v1/report?fmt=pdf&range=7d`.

A weekly PDF by mail, from cron:

```python
import os, smtplib, urllib.request
from email.message import EmailMessage

req = urllib.request.Request(os.environ["NI_URL"] + "/api/v1/report?fmt=pdf&range=7d",
                             headers={"Authorization": f"Bearer {os.environ['NI_TOKEN']}"})
pdf = urllib.request.urlopen(req, timeout=300).read()

msg = EmailMessage()
msg["Subject"], msg["From"], msg["To"] = "n8n weekly report", "n8n-insights@example.com", "team@example.com"
msg.set_content("The weekly n8n report is attached.")
msg.add_attachment(pdf, maintype="application", subtype="pdf", filename="n8n-weekly.pdf")
with smtplib.SMTP("smtp.example.com", 587) as smtp:
    smtp.starttls()
    smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
    smtp.send_message(msg)
```

The same from n8n itself, without any code: a *Schedule Trigger*, an *HTTP Request* node (`GET` the dataset
URL, header `Authorization` = `Bearer <token>` stored as a Header Auth credential), an *IF* node on the
value you care about (for example `{{ $json.rows.length > 0 }}` for `broken_now`), then a *Slack* or *Send
Email* node. Keep the alert workflow in a project of its own so its executions are easy to filter out.

Ideas for alert rules:

| Rule | Dataset | Condition |
|---|---|---|
| A workflow keeps failing | `broken_now` | any row |
| Something needs attention | `attention` | a row whose `level` is not `ok` (`value` is the count) |
| The execution limit is nearly used | `license_kpis` | the row whose `key` is `used_pct` has `value` ≥ 80 (KPI rows carry a `key` next to the listed columns) |
| A project hit its n8n limit | `license_limits` | a row with `blocked` > 0 |
| Unusual volume or failures today | `anomalies` | any row |
| An error type nobody has seen before | `error_groups` with `range=24h` | a row whose `state` is `new`, or `meta.new_groups` > 0 |

Check the exact column keys in [datasets.md](datasets.md) before relying on a condition.

### Notes

- Serve the API over HTTPS only; a token in a plain-HTTP request can be read on the wire.
- Responses are cached for `data_cache_seconds` like the pages; polling once a minute costs n8n little.
- The API is versioned in the path. Dataset names and column keys are the contract; new columns may be added.
