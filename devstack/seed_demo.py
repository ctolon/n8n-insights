"""Fill the *throwaway dev* n8n database with realistic history so every analysis has something to show.

Connects as the database owner — this is the only thing in the repository that writes to an n8n
database, and it must never be pointed at a real instance.

    python devstack/seed_demo.py postgresql+psycopg://n8n:n8n-dev-pass@127.0.0.1:55432/n8n
"""
from __future__ import annotations

import json
import random
import sys
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, text

random.seed(42)
NOW = datetime.now(UTC)
DAYS = 45


def flatted(value) -> str:
    out, idx = [], {}

    def ref(v):
        if isinstance(v, (dict, list)):
            k = id(v)
        elif isinstance(v, str):
            k = ("s", v)
        else:
            return v
        if k in idx:
            return str(idx[k])
        i = len(out)
        idx[k] = i
        out.append(None)
        if isinstance(v, dict):
            out[i] = {kk: ref(vv) for kk, vv in v.items()}
        elif isinstance(v, list):
            out[i] = [ref(x) for x in v]
        else:
            out[i] = v
        return str(i)

    ref(value)
    return json.dumps(out, ensure_ascii=False)


def node(name, ntype, creds=None, disabled=False):
    n = {"parameters": {"url": "https://api.internal.example/v1?api_key=NEVER-SHOWN-PARAM"}, "id": str(uuid.uuid4()),
         "name": name, "type": ntype, "typeVersion": 1, "position": [0, 0]}
    if creds:
        n["credentials"] = {t: {"id": cid, "name": cname} for t, cid, cname in creds}
    if disabled:
        n["disabled"] = True
    return n


CREDS = {
    "shopify": ("shopifyApi", "cred-shopify-01", "Shopify Store API"),
    "erp": ("postgres", "cred-erp-pg-01", "ERP Postgres (prod)"),
    "smtp": ("smtp", "cred-smtp-01", "Corporate SMTP"),
    "slack": ("slackApi", "cred-slack-01", "Slack Bot"),
    "openai": ("openAiApi", "cred-openai-01", "OpenAI"),
    "bank": ("httpHeaderAuth", "cred-bank-01", "Bank API key"),
    "unused": ("httpBasicAuth", "cred-unused-01", "Legacy FTP account"),
}
# id suffix, first name, last name, e-mail, instance role, disabled, MFA, last active (days ago; None = never)
USERS = [
    ("1", "Ayşe", "Yılmaz", "ayse.yilmaz@example.com", "global:admin", False, True, 0),
    ("2", "Mehmet", "Demir", "mehmet.demir@example.com", "global:member", False, False, 1),
    ("3", "Zeynep", "Kaya", "zeynep.kaya@example.com", "global:member", False, True, 120),   # idle for months
    ("4", "Can", "Öztürk", "can.ozturk@example.com", "global:member", True, False, 200),     # left, still owns a live flow
    ("5", "Elif", "Şahin", "elif.sahin@example.com", "global:admin", False, False, None),    # invited admin, no MFA
]
UID = "00000000-0000-4000-8000-00000000000{}"
SERVICE_UID = "00000000-0000-4000-8000-0000000001{:02d}"  # the accounts n8n creates for agents
# team project -> [(user suffix, project role)]
TEAMS = {"projOperasyon0001": [("1", "project:admin"), ("2", "project:editor"), ("3", "project:viewer")],
         "projPazarlama0001": [("1", "project:admin"), ("5", "project:editor")]}
# credential key -> (owning project key, [(project key shared with)]); the last one has lost its owner
CRED_HOME = {"shopify": ("ops", []), "erp": ("ops", ["marketing"]), "smtp": ("ops", ["marketing", "u2"]), "slack": ("ops", ["u4"]),
             "openai": ("u3", ["ops"]), "bank": ("ops", []), "unused": ("u4", [])}
# id, name, project key, [(column, type)]
DATA_TABLES = [("dtOrders000000001", "Order ledger", "ops", [("orderNo", "string"), ("total", "number"), ("paidAt", "date"),
                                                             ("customerEmail", "string")]),
               ("dtCampaigns000001", "Campaign contacts", "marketing", [("email", "string"), ("optIn", "boolean")]),
               ("dtScratch00000001", "Scratch table", "u2", [])]
# id, key, type, project key (None = global). The value column is filled with a string that must never be shown.
VARIABLES = [("varErpUrl0000001", "ERP_BASE_URL", "string", None), ("varRegion0000001", "REGION", "string", None),
             ("varSlackChan0001", "ALERT_CHANNEL", "string", "ops"), ("varRegion0000002", "REGION", "string", "marketing")]
# id, name, project key (None = instance-wide), published, archived, in MCP, [workflow ids], [credential keys], runs/day
AGENTS = [("agSupportTriage01", "Support triage agent", "ops", True, False, True, ["wfAiDestek000008", "wfCrmGuncelle003"],
           ["openai", "slack"], 30),
          ("agInvoiceHelper01", "Invoice helper", "ops", True, False, False, ["wfFaturaMail0002"], ["openai", "erp"], 8),
          ("agCampaignIdeas01", "Campaign ideas (draft)", "marketing", False, False, False, [], ["openai"], 0),
          ("agOldAssistant001", "Old assistant", None, True, True, False, [], [], 0)]
MODELS = [("gpt-4.1-mini", 0.4e-6, 1.6e-6), ("claude-sonnet-4-5", 3e-6, 15e-6)]
# user suffix, label, days since created, days since last use (None = never), scopes
API_KEYS = [("1", "CI deployments", 200, 0, ["workflow:read", "workflow:update", "workflow:activate"]),
            ("2", "Grafana export", 90, 140, ["execution:read", "workflow:read"]),
            ("4", "Old laptop script", 400, 210, ["workflow:read", "workflow:create", "workflow:delete", "credential:create"]),
            ("5", "Never used key", 15, None, ["workflow:read"])]
