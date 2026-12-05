# Analytics reference

What each page shows, which dataset feeds it, and how the numbers are calculated. Every dataset is available
as JSON at `/api/data/<name>` and as a file at `/export/<name>/<csv|xlsx|pdf>`, with the same filters.
The columns of every dataset are listed in [datasets.md](datasets.md); how to use the pages is in
[user-guide.md](user-guide.md).

## Terms used everywhere

| Term | Meaning |
|---|---|
| Failed | Status `error` or `crashed`. |
| Error rate | Failed ÷ finished executions in the filter. |
| Duration | `stoppedAt − startedAt`; p50/p95 are percentiles over finished executions. |
| Previous period | The window of equal length immediately before the selected range. |
| Bucket | Hour, day, week or month — chosen from the range unless `grain` is set. Buckets use the configured time zone. |
| Production execution | Any execution whose mode is not excluded (see [License usage](#license-usage)). |

## Filters

Shared by every page and kept in the URL, so a filtered view can be shared or exported as is.

| Parameter | Values |
|---|---|
| `range` | `1h` `6h` `24h` `3d` `7d` (default) `14d` `30d` `90d` `180d` `365d`, or `custom` with `from` / `to` |
| `workflow` | workflow id; repeatable |
| `q` | part of a workflow name |
| `status` | `success` `error` `crashed` `canceled` `running` `waiting` `new`, or `failed` (= error + crashed) |
| `mode` | trigger mode: `trigger` `webhook` `manual` `retry` `error` … |
| `tag`, `project`, `folder`, `owner` | ids; a folder includes its sub-folders; an owner is the user whose personal project holds the workflow |
| `active` | `1` or `0` |
| `retry` | `only` (retry attempts) or `none` (first attempts) |
| `min_ms`, `max_ms` | duration bounds |
| `grain` | `hour` `day` `week` `month` |

The longest range is `max_range_days` (400).

## Overview

| Widget | Dataset | Notes |
|---|---|---|
| Needs attention | `attention` | Six signals: failure streaks, unusual activity, new error types, regressions, silent workflows, executions open for over an hour. Each links to its detail. |
| Key metrics | `kpis` | Totals with the change against the previous period and a trend line. |
| Timeline, error rate, duration | `timeline` | Stacked by status; the previous period is drawn dashed behind the current one. Dashed vertical markers are saved workflow versions. |
| Top failing / slowest | `workflow_stats` | |
| Duration distribution | `duration_hist` | |
| Weekday × hour | `heatmap` | |
| By trigger / status | `by_mode`, `by_status` | |
| Open executions | `live` | Running, waiting and new, right now. |

Charts are clickable: a time bucket opens the executions behind it (a failed segment adds the status filter);
a workflow bar opens that workflow.

## Workflows

| Dataset | What it is |
|---|---|
| `inventory` | Every workflow, including those that never ran: project, owner, folder, tags, node count, last run. |
| `regressions` | Error rate, p95 and volume against the previous period. Workflows with fewer than 5 runs in both periods are left out. |
| `broken_now` | Workflows whose most recent runs all failed. |
| `silent` | Active workflows that missed their own rhythm: silent for longer than 3 × the p95 gap between their runs (30-day lookback, manual runs ignored). |
| `cleanup` | Never-ran or long-idle workflows, credentials no workflow uses, disabled nodes. "Never ran" means no execution is retained. |

The workflow page adds its error groups, incidents, node timings, versions and node list.

## Executions

`executions` is paged and sorted on the server. Each row names its workflow, project and owner, and each
of them links to its own page. The execution page (`execution_trace`) shows one row per node
run with status and duration, plus the extracted error.

## Error Intelligence

Errors are read from the stored execution payload and grouped by **fingerprint**: the message with volatile
parts (ids, numbers, URLs, timestamps) normalised, combined with the node type and error class. Two failures
with different order numbers in the message land in the same group.

| Dataset | What it is |
|---|---|
| `error_groups` | Groups with count, affected workflows, first/last seen, and **new** or **recurring** against the previous period. |
| `error_trend` | The four largest groups over time, the rest as "other". |
| `error_categories`, `error_nodes`, `error_node_types` | Breakdowns of the same sample. |
| `error_workflows` | Failures per workflow — an exact count, not sampled. |
| `error_list` | The most recent failures. |

In direct mode the newest `error_sample_limit` (500) failures in the filter are parsed, and the page says so.
With the ETL replica every failure is parsed once and stored.

## Reliability

| Dataset | Calculation |
|---|---|
| `slo` | Per workflow: success rate against `slo_target`. Error budget = the failures the target allows in the range; "budget used" = actual failures ÷ allowed. |
| `incidents` | An incident is 3 or more consecutive failures of one workflow. It ends at the next success; that gap is the time to recover. |
| `recovery` | Incidents and mean time to recover (MTTR) per workflow. |
| `anomalies` | The last 24 hours against the same weekday window of the 4 previous weeks: volume, error rate and duration well outside that baseline. Needs at least two earlier weeks. |
| `reliability` | Raw error rate vs. the rate after retries: a failure whose retry succeeded does not count in the second. |
| `reliability_kpis` | The headline numbers of the page. |

## Insights

| Dataset | What it is |
|---|---|
| `node_perf` | Per node: average, p95 and max time, share of its workflow's time, how often it failed. **Sampled**: the newest `node_sample_per_workflow` (20) executions per workflow. Needs n8n to keep data for successful runs. |
| `ai_usage` | Token counters n8n recorded on AI model nodes, per node; the range estimate multiplies tokens per sampled execution by executions in the range. Prompts and completions are not read. |
| `queue_lag`, `queue_lag_by_mode` | Time between `createdAt` and `startedAt`: p50/p95/p99. |
| `concurrency` | True peak of simultaneously running executions per bucket. |
| `deploys` | Error rate per saved workflow version. |
| `exec_metadata` | Keys written with n8n's execution-data node, with counts. |
| `time_saved`, `time_saved_kpis`, `time_saved_timeline` | Hours saved per workflow, in total and over time. See below. |
| `insights_history` | n8n's own long-term totals per period, next to the executions still stored. See below. |

### Time saved

n8n lets a workflow state how much manual work one successful production run replaces: a fixed number of minutes
in the workflow settings, or "dynamic", where Time Saved nodes inside the workflow add up per run. The number comes
from one of two places, and every card says which in its note:

- **n8n's insights totals** (`insights_by_period`, `insights_raw`), when the connected n8n has them and no
  status, trigger, duration or retry filter is set. This is the figure n8n's own Insights page shows; it covers
  dynamic workflows and survives execution pruning.
- **An estimate** otherwise: successful executions in the range (without the modes in `license_excluded_modes`)
  × the fixed minutes set on the workflow. Dynamic workflows show no value in the estimate.

Workflows without a time-saved setting are listed with their runs and no value.

### Long ranges and n8n's insights totals

n8n prunes old executions but keeps totals per workflow: by the hour for 90 days, by the day up to 180 days, by
the week after that. When the chosen range starts before the oldest stored execution, `kpis` and `timeline` on the
Overview take the part before that point from these totals (executions, failures, average duration) and say so in
the card's note. `insights_history` shows the totals on their own.

Limits, stated on the cards as well:

- The totals hold **production executions only** (no manual or test runs) and only success / failure; canceled,
  waiting and running executions are not in them.
- They record the workflow, nothing else, so they are left out as soon as a status, trigger, duration or retry
  filter is set. Workflow, project, owner, tag and folder filters work.
- No percentiles, no error details and no per-node numbers exist for that part of the range: every other card
  covers the stored executions only.
- Weekly totals are placed in the bucket of the week's first day.

## Dependencies

`credential_usage` (which workflows use which credential — the blast radius of a rotation or outage) and
`node_usage` (node types, including community nodes). Names and types only.

## Projects

Dataset module `people`. A workflow belongs to one project; a personal project is shown as "Personal · owner".

| Dataset | What it is |
|---|---|
| `project_stats` | Workflows, executions, failures, success rate, p95 and error budget per project. |
| `project_timeline` | Executions (or failures) per bucket, stacked by the largest projects. |
| `owner_stats` | The same measures per owner: the person for personal projects, the team for team projects. Flags owners whose account is disabled. |
| `editors` | Saved versions per author, from workflow history. |

**Project page** (`/projects/<id>`, opened from any project name): type, member count, workflows, the key
metrics, timeline, busiest workflows, workflow list, error groups, executions and members of that one project,
and its resources: credentials, agents, data tables and variables.

## Users

| Dataset | What it is |
|---|---|
| `users` | Accounts with instance role, kind (person or service account), status, MFA, last activity, idle days, owned workflows and the executions of those workflows. |
| `project_members` | Members of team projects with their project role. With `user=<id>`: every project that user can access, personal space included. |

**User page** (`/users/<id>`, opened from any user name): account facts, the projects the user can access
with the role in each, their API keys, and the metrics, workflows and executions of the workflows the user owns.
Roles, scopes and reach are on the Roles & access page.

## Roles & access

Dataset module `access`. Read from n8n's own role tables (`role`, `role_scope`), memberships and shares — not
a copy of the role names in the dashboard, so custom roles appear as n8n defines them. Current state: the time
range does not apply.

| Dataset | What it is |
|---|---|
| `instance_roles` | Accounts per instance role: active, disabled, active without MFA, service accounts. |
| `user_access` | Per account: instance role, sign-in method (e-mail, LDAP, SAML … as n8n recorded it), MFA, team projects and the role in each, how many it administers, and the workflows and credentials in the projects it belongs to. Owners and admins reach every project. Flags: disabled accounts that still hold an API key or a team membership, admins without MFA. |
| `project_access` | Per team project: members by project role (admin, editor, viewer, other). Flags: no admin, a single admin, every admin disabled, disabled members. |
| `roles` | Every role — instance, project, credential, workflow; built in or custom — with the number of scopes it grants and how often it is assigned (accounts, project memberships, credential shares or workflow shares). `type=` narrows it. |
| `role_scopes` | One row per permission of a role, split into resource and action. `role=<slug>` shows one role. |
| `api_keys` | n8n public-API keys: owner, label, scopes, created, last used, idle days. Flags: owner disabled, never used, unused for 90+ days. `user=<id>` shows one person's keys. |

"Credentials in reach" counts the credentials owned by or shared with the projects an account belongs to; what
the account may do with them depends on its role (see `role_scopes`). A **service account** is an account n8n
creates for an agent: it never signs in, so it is not flagged as "never signed in" and is not counted as a seat.

## Resources

Dataset module `resources`. What the instance holds besides workflows. Current state: the time range does not
apply. On a project page the same tables are limited to that project.

| Dataset | What it is |
|---|---|
| `resource_kpis` | Counts: workflows, credentials, data tables, variables, agents, team projects, users, folders, tags, community packages, API keys. |
| `resource_projects` | Per project: workflows, credentials owned and shared in, data tables, variables, agents, folders, members. Global variables and instance-wide agents are on the line "(instance-wide)". |
| `credentials` | Every credential: type, owning project and its owner, the projects it is shared with, the workflows and agents that use it, created and updated. Flags: not used, no owner, owner disabled, available to everyone (global). |
| `credential_types` | Credentials per type, in use and not used. |
| `data_tables` | Data tables with their project and column names and types. |
| `variables` | Variable names with type and scope (global or one project), and whether a project variable overrides a global one of the same name. |
| `community_packages` | Installed community packages with version, node types and the workflows that use them — plus community node types that workflows use although no installed package provides them. |

What these do **not** contain, by design: the contents of a credential, the value of a variable, the rows of a
data table. Where a variable is used cannot be shown, because node parameters are never read.
`credential_usage` on the Dependencies page remains the view by workflow; `credentials` is the view by owner.

## AI Agents

Dataset module `agents`. n8n's agents (newer n8n versions). The time range and the project filter apply; the
other filters describe workflow executions and do not.

| Dataset | What it is |
|---|---|
| `agent_kpis` | Runs, success rate, failed runs, error rate, agents that ran, conversations, tokens, cost, average and p95 duration — with the previous period. |
| `agent_timeline` | Runs per bucket (succeeded, failed, other), tokens, cost, average duration. |
| `agents` | Every agent: project, state (draft, published, archived), available in MCP, workflows and credentials it depends on, and for the range: conversations, runs, failures, tokens, cost, average duration, last run. |
| `agent_models` | Runs, failures, prompt and completion tokens, cost and duration per model. |
| `agent_status` | Runs per state (success, error, cancelled, interrupted, awaiting, running). |

A run is one row of n8n's `agent_execution`; a conversation is a thread. "Failed" is the state `error`.
Duration is stop minus start. Tokens and cost are the counters n8n stored with each run; cost is in the
currency of the provider's price list. Runs are always counted in the n8n database itself, also in replica
mode. Never read: an agent's definition (prompt, tools, skills), messages, thread titles, error texts.

## SQL viewer

Off by default (`show_sql`). When it is on, every table and chart has a **SQL** button — widgets without a
header (the KPI tiles, the attention strip) get it on a small line below them. It opens the statements that
card ran, with the filters on screen written into them, each with a *Copy* button. Paste one into `psql` or a
BI tool to continue the analysis there.

What to know before relying on a copied query:

- **It is the query, not always the whole calculation.** Many cards are one statement. Others finish in the
  application: error groups are fingerprinted from payloads, node timings come from a sample, names are
  looked up afterwards. The note under a card says when a number is sampled.
- **It returns stored values.** Masking is applied by the application after the query, so the same statement
  run by hand returns unmasked data — within what your own database login may read.
- **Cached lookups are not listed.** Workflow names, users and limits are loaded once and shared by all cards.
- **The time range is fixed in the text.** A relative range such as "7d" appears as the two timestamps it meant
  at that moment (UTC); change them to move the window.
- The dialect is the one of the source in use: PostgreSQL in direct mode, the replica's in replica mode. At
  most 25 statements per card are shown.

The statements are also returned by the data endpoints as `meta.sql` (and `meta.sql_dialect`), including the
data API. Showing the SQL does not change what the application may do: it stays read-only.

## Reports

The Reports page builds one file from the datasets above — Excel, PDF, HTML or a zip of CSV files — with the
filters on screen. Sections and formats: [api.md](api.md).

## Search

`/api/search?q=` backs the search box in the top bar (`Ctrl K`). It returns up to six matches per kind:
workflows and projects by name, users by name or e-mail, and an execution by its
numeric id. It matches the names as they are displayed, so with redaction on a masked name cannot be found
by its real value.

Flags: *disabled, owns active workflows* · *never signed in* · *inactive 90+ days* · *admin without MFA*.

**n8n does not record who started an execution.** "A user's executions" are the executions of the workflows
that user owns. Activity comes from n8n's `lastActiveAt` (a date) and from saved versions.

## License usage

| Dataset | What it is |
|---|---|
| `license_kpis` | The limit and where it comes from, counted executions in the current period, share used, daily burn (average of the last 7 full days), projection to the period end, days until the limit is reached, n8n's own counter and the executions n8n blocked. |
| `license_limits` | One row for the instance and one per project that has a limit in n8n: limit, period, executions counted here, share used, what is left, n8n's own counter and blocked executions. |
| `license_limit_changes` | n8n's audit trail of limit changes: what changed, from what to what, and who changed it. |
| `license_daily` | Per day: counted, not counted, cumulative, projected, and the even pace to the quota. |
| `license_periods` | Previous periods. |
| `license_workflows`, `license_projects` | Who consumes the quota. The all-time column is n8n's own counter (`workflow_statistics`), which survives pruning. |
| `license_modes` | Executions per mode and whether the mode counts. |

**Where the limit comes from** (`license_source`, default `auto`):

1. **n8n's execution limits**, on n8n versions that have them. n8n keeps an instance limit, a default for
   new team projects and the period (day, week or month) in one settings row
   (`features.executionLimits`), a limit per project in `project_execution_limit`, and daily counters of
   started and blocked executions in `execution_limit_instance_usage` / `execution_limit_usage`. When an
   instance limit is set, it is the limit of this page and its period is n8n's period.
2. **The configured quota** (`license_executions`, `license_period`, `license_period_start`) when n8n has no
   instance limit: an older n8n, no limit set, or a database login that may not read it.

Project limits and n8n's counters are shown in both cases. The page header and the first tile say which
source is in use.

**The licence certificate is not read.** It holds no execution quota — only feature flags and quotas such
as users, active workflows and team projects — and it contains a management token. The quota of a contract
that n8n does not enforce as a limit has to be configured.

**Two counts.** "Counted here" is computed from the executions n8n still holds, with the rule below.
"Counted by n8n" is n8n's own counter: it survives pruning, counts by UTC day and at the start of a run, and
exists only where n8n maintains it. Small differences between the two are normal; a large one usually means
pruned history (see below) or a different counting rule.

**Counting rule.** An execution counts unless its mode is in `license_excluded_modes` or it was cancelled.
The default excludes `manual` (editor/test runs), `integrated` (sub-workflow runs), `internal`, `error`
(error-workflow runs), `chat` and `agent`. This mirrors the billing rule in n8n's source (runs in the modes
`cli`, `retry`, `trigger`, `webhook` and `evaluation` that ended as success, error or crashed); confirm it
with your contract.

**Pruning.** A period that started before the oldest execution n8n still holds is marked "partial history":
its count is a lower bound. The ETL replica keeps history that n8n prunes.

This page ignores the time-range filter; it always shows the licence period.

## Storage and System

`storage_tables`, `storage_workflows`, `storage_growth`: table sizes, the workflows that fill them, growth and
a 30-day projection (PostgreSQL). `account_findings`: one row per flag of the `users`, `user_access` and `api_keys` datasets (`user=<id>` for one account).

`system`: data source, n8n version, schema capabilities, privacy settings, ETL status.

**n8n version.** Read from n8n's own `instance_version_history` table (the newest row: major, minor, patch and
since when) and shown in the sidebar and on the System page. n8n versions that do not keep this table leave no
version in the database; System then shows the name of the last schema migration instead, which tells roughly how
recent the n8n is, and the sidebar shows nothing.

## Known limits

- Error Intelligence, node bottlenecks and AI usage are sampled in direct mode; each says how much it read.
- "New" error groups are judged against a previous period that is sampled too.
- Token usage reading is covered by unit tests and demo data, not yet checked against a payload from a real
  n8n AI run. Model names and cost are not shown.
- When execution data is stored outside the database (`storedAt` = fs/s3) error messages cannot be read.
- On SQLite the time zone is a fixed UTC offset (no daylight-saving changes).
- n8n's own `insights_*` tables are not used.
- Roles & access, Resources and AI Agents were built against the schema of a current n8n and seeded demo rows.
  They are not yet checked against an instance with real agent traffic, custom roles or SSO. On an n8n version
  without one of the tables, the cards that need it say "unavailable".
- Data tables: row counts and sizes are not shown, because the rows are never read.
