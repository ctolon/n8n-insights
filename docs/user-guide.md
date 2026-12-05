# User guide

How to use the dashboard day to day. What each number means exactly is in [analytics.md](analytics.md).

## Signing in

Sign in with your directory (LDAP) account. If you get *"This account is not allowed to access the
dashboard"*, your password was right but your login name is not on the list of allowed users — ask whoever
runs the dashboard to add it. After `session_hours` (8 by default) you are asked to sign in again.

Everyone who can sign in sees the same pages and the same data. The dashboard only reads from n8n: nothing
you do here changes a workflow, an execution or a setting in n8n.

## The layout

| Area | What it does |
|---|---|
| Sidebar | The pages, in four groups: *Monitor*, *Analyze*, *Organization*, *Platform*. The button at the top of the page collapses it to an icon rail; on a phone it becomes a slide-in menu. The choice is remembered. |
| Top bar | Where you are (breadcrumb), search, auto-refresh, the time zone of all timestamps, the redaction status, the theme switch and the account menu. |
| Filter bar | The time range and the filters that apply to everything on the page. |
| Cards | Each card is one table or chart with its own export buttons. |

The footer of the sidebar shows whether the page reads the n8n database directly or the ETL replica.

## Filters

The filter bar is the same on every page, and the filters live in the address bar — copy the URL to share
exactly what you see, or bookmark it.

- **Time range**: a preset (1H … 1Y) or *Custom* with a start and end. The longest range is 400 days unless
  configured otherwise.
- **Workflow / Project / Owner**: type to search, pick one.
- **Filters** (the button) opens the rest: status, trigger, tag, folder (sub-folders included), active or
  inactive, retries, duration bounds, bucket size and a workflow-name search.
- **Apply** runs the page with the new filters; **Reset** clears them.
- Applied filters appear as chips under the bar; click the × on a chip to drop that one filter.

The time range carries over when you move between pages; the other filters belong to the page they were set
on. Every export uses the filters on screen.

## Finding things

- **Search** (`Ctrl K`, or the box in the top bar): type part of a workflow, project or user name, or an
  execution id, and pick a result. Names are searched as they are displayed — while redaction is
  on, a masked name cannot be found by its real value.
- **Click through**: almost every name is a link. A workflow name opens the workflow page, a project name the
  project page, a person the user page, an execution id the execution page.
- **Click a chart**: a bar or point of a timeline opens the executions behind that time bucket (clicking the
  failed part adds the failed filter); a bar of a workflow chart opens that workflow.

## The pages in one line each

| Page | Open it when you want to know |
|---|---|
| Overview | Is anything wrong right now, and how do volume, error rate and duration compare with the previous period? |
| Workflows | Which workflows exist, which got worse or better, which went silent, which can be cleaned up? |
| Executions | The individual runs, sortable and filterable; open one for its per-node trace and error. |
| Error Intelligence | What is breaking, grouped by cause instead of by message wording; what is new, what is growing? |
| Reliability | Are workflows meeting the success-rate objective, how long do incidents last, what is unusual today? |
| Insights | Which nodes are slow or failing, how many AI tokens are used, is the queue backing up, did a deploy make things worse? |
| AI Agents | How n8n's agents are doing: runs, failures, tokens and cost; what each agent depends on. |
| Dependencies | Which workflows use a given credential or node type — the blast radius of a change. |
| Projects | The same measures per project and per owner; who is editing workflows. |
| Users | The n8n accounts: role, status, MFA, activity, what they own, and accounts that deserve a look. |
| Roles & access | Who may do what: roles and their scopes, what each account and project can reach, API keys, leftovers of disabled accounts. |
| Resources | What exists besides workflows — credentials, data tables, variables, community packages — and which project holds it. |
| License usage | How much of the execution limit is used, when it will run out, and who consumes it. |
| Reports | Everything in one file. |
| Storage | What fills the database and how fast it grows. |
| System | Which data source and settings are in effect; the version of the connected n8n; what it supports. |

A typical investigation: the *Needs attention* strip on Overview shows a failure streak → click it → the
workflow page shows its error groups and incidents → open a failed execution → the trace shows the node that
failed and the error.

## Which filters a page has

The filter bar offers only what the cards of a page can use. Overview, Executions, Errors, Reliability and
Insights have every execution filter. Workflows has the workflow filters plus time range and trigger; Projects
has time range, trigger, tag and state; Users has the time range only (it applies to the execution and version
counts — accounts and roles always show the current state); AI Agents has time range and project, because agent
runs are not workflow executions; Resources has the project only; Roles & access, Dependencies, License usage and
System have none. On a project or user page the Workflow box lists only the workflows of that project or person. A line under the bar says what the filters apply to where that is not obvious.

## Needs attention on a user or project

A user page starts with **Needs attention**: every finding on that account, one per row — a disabled account that
still owns active workflows, holds an API key or sits in a team project, an administrator without MFA, an account
that never signed in or has been idle for 90+ days, an API key never used or unused for 90+ days. Below it, the
same six signals as on the Overview, counted for the workflows that person owns; a project page shows them for the
project. Their links open the target page with that owner or project already selected. Roles & access lists the
findings of every account in **Account findings**.