# user suffix -> sign-in provider n8n recorded (everyone else signs in with e-mail and password)
IDENTITIES = {"2": "ldap", "3": "ldap", "4": "saml"}
PACKAGES = [("n8n-nodes-acme", "1.4.2", ["n8n-nodes-acme.ticketing", "n8n-nodes-acme.ticketingTrigger"]),
            ("n8n-nodes-unused-toolkit", "0.3.0", ["n8n-nodes-unused-toolkit.convert"])]
B = "n8n-nodes-base."
ERR = {
    "rate": ("NodeApiError", "429", "The service is receiving too many requests from you (rate limit) — request id {hex}"),
    "timeout": ("NodeApiError", "ETIMEDOUT", "The connection timed out after {n} ms calling https://erp.internal.example/orders/{n}"),
    "auth": ("NodeApiError", "401", "Authorization failed - please check your credentials: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJzbXRwIn0.c2lnbmF0dXJlLXZhbHVl rejected for fatura@example.com.tr"),
    "refused": ("NodeApiError", "ECONNREFUSED", "The service refused the connection - perhaps it is offline (connect ECONNREFUSED 10.20.30.{n}:8443)"),
    "notfound": ("NodeOperationError", None, "Customer not found: {mail} (national id 10000000146, IBAN TR330006100519786457841326)"),
    "code": ("NodeOperationError", None, "Cannot read properties of undefined (reading 'choices') [line {n}]"),
    "card": ("NodeApiError", "400", "Bad request - card declined 4111 1111 1111 1111, customer phone 0532 123 45 67, password=Gizli123!"),
    "upstream": ("NodeApiError", "502", "Bad gateway - the upstream service returned an invalid response ({uuid})"),
}
MAILS = ["ahmet.kaya@firma.com.tr", "zeynep@ornek.org", "mehmet.demir@example.com", "elif.sahin@musteri.net"]

# id, name, active, archived, mode, runs/day, duration ms (mu), base error rate, error kinds, nodes, tags, folder, project
WORKFLOWS = [
    ("wfSiparisSync001", "Order sync (Shopify → ERP)", True, False, "webhook", 420, 900, 0.045, ["rate", "timeout", "upstream"],
     [node("Shopify Webhook", B + "webhook"), node("Fetch Order", B + "shopify", [CREDS["shopify"]]),
      node("Write to ERP", B + "postgres", [CREDS["erp"]]), node("Notify Slack", B + "slack", [CREDS["slack"]])],
     ["production", "e-commerce"], "orders", "ops"),
    ("wfFaturaMail0002", "Invoice e-mail delivery", True, False, "trigger", 96, 2400, 0.02, ["auth", "notfound"],
     [node("Schedule", B + "scheduleTrigger"), node("Read Invoices", B + "postgres", [CREDS["erp"]]),
      node("Send E-mail", B + "emailSend", [CREDS["smtp"]])], ["production", "finance"], "finance", "ops"),
    ("wfCrmGuncelle003", "CRM customer update", True, False, "webhook", 180, 650, 0.03, ["notfound", "timeout"],
     [node("CRM Webhook", B + "webhook"), node("Find Customer", B + "postgres", [CREDS["erp"]]),
      node("Edit Fields", B + "set"), node("CRM API", B + "httpRequest")], ["production"], "orders", "ops"),
    ("wfGunlukRapor004", "Daily management report", True, False, "trigger", 1, 190000, 0.05, ["timeout"],
     [node("Every day 07:00", B + "scheduleTrigger"), node("Aggregate Sales", B + "postgres", [CREDS["erp"]]),
      node("Summarize", "@n8n/n8n-nodes-langchain.chainSummarization", [CREDS["openai"]]),
      node("Send Report", B + "emailSend", [CREDS["smtp"]])], ["reporting"], "finance", "ops"),
    ("wfSlackBildir005", "Slack incident notifications", True, False, "trigger", 60, 400, 0.008, ["rate"],
     [node("Incident Trigger", B + "scheduleTrigger"), node("Slack", B + "slack", [CREDS["slack"]])], ["production"], None, "u4"),
    ("wfStokUyari00006", "Low stock alert (15 min)", True, False, "trigger", 96, 1200, 0.01, ["timeout"],
     [node("Every 15 minutes", B + "scheduleTrigger"), node("Query Stock", B + "postgres", [CREDS["erp"]]),
      node("Slack", B + "slack", [CREDS["slack"]])], ["production", "e-commerce"], "orders", "ops"),
    ("wfOdemeMutabk007", "Payment reconciliation", True, False, "trigger", 24, 5200, 0.03, ["card", "refused"],
     [node("Hourly", B + "scheduleTrigger"), node("Bank API", B + "httpRequest", [CREDS["bank"]]),
      node("Write to ERP", B + "postgres", [CREDS["erp"]])], ["production", "finance"], "finance", "ops"),
    ("wfAiDestek000008", "AI support responder", True, False, "webhook", 75, 8200, 0.07, ["code", "rate", "timeout"],
     [node("Support Webhook", B + "webhook"), node("AI Agent", "@n8n/n8n-nodes-langchain.agent"),
      node("OpenAI Model", "@n8n/n8n-nodes-langchain.lmChatOpenAi", [CREDS["openai"]]),
      node("Format Reply", B + "code"), node("Custom Node", "n8n-nodes-acme.ticketing")], ["ai"], None, "u3"),
    ("wfEskiAktarim009", "Legacy product import", False, True, "trigger", 0, 3000, 0.0, [],
     [node("Schedule", B + "scheduleTrigger"), node("FTP", B + "ftp", [CREDS["unused"]], disabled=True)], [], None, "personal"),
    ("wfTestAkisi00010", "Sandbox flow", False, False, "manual", 3, 500, 0.25, ["code"],
     [node("Manual", B + "manualTrigger"), node("Code", B + "code")], ["sandbox"], None, "u2"),
    ("wfHicCalismaz011", "New campaign flow (never ran)", True, False, "trigger", 0, 1000, 0.0, [],
     [node("Schedule", B + "scheduleTrigger"), node("Slack", B + "slack", [CREDS["slack"]])], [], None, "marketing"),
]


