"""What each dataset is for, in plain words: shown behind the "i" button of every card, in reports and by the API.

One entry per dataset: (what it shows, how to read it, why it matters). A test fails when a dataset has no entry.
Keep the text about meaning; how a number is calculated in detail belongs in docs/analytics.md.
"""
from __future__ import annotations

INFO: dict[str, tuple[str, str, str]] = {
    # ------------------------------------------------------------------ overview
    "kpis": (
        "The headline numbers for the selected range: executions, failures, error rate and how long runs take.",
        "Each tile compares with the previous period of the same length; the small line is the trend inside the range. "
        "p95 is the duration that 95% of runs stay under.",
        "It answers \"is automation healthy right now?\" in a few seconds, before you look at any detail."),
    "attention": (
        "The signals that usually need a person: workflows on a failure streak, silent workflows, unusual behaviour, "
        "new kinds of error, open incidents.",
        "A count of zero means all clear. Click a signal to open the list behind it; the workflow named is the worst one.",
        "It turns the dashboard into a to-do list, so problems are found here and not by the people who depend on the "
        "workflows."),
    "by_status": (
        "Executions in the range by their final state: success, error, crashed, canceled, waiting, running.",
        "\"Failed\" elsewhere in the dashboard means error plus crashed. A large share of crashed runs points at the n8n "
        "process (memory, restarts), not at a workflow.",
        "The mix shows whether failures come from workflow logic or from the platform itself."),
    "by_mode": (
        "Executions by how they were started: trigger, webhook, schedule, manual, retry, sub-workflow and so on.",
        "Automatic starts are production load; manual runs are people building and testing.",
        "It shows what drives the load, and it is the basis of licence counting: usually only automatic starts count."),
    "timeline": (
        "Executions per time bucket, split into successful, failed and other, with the error rate and the duration "
        "percentiles of each bucket.",
        "Look for steps and spikes. The dashed line is the previous period; a marker shows that a workflow version was "
        "saved in that bucket. Click a point to open the executions behind it.",
        "Most incidents are visible here first, and the markers tie a change in behaviour to a change in a workflow."),
    "duration_hist": (
        "How long executions take, grouped into duration bands, with the failed ones marked.",
        "A second hump far to the right is a group of slow runs worth finding. Failures piled into one band often mean "
        "a timeout.",
        "An average hides slow runs; the distribution shows them."),
    "heatmap": (
        "Executions by weekday and hour of day, in the configured time zone. Darker means busier.",
        "Hover a cell for its count and error rate. Bright columns are scheduled peaks.",
        "It shows when the instance is busy, which helps to spread schedules and to pick a maintenance window."),
    "live": (
        "Executions that are running, queued or waiting at this moment. It ignores the time range.",
        "A run that has been \"running\" for much longer than its workflow usually takes is probably stuck.",
        "Stuck runs hold a concurrency slot and delay everything queued behind them."),
    # ------------------------------------------------------------------ workflows
    "workflow_stats": (
        "One row per workflow that ran in the range: volume, failures, error rate, duration percentiles and when it last "
        "ran or failed.",
        "Sort by a column to rank. Compare p50 with p95: a wide gap means unpredictable run times.",
        "It ranks workflows by what they cost and how often they break, so effort goes where it pays."),
    "inventory": (
        "Every workflow, also those that did not run: state, project, owner, tags, triggers and its numbers in the range.",
        "Filter by tag, project or owner in the filter bar. Active workflows with no runs deserve a second look.",
        "It is the catalogue of what exists and who is responsible, which an audit or a handover needs."),
    "regressions": (
        "Each workflow in the range compared with the previous period of equal length: change in volume, error rate "
        "and duration.",
        "Sorted by the error-rate change, worst first. Only workflows with at least five executions are listed.",
        "It catches workflows that are getting worse before they fail outright."),
    "silent": (
        "Active workflows that used to run and have stopped: no execution for much longer than their usual rhythm.",
        "Compare the last run with the usual interval. A deactivated trigger, an expired credential or a webhook nobody "
        "calls any more are the common causes.",
        "A workflow that silently stops produces no error, so nothing else would tell you."),
    "broken_now": (
        "Workflows whose most recent executions all failed, with the length of the streak.",
        "The longer the streak, the longer the work behind it has not been done. Open the workflow for the error.",
        "These are broken right now and are the first thing to fix."),
    "cleanup": (
        "Housekeeping candidates: workflows that never run, credentials no workflow uses, switched-off nodes. "
        "It ignores the time range.",
        "Each row carries a suggested action. \"Never ran\" means no execution is retained, which can also mean it was "
        "pruned.",
        "Unused items cost attention and widen the attack surface; removing them keeps the instance understandable."),
    "workflow_nodes": (
        "The nodes of one workflow: name, type, whether it is disabled and the name of the credential it uses.",
        "Only the structure is read. Node parameters, which can hold secrets, are never shown.",
        "It shows what a workflow touches without opening it in n8n."),
    # ------------------------------------------------------------------ errors
    "error_groups": (
        "Failures grouped by fingerprint: the error message with its variable parts (ids, URLs, numbers, dates) "
        "removed, so the same breakage is one row.",
        "Start with the largest group. \"New\" means the group did not occur in the previous period. Click a group for "
        "its executions.",
        "A thousand failures are usually a handful of causes; fixing the top groups removes most of them."),
    "error_trend": (
        "The largest error groups over time, one series per group.",
        "A group that starts suddenly points at a change or an outage; a group that fades was fixed or went away.",
        "It shows whether a problem is growing, and when it began."),
    "error_categories": (
        "Failures sorted into kinds: timeout, authentication, rate limit, connection, validation and others.",
        "The category is derived from the error text, so read it as a hint. \"Other\" holds what matched no rule.",
        "The kind of failure tells you who has to act: a credential owner, an API provider or the workflow author."),
    "error_nodes": (
        "The individual nodes that fail most, with their workflow.",
        "A node that fails in many executions of one workflow is that workflow's weak point.",
        "It points at the exact step to repair or to protect with a retry."),
    "error_node_types": (
        "Failures by node type, across all workflows.",
        "A type that leads the list in many workflows suggests a shared cause: one API, one credential, one network path.",
        "It separates a problem with a system everybody calls from a problem in a single workflow."),
    "error_workflows": (
        "Workflows ranked by number of failed executions, with their error rate.",
        "This count is exact, while the grouping of messages may be sampled.",
        "It shows where the failures are concentrated."),
    "error_list": (
        "The most recent failed executions with the failing node and the masked error message.",
        "Open an execution to see its trace. With a fingerprint selected, only that group is listed.",
        "It is the evidence behind a group: real cases to reproduce the problem with."),
    # ------------------------------------------------------------------ executions
    "executions": (
        "Individual executions, newest first, with state, trigger, duration and retry links.",
        "Sort by a column, filter with the filter bar and open a row for its per-node trace.",
        "It is the raw record behind every number of the dashboard."),
    "execution_trace": (
        "The nodes of one execution in the order they ran, with duration, status and item counts.",
        "The slowest node and the one that failed stand out. Item contents are never read.",
        "It shows where one particular run spent its time or broke."),
    "exec_metadata": (
        "The custom metadata keys workflows attach to their executions, and how often each is used.",
        "Many distinct values mean the key holds identifiers; few mean it holds categories.",
        "It shows which business keys are available to search executions by in n8n."),
    # ------------------------------------------------------------------ reliability
    "reliability_kpis": (
        "Reliability in the range at a glance: success rate after retries, incidents, time in incident and recovery time.",
        "The effective rate counts a failure that a retry recovered as a success.",
        "It measures what the people depending on the workflows experienced, not the raw error count."),
    "slo": (
        "Each workflow against the success-rate objective, with its error budget: the failures the target tolerates in "
        "the range.",
        "Budget used above 100% means the objective is broken. Workflows with fewer than 20 executions are left out.",
        "An agreed target turns \"it fails sometimes\" into a clear decision on when to stop and fix."),
    "incidents": (
        "Runs of three or more consecutive failures of one workflow, with start, length and recovery.",
        "An open incident has not seen a success yet. The duration runs from the first failure to the next success.",
        "Consecutive failures mean an outage, not noise; their history shows how often and for how long work stood still."),
    "recovery": (
        "Per workflow: the number of incidents, the total time in incident and the mean time to recover (MTTR).",
        "A long MTTR means failures are noticed or fixed late.",
        "It shows where alerting or ownership has to improve."),
    "anomalies": (
        "Workflows whose last 24 hours differ from the same weekday window of previous weeks: volume, error rate or "
        "duration.",
        "Read the ratio: three times the usual volume or a fraction of it are both worth a look.",
        "It finds changes no fixed threshold would catch, such as a workflow that runs but far less than usual."),
    "reliability": (
        "The raw error rate against the effective one, after retries, per time bucket, with retry attempts and "
        "recoveries.",
        "A wide gap between the lines means retries are doing the work, at the cost of extra executions.",
        "It shows whether retries hide an unstable dependency."),
    # ------------------------------------------------------------------ performance
    "node_perf": (
        "Node timings and failures read from a sample of stored executions: average, p95, maximum and the node's share "
        "of its workflow's time.",
        "The node with the largest share is the place to optimise first. The numbers are sampled, as the note says.",
        "A workflow is usually slow because of one node; this finds it."),
    "ai_usage": (
        "An estimate of the tokens used by AI nodes, per workflow node, from sampled executions.",
        "Treat it as an order of magnitude. Your provider's bill is the exact figure.",
        "AI calls are often the largest variable cost of an automation; this shows which workflow drives it."),
    "queue_lag": (
        "How long executions wait between being created and starting, as percentiles over time.",
        "A rising p95 with steady volume means workers are saturated.",
        "Queue lag is the earliest sign that the instance needs more capacity."),
    "queue_lag_by_mode": (
        "The wait before start, by trigger type.",
        "Webhooks that wait are people or systems waiting for an answer; schedules tolerate more.",
        "It shows who feels the capacity limit."),
    "concurrency": (
        "The highest number of executions running at the same time in each bucket.",
        "Compare the peaks with the concurrency limit of the instance or of your plan.",
        "Peaks near the limit explain queueing and justify spreading schedules or adding workers."),
    "deploys": (
        "The error rate of each workflow version compared with the version that ran before it.",
        "A clear rise after a save points at that change. Versions with few executions are hidden unless asked for.",
        "It links a regression to the edit that caused it, and to the person who can explain it."),
    # ------------------------------------------------------------------ dependencies
    "credential_usage": (
        "Each credential with the workflows that use it. Only its name and type are read.",
        "The more workflows share a credential, the more breaks when it expires or is rotated.",
        "It is the list to check before rotating a secret or offboarding the person who owns it."),
    "node_usage": (
        "The node types in use and how many workflows use each.",
        "Widely used types are the integrations the organisation depends on.",
        "It shows what an upgrade of n8n or a change in an external API would affect."),
    # ------------------------------------------------------------------ agents
    "agent_kpis": (
        "Agents and their runs in the range: how many ran, failed, and what they used in tokens and cost.",
        "Cost is shown as n8n recorded it; runs without a recorded cost add nothing.",
        "It gives the size and the cost of agent use at a glance."),
    "agents": (
        "Every agent with its state, the workflows and credentials it depends on, and its runs in the range.",
        "An agent's definition, messages and error texts are never read; only names and counters.",
        "It is the inventory of what agents exist, what they can reach and how much they are used."),
    "agent_timeline": (
        "Agent runs per time bucket by outcome, with tokens and cost.",
        "A cost spike without more runs means longer conversations or a more expensive model.",
        "It shows how agent use and its cost develop."),
    "agent_models": (
        "Agent runs by model, with tokens and cost.",
        "Compare cost per run between models.",
        "Model choice is the main lever on agent cost."),
    "agent_status": (
        "Agent runs by final state.",
        "\"Awaiting\" and \"interrupted\" runs are waiting for a person or were stopped; \"error\" is a real failure.",
        "It shows how often agents finish their work on their own."),
    # ------------------------------------------------------------------ projects and users
    "project_stats": (
        "One row per project: workflows, executions, failures, error rate and error budget.",
        "Personal projects are named after their owner. The budget uses the instance-wide objective.",
        "It shows which team's automations carry the load and which need help."),
    "project_timeline": (
        "Executions per time bucket, one series per project; smaller projects are folded into \"other\".",
        "Watch for a project whose share changes abruptly.",
        "It shows who uses the instance and how that changes."),
    "owner_stats": (
        "Workflows and their executions by owner: a person for a personal project, the team for a team project.",
        "n8n does not record who started an execution, so this is ownership, not activity.",
        "It shows who is responsible for how much, and where everything hangs on one person."),
    "editors": (
        "Who saved workflow versions in the range, how many and in which workflows.",
        "It comes from n8n's workflow history, which must be enabled and retained.",
        "It shows who is actively building, and who to ask about a recent change."),
    "users": (
        "n8n accounts with role, state, last activity and what they own, with risk flags.",
        "Flags mark disabled accounts that still own active workflows, long-idle accounts and administrators without "
        "MFA. Service accounts created for agents are marked and not counted as people.",
        "It is the basis for access reviews and offboarding."),
    "project_members": (
        "Who is a member of which team project, and with which project role.",
        "Combine it with the instance role: an instance admin reaches every project anyway.",
        "It answers \"who can change this team's workflows?\""),
    # ------------------------------------------------------------------ roles and access
    "instance_roles": (
        "Accounts by instance-wide role, split into active and disabled.",
        "Owners and admins can reach everything. Few is better.",
        "The number of administrators is the first figure an access review asks for."),
    "roles": (
        "n8n's role catalogue, built-in and custom, with the number of permissions each grants and how many accounts "
        "hold it.",
        "A custom role with many scopes that few people hold deserves a review.",
        "It shows what each role really allows, beyond its name."),
    "role_scopes": (
        "Every permission of every role, one row each: resource and action.",
        "Use the row filter to look up a role or a resource such as \"credential\".",
        "It is the exact answer to \"can this role do that?\""),
    "time_saved": (
        "Per workflow: the minutes one run saves (set in the workflow's settings in n8n), the successful production "
        "runs in the range and the hours saved.",
        "Sorted by hours saved. “Not set” workflows count as nothing: give the busy ones a value in n8n first.",
        "It turns run counts into the number a business owner asks for: what the automation gave back.",
    ),
    "time_saved_kpis": (
        "Hours saved in the range, the runs that count, the saving per run, and how many active workflows have a "
        "time-saved value at all.",
        "Compare with the previous period. A low number of workflows with a value means the total is understated.",
        "One figure for the worth of the automation, and a reminder of how complete it is.",
    ),
    "time_saved_timeline": (
        "Hours saved per bucket of the time range.",
        "It follows the number of successful production runs; a dip is an outage or a quiet period.",
        "Shows whether the value delivered is growing, and what an incident cost.",
    ),
    "insights_history": (
        "n8n's own totals of production executions per bucket: successful, failed, average duration and time saved.",
        "The last column says whether the executions of that bucket are still stored; where they are not, these "
        "totals are all that is left.",
        "n8n prunes executions but keeps these totals, so trends over months stay visible.",
    ),
    "account_findings": (
        "Every finding the account tables flag, one row each: disabled accounts that still own active workflows, "
        "hold an API key or sit in a team project, administrators without MFA, accounts that never signed in or "
        "have been idle for 90+ days, and API keys that were never used or not used for 90+ days.",
        "Critical rows first. Open the user to see what the account owns and can reach; fix the finding in n8n.",
        "These are the usual gaps of an access review. Listed one per row they cannot hide in a column of a wide table.",
    ),
    "user_access": (
        "Per account: sign-in method, MFA, instance role, project roles and how many workflows and credentials it can "
        "reach.",
        "Flags mark disabled accounts that still hold an API key or a membership, and administrators without MFA.",
        "It shows the real reach of each person, which is what an access review has to confirm."),
    "project_access": (
        "Per team project: members by role, and how many of them are disabled.",
        "Flags mark projects without an admin, with a single admin, or whose admins are all disabled.",
        "A project that hangs on one admin is stuck when that person leaves."),
    "api_keys": (
        "API keys of the n8n public API: owner, label, scopes, creation and last use. The key itself is never read.",
        "Flags mark keys of disabled accounts, keys never used and keys unused for 90 days or more.",
        "Forgotten keys are standing access that nobody watches; they should be revoked."),
    # ------------------------------------------------------------------ resources
    "resource_kpis": (
        "Counts of what the instance holds: workflows, credentials, data tables, variables, agents, projects.",
        "It is the current state and ignores the time range.",
        "It gives the size of the estate that has to be governed."),
    "resource_projects": (
        "What each project holds: workflows, credentials, data tables, variables, agents and folders.",
        "A large personal project is work that depends on one person.",
        "It shows where the assets live and whether they sit in shared or personal space."),
    "credentials": (
        "Every credential: type, owning project, who it is shared with and how many workflows and agents use it. "
        "Its contents are never read.",
        "Flags mark credentials nothing uses, without an owner, owned by a disabled account, or available to everyone.",
        "Credentials are the keys to other systems; ownership and sharing must be known and kept tight."),
    "credential_types": (
        "Credentials by type, split into used and unused.",
        "Many unused credentials of one type are leftovers to remove.",
        "It shows which external systems the instance holds access to."),
    "data_tables": (
        "The data tables defined in n8n: project, columns and column types. Rows are never read.",
        "Only the definition is shown, so it says what is stored, not the stored data.",
        "It shows where workflows keep state, and so where business data may sit inside n8n."),
    "variables": (
        "Variables by name, type and scope (global or project). Values are never read.",
        "A project variable with the same name overrides the global one.",
        "It shows what configuration workflows depend on, without exposing it."),
    "community_packages": (
        "Installed community node packages, and community node types that workflows use although no installed package "
        "provides them.",
        "A workflow that needs a missing package will fail when it runs.",
        "Community code runs inside n8n with its privileges; what is installed should be known and deliberate."),
    # ------------------------------------------------------------------ licence
    "license_kpis": (
        "Production executions counted in the current licence period against the limit, with the daily rate and a "
        "projection.",
        "\"Runs out\" is the day the quota is reached if the last seven days repeat. It follows the licence period, not "
        "the time range.",
        "It warns before the limit is reached, while there is still time to act."),
    "license_limits": (
        "The execution limit that applies to the instance and the limits n8n holds per project, each with its usage.",
        "The source column says whether a limit comes from n8n or from this dashboard's configuration.",
        "It shows which limit will be hit first."),
    "license_daily": (
        "Counted executions per day of the current period, cumulative, with a projection to the end of the period.",
        "Above the dashed line of even pace means the quota runs out before the period ends.",
        "It shows whether consumption is on course."),
    "license_periods": (
        "Counted and not counted executions in the previous periods, against the quota.",
        "A lower-bound note appears when n8n has already pruned part of a period.",
        "It shows the trend from period to period, which a plan or renewal decision needs."),
    "license_projects": (
        "Counted executions of the current period by project.",
        "Click a project to see its workflows.",
        "It shows which team consumes the licence, for cost allocation."),
    "license_workflows": (
        "Counted executions of the current period by workflow.",
        "A workflow that polls every minute can consume more than everything else together.",
        "Reducing the top consumers, with a longer interval or a webhook, is the cheapest way to stay under the limit."),
    "license_modes": (
        "Executions of the current period by execution mode, and whether each mode counts towards the quota.",
        "Counted: every run that was not cancelled and whose mode is not excluded. By default manual, sub-workflow "
        "(integrated), internal, error-workflow, chat and agent runs are excluded.",
        "It makes the counting rule visible, so the figure can be checked against your n8n contract."),
    "license_limit_changes": (
        "n8n's audit trail of changes to execution limits: who changed which limit, and when.",
        "It is empty on n8n versions that keep no such trail.",
        "It explains a limit that is not what you expect."),
    # ------------------------------------------------------------------ storage
    "storage_tables": (
        "The size of each table of the n8n database. It covers the whole database and ignores the filters.",
        "Execution data is normally the largest by far.",
        "It shows what fills the disk before the database runs out of space."),
    "storage_workflows": (
        "Stored execution data by workflow, in the range.",
        "Workflows that pass large payloads or binary data lead the list.",
        "A few workflows usually cause most of the growth; saving less data for them fixes it."),
    "storage_growth": (
        "New execution data per time bucket.",
        "Compare the rate with your pruning settings and the free disk space.",
        "It shows whether storage is stable or will need attention."),
    # ------------------------------------------------------------------ system
    "system": (
        "The state of this dashboard: data source, n8n version, what the connected n8n supports, privacy settings and "
        "the replica.",
        "\"Schema capabilities\" lists the analyses the connected n8n version can and cannot answer.",
        "It explains why a card is empty or says \"not available\"."),
}


def about(name: str) -> dict | None:
    got = INFO.get(name)
    return {"what": got[0], "read": got[1], "why": got[2]} if got else None