## Choosing a workflow, project or owner

The three boxes of the filter bar are searchable: click or tab into one and type part of a name. Names that begin
with what you typed come first and the typed part is underlined. Arrow keys, Page Up / Down, Home and End move,
Enter picks, Esc closes; the × clears the choice. A long list shows its first 80 entries and says how many more
there are.

## Working with a card

- **About a card**: the round **i** next to a card's title opens a short explanation — what the card shows, how to
  read it and why it matters — together with the card's own notes on sampling. The KPI tiles and the attention
  strip have an *About these numbers* button below them. The same text is printed above each table of a report.
- **Sort** a table by clicking a column header; the small arrows beside the title show the order in effect. Numbers,
  dates and yes/no columns sort by value, largest or newest first on the first click; text sorts alphabetically, A
  first. A second click reverses the order. **Filter rows** with the small box in the card header.
- **Filters of a card**: many charts and tables have their own drop-downs under the title, for what makes sense
  for that data — *Trigger* on execution charts, *Runs* (all / failed / successful) on the activity map, *Agent* on
  the agent charts, *Role* and *Applies to* on the role tables, *Status* and *Trigger* on execution lists, *At
  least* (runs) on regressions, *Look back* on silent workflows, *Show* (top 5–30) on ranked bar charts. They apply
  to that card only, on top of the page filters, and the card's exports follow them.
- **Table filters**: a table with a handful of repeating values in a column (status, role, kind, type, flags)
  shows a drop-down per such column above its rows, each value with its row count. *Has any* / *None* pick the rows
  that carry a flag or carry none. They narrow what the card shows; an export still holds every row.
- **Long lists in a cell** (flags, tags, project roles) show their first three entries and a **+N** button that
  opens the rest, so a row stays one line.
- **KPI tiles** show the change against the previous period as a small coloured tag: green when the number moved
  the good way, red when it moved the bad way, amber when the move is small (under 5 %, or under 1 point for a
  rate), grey when neither direction is good or bad (volume, for example). Rates also draw a thin bar.
- **Ring charts** (By status, Runs by state) show each state's count and share of the total.
- **Rows per page**: below a table that has more rows than fit, choose 25, 50, 100 or *All* and page with
  *Prev* / *Next*. A card that opens with a shorter page lists that size too. The catalogue on the Reports page is
  paged the same way. The Executions list is paged by
  the server and offers 25, 50 and 100 only — export it to get every row. Exports always hold the whole table,
  whatever page is on screen.
- **Export** with the CSV / Excel / PDF buttons in the card header. The file holds the whole table for the
  current filters (not only the rows on screen), masked exactly as on screen.
- **SQL** (only if your installation has switched it on) opens the queries behind the card, with your filters
  written in, ready to copy into a SQL client. See [analytics.md](analytics.md#sql-viewer) for what a copied
  query does and does not include.
- A grey **note** under a card says when the numbers are sampled or cover only part of the history. Read it —
  it tells you how much weight a number can carry.
- A card that says **unavailable** needs a table or column the connected n8n does not have, or the database
  role may not read it. The System page lists what is supported.
- Dashed vertical lines on a timeline mark the moments a workflow version was saved, so a change in error
  rate can be tied to a deploy.

## Staying up to date

Pages load fresh data when opened. The top bar shows when the data was loaded; the refresh button reloads
it, and the drop-down next to it refreshes automatically every 30 seconds, minute or five minutes. The same
query is answered from memory for 20 seconds, so several people looking at the same page cost n8n one query.

## Reports

**Reports** builds one file from many tables — an Excel workbook, a PDF, a self-contained HTML page or a zip
of CSV files. Tick the sections, set the filters, pick the format. Use Excel or CSV when you need the full
data, PDF or HTML when you want something to read or send. Details: [api.md](api.md#reports-page).

## Masked values

While the shield in the top bar says **Redacted**, sensitive values are masked on screen and in every file:
`[REDACTED:email]`, `[REDACTED:token]` and the like. The names and e-mail addresses of n8n users are shown unless
`redact_persons` is switched on (then: initials, `m***@example.com`). This is decided in the configuration for
everyone; there is no switch in the interface. If it says **Not redacted**, everything is shown as stored —
handle exports accordingly.

## Appearance

The moon/sun button switches between the dark and the light theme. Both the theme and the collapsed sidebar
are remembered in the browser.

## Good to know

- n8n does not record who started an execution. "Per user" always means "the workflows that user owns".
- Counts include only executions n8n still keeps. When a range reaches further back, the Overview completes the
  executions, failures and average duration from n8n's own insights totals (production executions only) and says so
  under the card; everything else on the page covers the stored executions. The ETL replica keeps full history.
- The Insights page shows **time saved** (hours of manual work replaced, as set on each workflow in n8n) and
  n8n's **long-term totals**. A note under the card says whether a figure is n8n's own or an estimate.
- Times are shown in the time zone named in the top bar, not in your browser's.