def error_payload(nodes, kind, started_ms, took):
    ename, code, template = ERR[kind]
    msg = template.format(hex=uuid.uuid4().hex, n=random.randint(11, 9999), mail=random.choice(MAILS), uuid=uuid.uuid4())
    failing = nodes[min(len(nodes) - 1, random.choice([1, 1, 2, len(nodes) - 1]))]
    err = {"name": ename, "level": "warning", "timestamp": started_ms + took, "context": {"itemIndex": 0},
           "node": {"parameters": failing["parameters"], "id": failing["id"], "name": failing["name"],
                    "type": failing["type"], "typeVersion": 1, "position": [0, 0]},
           "messages": [msg], "message": msg,
           "stack": f"{ename}: {msg}\n    at ExecuteContext.execute (/usr/local/lib/node_modules/n8n/x.ts:91:9)"}
    if code:
        err["httpCode"] = code
    run, t = {}, started_ms
    for n in nodes:
        step = max(1, int(took / len(nodes)))
        if n is failing:
            run[n["name"]] = [{"startTime": t, "executionIndex": 0, "executionTime": step, "executionStatus": "error",
                               "error": err}]
            break
        run[n["name"]] = [{"startTime": t, "executionIndex": 0, "executionTime": step, "executionStatus": "success",
                           "data": {"main": [[{"json": {"email": random.choice(MAILS), "password": "hunter2-" + uuid.uuid4().hex[:6],
                                                        "tutar": random.randint(10, 9000)}}]]}}]
        t += step
    return flatted({"version": 1, "startData": {}, "resultData": {"error": err, "runData": run,
                                                                 "lastNodeExecuted": failing["name"]},
                    "executionData": {"contextData": {}, "nodeExecutionStack": [], "metadata": {}}})


# share of the run time each node takes (the rest is spread evenly); makes one node the obvious bottleneck
WEIGHTS = {"Write to ERP": 5, "Aggregate Sales": 6, "Summarize": 9, "Bank API": 6, "OpenAI Model": 7, "AI Agent": 2,
           "Read Invoices": 3, "Find Customer": 3, "CRM API": 4, "Query Stock": 4}


def success_payload(nodes, started_ms, took):
    """What n8n stores for a successful run: per-node timings, and token counters under the AI model node."""
    live = [n for n in nodes if not n.get("disabled")]
    weights = [WEIGHTS.get(n["name"], 1) * random.uniform(0.7, 1.3) for n in live]
    run, t = {}, started_ms
    for n, w in zip(live, weights, strict=True):
        step = max(1, int(took * w / sum(weights)))
        entry = {"startTime": t, "executionIndex": 0, "executionTime": step, "executionStatus": "success",
                 "data": {"main": [[{"json": {"email": random.choice(MAILS), "tutar": random.randint(10, 9000)}}]]}}
        if n["type"].endswith(("lmChatOpenAi", "chainSummarization")):
            prompt, completion = random.randint(600, 2400), random.randint(120, 900)
            entry["data"] = {"ai_languageModel": [[{"json": {
                "response": {"generations": [[{"text": "Dear customer, your password=Gizli123! was reset"}]]},
                "tokenUsage": {"promptTokens": prompt, "completionTokens": completion, "totalTokens": prompt + completion}}}]]}
        run[n["name"]] = [entry]
        t += step
    return flatted({"version": 1, "startData": {}, "resultData": {"runData": run, "lastNodeExecuted": live[-1]["name"]},
                    "executionData": {"contextData": {}, "nodeExecutionStack": [], "metadata": {}}})


LIMITS_KEY = "features.executionLimits"
INSTANCE_LIMIT = 25000
PROJECT_LIMITS = {"projOperasyon0001": 20000, "projPazarlama0001": 2000}


# minutes one successful production run saves, as someone would set it in the workflow settings in n8n
TIME_SAVED = {"wfSiparisSync001": 4, "wfFaturaMail0002": 6, "wfCrmGuncelle003": 2, "wfGunlukRapor004": 45,
              "wfSlackBildir005": 1}
INSIGHT_DAYS = 225  # n8n's insights totals reach back much further than the executions it still stores


def seed_insights(c, ex_rows, project_of) -> None:
    """n8n's insights totals: by the hour where the executions are still stored, by the day and week before that."""
    if not exists(c, "insights_by_period"):
        return
    c.execute(text("""delete from insights_metadata where "projectName" = 'seed'"""))  # cascades to the totals
    meta = {}
    for wid, name, *_ in WORKFLOWS:
        meta[wid] = c.execute(text("""insert into insights_metadata ("workflowId", "projectId", "workflowName", "projectName")
                                      values (:w, :p, :n, 'seed') returning "metaId" """),
                              {"w": wid, "p": project_of[wid], "n": name}).scalar()
    totals: dict[tuple, float] = {}

    def add(wid, kind, unit, start, value):
        if value:
            key = (meta[wid], kind, unit, start)
            totals[key] = totals.get(key, 0) + value

    def count(wid, unit, start, ok, bad, runtime):
        add(wid, 2, unit, start, ok)
        add(wid, 3, unit, start, bad)
        add(wid, 1, unit, start, runtime)
        add(wid, 0, unit, start, ok * TIME_SAVED.get(wid, 0))

    for r in ex_rows:  # what n8n would have counted for the executions it still stores
        if r["mode"] == "manual" or r["status"] not in ("success", "error", "crashed") or r["took"] is None:
            continue
        hour = r["started"].replace(minute=0, second=0, microsecond=0)
        count(r["wid"], 0, hour, r["status"] == "success", r["status"] != "success", r["took"])
    for wid, _name, _active, archived, _mode, per_day, mu, err_rate, *_ in WORKFLOWS:  # and the time before that
        if archived or not per_day:
            continue
        for day in range(DAYS + 1, INSIGHT_DAYS):
            start = (NOW - timedelta(days=day)).replace(hour=0, minute=0, second=0, microsecond=0)
            n = max(1, int(per_day * random.uniform(0.6, 1.0) * (1 - day / 400)))  # a little less the further back
            bad = int(round(n * err_rate * random.uniform(0.5, 1.5)))
            unit = 1 if day < 180 else 2
            if unit == 2:
                start -= timedelta(days=start.weekday())
            count(wid, unit, start, n - bad, bad, n * mu)
    c.execute(text("""insert into insights_by_period ("metaId", type, value, "periodUnit", "periodStart")
                      values (:m, :t, :v, :u, :s)"""),
              [{"m": m, "t": t, "v": int(v), "u": u, "s": s} for (m, t, u, s), v in totals.items()])


def has_limits(c) -> bool:
    """Whether this n8n version has the execution-limit tables."""
    return bool(c.execute(text("select to_regclass('execution_limit_instance_usage')")).scalar())


def seed_limits(c, ex_rows, project_of) -> None:
    """Execution limits as an n8n admin would set them, with the daily counters n8n keeps (UTC days)."""
    c.execute(text("""insert into settings (key, value, "loadOnStartup") values (:k, :v, false)
                      on conflict (key) do update set value = excluded.value"""),
              {"k": LIMITS_KEY, "v": json.dumps({"periodUnit": "month", "instanceMaxExecutions": INSTANCE_LIMIT,
                                                 "defaultProjectMaxExecutions": 5000})})
    c.execute(text("""insert into project_execution_limit ("projectId", "maxExecutions") values (:p, :m)"""),
              [{"p": p, "m": m} for p, m in PROJECT_LIMITS.items()])
    per: dict[tuple[str, str], int] = {}
    for r in ex_rows:
        if r["mode"] != "manual" and r["status"] != "new":
            key = (project_of[r["wid"]], r["started"].astimezone(UTC).date().isoformat())
            per[key] = per.get(key, 0) + 1
    days: dict[str, int] = {}
    for (_p, day), n in per.items():
        days[day] = days.get(day, 0) + n
    c.execute(text("""insert into execution_limit_usage ("projectId", day, "entityType", "startedCount", "blockedCount")
                      values (:p, :d, 'workflow', :n, :b)"""),
              [{"p": p, "d": d, "n": n, "b": 0} for (p, d), n in per.items()] +
              # Marketing starts nothing in the seed; n8n refused a few runs there today
              [{"p": "projPazarlama0001", "d": NOW.date().isoformat(), "n": 0, "b": 4}])
    c.execute(text("""insert into execution_limit_instance_usage (day, "entityType", "startedCount", "blockedCount")
                      values (:d, 'workflow', :n, :b)"""),
              [{"d": d, "n": n, "b": 2 if i % 9 == 0 else 0} for i, (d, n) in enumerate(sorted(days.items()))])
    admin = UID.format("1")
    c.execute(text("""insert into execution_limit_audit ("projectId", field, "oldValue", "newValue", "updatedBy", "loginId", "createdAt")
                      values (:p, :f, cast(:o as json), cast(:n as json), :u, :l, :t)"""),
              [{"p": None, "f": "instanceMaxExecutions", "o": "null", "n": str(INSTANCE_LIMIT), "u": admin,
                "l": "login-name-must-never-appear", "t": NOW - timedelta(days=20)}] +
              [{"p": p, "f": "projectMaxExecutions", "o": "null", "n": str(m), "u": admin,
                "l": "login-name-must-never-appear", "t": NOW - timedelta(days=12)} for p, m in PROJECT_LIMITS.items()])


def exists(c, table: str) -> bool:
    return bool(c.execute(text("select to_regclass(:t)"), {"t": table}).scalar())


def columns(c, table: str) -> set[str]:
    return {r[0] for r in c.execute(text("select column_name from information_schema.columns where table_name = :t"), {"t": table})}


RESOURCE_CLEANUP = (
    ("agent_execution", """delete from agent_execution where "threadId" like 'agThread%'"""),
    ("agent_execution_threads", "delete from agent_execution_threads where id like 'agThread%'"),
    ("agent_workflow_dependency", """delete from agent_workflow_dependency where "agentId" like 'ag%'"""),
    ("agent_credential_dependency", """delete from agent_credential_dependency where "agentId" like 'ag%'"""),
    ("agents", "delete from agents where id like 'ag%'"),
    ("data_table_column", """delete from data_table_column where "dataTableId" like 'dt%'"""),
    ("data_table", "delete from data_table where id like 'dt%'"),
    ("variables", "delete from variables where id like 'var%'"),
    ("user_api_keys", "delete from user_api_keys where id like 'key%'"),
    ("auth_identity", """delete from auth_identity where "providerId" like 'seed-%'"""),
    ("shared_credentials", """delete from shared_credentials where "credentialsId" like 'cred-%'"""),
    ("installed_nodes", "delete from installed_nodes where package like 'n8n-nodes-%'"),
    ("installed_packages", """delete from installed_packages where "packageName" like 'n8n-nodes-%'"""),
)


def seed_resources(c, proj: dict) -> None:
    """Credential sharing, data tables, variables, community packages, API keys, sign-in providers and agents with
    their runs — on n8n versions that have the tables. Columns the dashboard must never read are filled with
    strings the end-to-end check looks for in every response."""
    made = []
    if exists(c, "shared_credentials"):
        rows = []
        for key, (home, shared) in CRED_HOME.items():
            cid = CREDS[key][1]
            if key != "bank":  # the bank key has lost its owner: nobody is responsible for it
                rows.append({"c": cid, "p": proj[home], "r": "credential:owner"})
            rows += [{"c": cid, "p": proj[p], "r": "credential:user"} for p in shared]
        c.execute(text("""insert into shared_credentials ("credentialsId", "projectId", role) values (:c, :p, :r)"""), rows)
        made.append(f"{len(rows)} credential shares")
    if "isGlobal" in columns(c, "credentials_entity"):
        c.execute(text("""update credentials_entity set "isGlobal" = true where id = 'cred-smtp-01'"""))
    c.execute(text("""update credentials_entity set "createdAt" = :c, "updatedAt" = :u where id = 'cred-unused-01'"""),
              {"c": NOW - timedelta(days=700), "u": NOW - timedelta(days=640)})
    if exists(c, "data_table"):
        for i, (tid, name, home, cols) in enumerate(DATA_TABLES):
            c.execute(text("""insert into data_table (id, name, "projectId", "createdAt", "updatedAt") values (:i, :n, :p, :c, :u)"""),
                      {"i": tid, "n": name, "p": proj[home], "c": NOW - timedelta(days=60 - i), "u": NOW - timedelta(days=i * 20)})
            c.execute(text("""insert into data_table_column (id, name, type, index, "dataTableId") values (:i, :n, :t, :x, :d)"""),
                      [{"i": f"{tid[:10]}c{x}", "n": n, "t": t, "x": x, "d": tid} for x, (n, t) in enumerate(cols)] or
                      [{"i": f"{tid[:10]}c0", "n": "note", "t": "string", "x": 0, "d": tid}])
        made.append(f"{len(DATA_TABLES)} data tables")
    if exists(c, "variables"):
        with_project = "projectId" in columns(c, "variables")
        for vid, key, vtype, home in VARIABLES:
            if home and not with_project:
                continue
            c.execute(text(f"""insert into variables (id, key, type, value{', "projectId"' if with_project else ''})
                               values (:i, :k, :t, :v{', :p' if with_project else ''})"""),
                      {"i": vid, "k": key, "t": vtype, "v": "variable-value-must-never-appear", "p": proj[home] if home else None})
        made.append(f"{len(VARIABLES)} variables")
    if exists(c, "installed_packages"):
        for name, version, nodes in PACKAGES:
            c.execute(text("""insert into installed_packages ("packageName", "installedVersion", "authorName", "authorEmail")
                              values (:n, :v, 'Package Author', 'package.author@vendor.example')"""), {"n": name, "v": version})
            c.execute(text("""insert into installed_nodes (name, type, "latestVersion", package) values (:n, :t, 1, :p)"""),
                      [{"n": t.split(".")[-1] + " (" + name + ")", "t": t, "p": name} for t in nodes])
        made.append(f"{len(PACKAGES)} community packages")
    if exists(c, "user_api_keys"):
        c.execute(text("""insert into user_api_keys (id, "userId", label, "apiKey", scopes, audience, "createdAt", "lastUsedAt")
                          values (:i, :u, :l, :k, cast(:s as json), 'public-api', :c, :a)"""),
                  [{"i": f"keySeed{n}{i:07d}", "u": UID.format(n), "l": label, "k": f"n8n_api_key-must-never-appear-{i}",
                    "s": json.dumps(scopes), "c": NOW - timedelta(days=age), "a": None if used is None else NOW - timedelta(days=used)}
                   for i, (n, label, age, used, scopes) in enumerate(API_KEYS)])
        made.append(f"{len(API_KEYS)} API keys")
    if exists(c, "auth_identity"):
        c.execute(text("""insert into auth_identity ("userId", "providerId", "providerType") values (:u, :p, :t)"""),
                  [{"u": UID.format(n), "p": f"seed-directory-id-must-never-appear-{n}", "t": t} for n, t in IDENTITIES.items()])
    if not exists(c, "agents"):
        print("seeded resources: " + ", ".join(made))
        return
    runs = []
    for n, (aid, name, home, published, archived, mcp, wfs, creds, per_day) in enumerate(AGENTS):
        ident = SERVICE_UID.format(n)  # n8n gives every agent an account of its own (kind "service", no e-mail)
        c.execute(text("""insert into "user" (id, "roleSlug", kind) values (:i, 'global:agent', 'service')"""), {"i": ident})
        c.execute(text("""insert into service_account_details ("userId", name) values (:i, :n)"""), {"i": ident, "n": name})
        c.execute(text("""insert into agents (id, name, "projectId", integrations, schema, tools, skills,
                          "availableInMCP", scope, "isArchived", "identityId", "createdAt", "updatedAt")
                          values (:i, :n, :p, '[]', cast(:s as json), '{}', '{}', :m, :sc, :a, :ident, :c, :u)"""),
                  {"i": aid, "n": name, "p": proj[home] if home else None,
                   "s": json.dumps({"instructions": "agent-prompt-must-never-appear"}), "m": mcp, "a": archived,
                   "sc": "project" if home else "instance", "ident": ident,
                   "c": NOW - timedelta(days=80), "u": NOW - timedelta(days=3 if per_day else 50)})
        if published:
            version = str(uuid.uuid4())
            c.execute(text("""insert into agent_history ("versionId", "agentId", author, name) values (:v, :a, 'Seed', :n)"""),
                      {"v": version, "a": aid, "n": name})
            c.execute(text("""update agents set "activeVersionId" = :v where id = :a"""), {"v": version, "a": aid})
        for wid in wfs:
            c.execute(text("""insert into agent_workflow_dependency ("agentId", "workflowId") values (:a, :w)"""), {"a": aid, "w": wid})
        for key in creds:
            c.execute(text("""insert into agent_credential_dependency ("agentId", "credentialId") values (:a, :c)"""),
                      {"a": aid, "c": CREDS[key][1]})
        for day in range(DAYS, -1, -1):
            for _ in range(int(per_day * random.uniform(0.6, 1.4))):
                started = NOW - timedelta(days=day, seconds=random.randint(0, 86_000))
                if started > NOW - timedelta(minutes=5):
                    continue
                thread = f"agThread{len(runs):08d}"
                model, p_in, p_out = MODELS[0] if aid == "agSupportTriage01" and random.random() < 0.8 else MODELS[1]
                turns = random.randint(1, 4)
                for turn in range(turns):
                    bad = random.random() < (0.22 if aid == "agInvoiceHelper01" and day < 6 else 0.04)
                    status = "error" if bad else "cancelled" if random.random() < 0.02 else "success"
                    took = int(random.lognormvariate(0, 0.5) * (9000 if model.startswith("claude") else 4000))
                    tin, tout = random.randint(900, 6000), random.randint(80, 1200)
                    runs.append({"id": f"agRun{len(runs):011d}", "t": thread, "agent": aid, "name": name, "p": proj[home],
                                 "st": status, "s": started + timedelta(minutes=turn * 2), "d": took, "m": model,
                                 "pi": tin, "po": tout, "cost": tin * p_in + tout * p_out, "first": turn == 0})
                    started_ok = status == "success"
                    if not started_ok:
                        break
    threads = [r for r in runs if r["first"]]
    c.execute(text("""insert into agent_execution_threads (id, "agentId", "agentName", "projectId", "sessionNumber",
                      "totalPromptTokens", "totalCompletionTokens", "totalCost", "totalDuration", title, "accessScope", "createdAt")
                      values (:t, :agent, :name, :p, 1, 0, 0, 0, 0, 'thread-title-must-never-appear', 'project', :s)"""), threads)
    c.execute(text("""insert into agent_execution (id, "threadId", status, "startedAt", "stoppedAt", duration, "userMessage", model,
                      "promptTokens", "completionTokens", "totalTokens", cost, error, source, "storedAt", "acceptsSteering", "createdAt")
                      values (:id, :t, :st, :s, :e, :d, 'agent-message-must-never-appear', :m, :pi, :po, :tot, :cost, :err,
                              'chat', 'db', false, :s)"""),
              [{**r, "e": r["s"] + timedelta(milliseconds=r["d"]), "tot": r["pi"] + r["po"],
                "err": "agent-error-must-never-appear" if r["st"] == "error" else None} for r in runs])
    made.append(f"{len(AGENTS)} agents with {len(runs)} runs in {len(threads)} threads")
    print("seeded resources: " + ", ".join(made))


def main(url: str, reset: bool = False) -> None:
    eng = create_engine(url)
    with eng.begin() as c:
        if reset:  # remove a previous seed (ids starting with wf / fld / cred-); n8n's own rows are left alone
            for table, stmt in RESOURCE_CLEANUP:
                if exists(c, table):
                    c.execute(text(stmt))
            for stmt in ("""delete from execution_metadata where "executionId" in (select id from execution_entity where "workflowId" like 'wf%')""",
                         """delete from execution_data where "executionId" in (select id from execution_entity where "workflowId" like 'wf%')""",
                         """delete from execution_entity where "workflowId" like 'wf%'""",
                         """delete from workflows_tags where "workflowId" like 'wf%'""",
                         """delete from shared_workflow where "workflowId" like 'wf%'""",
                         """delete from workflow_history where "workflowId" like 'wf%'""",
                         "delete from workflow_entity where id like 'wf%'", "delete from folder where id like 'fld%'",
                         """delete from tag_entity t where not exists (select 1 from workflows_tags w where w."tagId" = t.id)""",
                         "delete from credentials_entity where id like 'cred-%'", "delete from workflow_statistics where \"workflowId\" like 'wf%'",
                         "delete from project where id like 'proj%'",  # cascades to project_relation
                         """delete from "user" where id::text like '00000000-0000-4000-8000-%'"""):
                c.execute(text(stmt))
            if has_limits(c):
                for stmt in ("delete from execution_limit_usage", "delete from execution_limit_instance_usage",
                             "delete from execution_limit_audit", f"delete from settings where key = '{LIMITS_KEY}'"):
                    c.execute(text(stmt))
        if c.execute(text("select count(*) from workflow_entity where id = 'wfSiparisSync001'")).scalar():
            print("already seeded (pass --reset to replace the seed)")
            return
        personal = c.execute(text("select id from project where type = 'personal' limit 1")).scalar()
        c.execute(text("insert into project (id, name, type) values ('projOperasyon0001', 'Operations', 'team'), "
                       "('projPazarlama0001', 'Marketing', 'team')"))
        proj = {"ops": "projOperasyon0001", "marketing": "projPazarlama0001", "personal": personal}
        for n, first, last, mail, role, disabled, mfa, idle in USERS:
            # no password is set: these rows only describe who exists, nobody can sign in to n8n with them
            c.execute(text("""insert into "user" (id, email, "firstName", "lastName", "roleSlug", disabled, "mfaEnabled", "lastActiveAt")
                              values (:i, :m, :f, :l, :r, :d, :mfa, :a)"""),
                      {"i": UID.format(n), "m": mail, "f": first, "l": last, "r": role, "d": disabled, "mfa": mfa,
                       "a": None if idle is None else (NOW - timedelta(days=idle)).date()})
            proj["u" + n] = f"projPersonal0000{n}"
            c.execute(text("insert into project (id, name, type) values (:i, :n, 'personal')"),
                      {"i": proj["u" + n], "n": f"{first} {last} <{mail}>"})
            c.execute(text("""insert into project_relation ("projectId", "userId", role) values (:p, :u, 'project:personalOwner')"""),
                      {"p": proj["u" + n], "u": UID.format(n)})
        for pid, members in TEAMS.items():
            for n, role in members:
                c.execute(text("""insert into project_relation ("projectId", "userId", role) values (:p, :u, :r)"""),
                          {"p": pid, "u": UID.format(n), "r": role})
        c.execute(text("""insert into folder (id, name, "parentFolderId", "projectId") values
            ('fldUretim', 'Production', null, 'projOperasyon0001'), ('fldSiparis', 'Orders', 'fldUretim', 'projOperasyon0001'),
            ('fldFinans', 'Finance', 'fldUretim', 'projOperasyon0001')"""))
        folders = {"orders": "fldSiparis", "finance": "fldFinans", None: None}
        tags = {}
        for name in ["production", "e-commerce", "finance", "reporting", "ai", "sandbox"]:
            tags[name] = uuid.uuid4().hex[:16]
            c.execute(text("insert into tag_entity (id, name) values (:i, :n)"), {"i": tags[name], "n": name})
        for ctype, cid, cname in CREDS.values():
            c.execute(text("insert into credentials_entity (id, name, type, data) values (:i, :n, :t, :d)"),
                      {"i": cid, "n": cname, "t": ctype, "d": "U2FsdGVkX1-ENCRYPTED-SECRET-MUST-NEVER-APPEAR"})

        ex_rows, data_rows, meta_rows = [], [], []
        for wid, name, active, archived, mode, per_day, mu, err_rate, kinds, nodes, wtags, folder, project in WORKFLOWS:
            created = NOW - timedelta(days=DAYS + 30)
            versions = [(str(uuid.uuid4()), created, "Ayşe Yılmaz")]
            if wid == "wfFaturaMail0002":  # a deploy 10 days ago that made things worse
                versions.append((str(uuid.uuid4()), NOW - timedelta(days=10), "Mehmet Demir, Ayşe Yılmaz"))
            if wid == "wfAiDestek000008":  # a deploy 20 days ago that made things better
                versions.append((str(uuid.uuid4()), NOW - timedelta(days=20), "mehmet.demir@example.com"))
            c.execute(text("""insert into workflow_entity (id, name, active, nodes, connections, "versionId", "isArchived",
                              "parentFolderId", "createdAt", "updatedAt", "triggerCount")
                              values (:id, :name, :active, :nodes, '{}', :vid, :arch, :folder, :created, :updated, :tc)"""),
                      {"id": wid, "name": name, "active": active, "nodes": json.dumps(nodes), "vid": versions[-1][0],
                       "arch": archived, "folder": folders[folder], "created": created, "updated": versions[-1][1],
                       "tc": 1 if active else 0})
            if wid in TIME_SAVED and "settings" in columns(c, "workflow_entity"):
                c.execute(text("update workflow_entity set settings = cast(:s as json) where id = :i"),
                          {"i": wid, "s": json.dumps({"executionOrder": "v1", "timeSavedPerExecution": TIME_SAVED[wid],
                                                      "errorWorkflow": "settings-other-than-time-saved-are-not-read"})})
            for vid, at, author in versions:
                c.execute(text("""insert into workflow_history ("versionId", "workflowId", authors, "createdAt", nodes, connections, name)
                                  values (:v, :w, :a, :c, :n, '{}', :name)"""),
                          {"v": vid, "w": wid, "a": author, "c": at, "n": json.dumps(nodes), "name": name})
            c.execute(text("""insert into shared_workflow ("workflowId", "projectId", role) values (:w, :p, 'workflow:owner')"""),
                      {"w": wid, "p": proj[project]})
            for t in wtags:
                c.execute(text("""insert into workflows_tags ("workflowId", "tagId") values (:w, :t)"""), {"w": wid, "t": tags[t]})

            for day in range(DAYS, -1, -1):
                base = (NOW - timedelta(days=day)).replace(hour=0, minute=0, second=0, microsecond=0)
                weekday = base.weekday()
                n = int(per_day * (0.35 if weekday >= 5 and mode == "webhook" else 1) * random.uniform(0.8, 1.2))
                if wid == "wfStokUyari00006" and day < 4:      # went silent four days ago
                    n = 0
                if wid == "wfCrmGuncelle003" and day <= 1:     # a traffic spike since yesterday
                    n *= 4
                if wid == "wfGunlukRapor004":
                    n = 1
                for _ in range(n):
                    if mode == "webhook":  # business-hours shaped
                        hour = min(23, max(0, int(random.gauss(11, 3.5))))
                    elif wid == "wfGunlukRapor004":
                        hour = 4
                    else:
                        hour = random.randint(0, 23)
                    started = base + timedelta(hours=hour, minutes=random.randint(0, 59), seconds=random.random() * 60)
                    if started > NOW - timedelta(minutes=2):
                        continue
                    version = [v for v in versions if v[1] <= started][-1][0]
                    rate = err_rate
                    if wid == "wfFaturaMail0002" and version == versions[-1][0]:
                        rate, use = 0.19, ["auth"]
                    elif wid == "wfAiDestek000008":
                        rate, use = (0.035, ["rate"]) if version == versions[-1][0] else (0.14, kinds)
                    elif wid == "wfOdemeMutabk007" and started > NOW - timedelta(hours=52):
                        rate, use = 1.0, ["refused"]            # broken right now
                    elif wid == "wfOdemeMutabk007" and NOW - timedelta(days=18) < started < NOW - timedelta(days=17, hours=12):
                        rate, use = 1.0, ["refused"]            # an outage two weeks ago that recovered after 12 hours
                    else:
                        use = kinds
                    if wid == "wfSlackBildir005" and started > NOW - timedelta(days=5):
                        rate, use = 0.12, ["notfound"]          # an error type this workflow never had before
                    took = max(20, int(random.lognormvariate(0, 0.55) * mu))
                    if wid == "wfSiparisSync001" and started > NOW - timedelta(hours=20):
                        took *= 4                               # slower than usual today
                    lag = random.uniform(15, 220)
                    spike = NOW - timedelta(days=3)
                    if spike.replace(hour=11, minute=0) <= started <= spike.replace(hour=15, minute=0):
                        lag = random.uniform(4000, 70000)      # a queue backlog three days ago
                    failed = random.random() < rate
                    ex_rows.append({"wid": wid, "mode": mode, "started": started, "took": took, "lag": lag,
                                    "status": "error" if failed else "success", "version": version, "nodes": nodes,
                                    "kind": random.choice(use) if failed and use else None,
                                    "size": int(random.lognormvariate(0, 0.6) * {"wfAiDestek000008": 180_000, "wfGunlukRapor004": 2_400_000,
                                                                                 "wfSiparisSync001": 14_000}.get(wid, 6_000))})
        # retries: a third of the order-sync failures were retried, most of those succeeded
        retries = []
        for r in ex_rows:
            if r["status"] == "error" and r["wid"] in ("wfSiparisSync001", "wfCrmGuncelle003") and random.random() < 0.4:
                ok = random.random() < 0.8
                retries.append({**r, "mode": "retry", "started": r["started"] + timedelta(minutes=random.randint(2, 30)),
                                "status": "success" if ok else "error", "retry_parent": r})
        ex_rows += retries
        # crashed + canceled sprinkles, and a few executions that are open right now
        for r in random.sample(ex_rows, 25):
            r["status"], r["kind"] = "crashed", None
        for r in random.sample(ex_rows, 40):
            if r["status"] == "success":
                r["status"] = "canceled"
        for wid, status, age in (("wfSiparisSync001", "running", 40), ("wfAiDestek000008", "running", 9000),
                                 ("wfGunlukRapor004", "waiting", 600), ("wfCrmGuncelle003", "new", 5)):
            wf = next(w for w in WORKFLOWS if w[0] == wid)
            ex_rows.append({"wid": wid, "mode": wf[4], "started": NOW - timedelta(seconds=age), "took": None, "lag": 80,
                            "status": status, "version": None, "nodes": wf[9], "kind": None, "size": 0})

        ex_rows.sort(key=lambda r: r["started"])
        next_id = c.execute(text("select coalesce(max(id), 0) from execution_entity")).scalar() + 1
        for i, r in enumerate(ex_rows):
            r["id"] = next_id + i
        params = []
        for r in ex_rows:
            parent = r.get("retry_parent")
            stopped = r["started"] + timedelta(milliseconds=r["took"]) if r["took"] is not None else None
            params.append({"id": r["id"], "finished": r["status"] == "success", "mode": r["mode"],
                           "retryOf": str(parent["id"]) if parent else None, "retrySuccessId": None,
                           "startedAt": None if r["status"] == "new" else r["started"], "stoppedAt": stopped,
                           "waitTill": NOW + timedelta(hours=2) if r["status"] == "waiting" else None,
                           "status": r["status"], "workflowId": r["wid"],
                           "createdAt": r["started"] - timedelta(milliseconds=r["lag"]), "size": r["size"],
                           "version": r["version"]})
            if parent and r["status"] == "success":
                parent["_retry_ok"] = r["id"]
        by_id = {p["id"]: p for p in params}
        for r in ex_rows:
            if "_retry_ok" in r:
                by_id[r["id"]]["retrySuccessId"] = str(r["_retry_ok"])
        c.execute(text("""insert into execution_entity (id, finished, mode, "retryOf", "retrySuccessId", "startedAt", "stoppedAt",
                          "waitTill", status, "workflowId", "createdAt", "jsonSizeBytes", "workflowVersionId")
                          values (:id, :finished, :mode, :retryOf, :retrySuccessId, :startedAt, :stoppedAt, :waitTill, :status,
                                  :workflowId, :createdAt, :size, :version)"""), params)
        c.execute(text("select setval('execution_entity_id_seq', (select max(id) from execution_entity))"))
        newest: dict[str, int] = {}
        for r in reversed(ex_rows):  # like n8n with pruning: only the newest successful runs still have their data
            if r["status"] == "success" and r["took"] is not None and newest.get(r["wid"], 0) < 60:
                newest[r["wid"]] = newest.get(r["wid"], 0) + 1
                data_rows.append({"e": r["id"], "d": success_payload(r["nodes"], int(r["started"].timestamp() * 1000), r["took"]),
                                  "w": json.dumps({"id": r["wid"], "nodes": r["nodes"]})})
        for r in ex_rows:
            if r["status"] == "error" and r["kind"]:
                data_rows.append({"e": r["id"], "d": error_payload(r["nodes"], r["kind"], int(r["started"].timestamp() * 1000), r["took"]),
                                  "w": json.dumps({"id": r["wid"], "nodes": r["nodes"]})})
            if r["wid"] == "wfSiparisSync001" and random.random() < 0.05:
                meta_rows.append({"e": r["id"], "k": "kanal", "v": random.choice(["web", "mobil", "pazaryeri"])})
                meta_rows.append({"e": r["id"], "k": "siparisNo", "v": f"SP-{random.randint(100000, 999999)}"})
        c.execute(text("""insert into execution_data ("executionId", "workflowData", data) values (:e, :w, :d)"""), data_rows)
        c.execute(text("""insert into execution_metadata ("executionId", key, value) values (:e, :k, :v)"""), meta_rows)
        # n8n's own lifetime counters: three times what is still retained, as on an instance that prunes
        counters: dict[tuple[str, str], int] = {}
        for r in ex_rows:
            if r["mode"] != "manual" and r["status"] in ("success", "error", "crashed"):
                key = (r["wid"], "production_success" if r["status"] == "success" else "production_error")
                counters[key] = counters.get(key, 0) + 3
        c.execute(text("""insert into workflow_statistics ("workflowId", name, count, "rootCount", "latestEvent")
                          values (:w, :n, :c, :c, :t)"""), [{"w": w, "n": n, "c": v, "t": NOW} for (w, n), v in counters.items()])
        seed_resources(c, proj)
        seed_insights(c, ex_rows, {w[0]: proj[w[-1]] for w in WORKFLOWS})
        if has_limits(c):
            seed_limits(c, ex_rows, {w[0]: proj[w[-1]] for w in WORKFLOWS})
        print(f"seeded: {len(WORKFLOWS)} workflows, {len(ex_rows)} executions, {len(data_rows)} payloads, {len(meta_rows)} metadata")
    with eng.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        c.execute(text("analyze"))


if __name__ == "__main__":
    main(sys.argv[1], "--reset" in sys.argv)
