"""End-to-end verification against the dev stack (real n8n schema + Postgres + LDAP).

    bash devstack/v.sh      (reads devstack/config.json and devstack/secrets.json)
"""
from __future__ import annotations

import io
import json
import os
import re
import sys
import traceback

from fastapi.testclient import TestClient
from sqlalchemy import event, text

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import reports
from app.analytics import DATASETS
from app.config import Config, Secrets
from app.main import create_app

RESULTS: list[tuple[str, bool, str]] = []
STATEMENTS: set[str] = set()  # every statement any engine sent to the n8n database during the run
# columns the application must never select: with no database role in the way, this is what keeps them unread
NEVER_SELECTED = ["credentials_entity.data", "variables.value", '"apiKey"', '"userMessage"', "agent_execution.error",
                  "agent_execution.timeline", "agent_execution_threads.title", "agents.schema", "agents.tools",
                  "agents.skills", "agents.integrations", '"providerId"', '"authorEmail"', '"user".password', '"mfaSecret"',
                  '"mfaRecoveryCodes"', '"user".settings', '"personalizationAnswers"', '"loginId"', '"pinData"',
                  '"staticData"', "workflow_entity.connections"]


def watch(engine) -> None:
    @event.listens_for(engine, "before_cursor_execute")
    def _note(conn, cursor, statement, parameters, context, executemany):
        STATEMENTS.add(statement)
# strings that exist in the database / payloads and must never reach a response
FORBIDDEN = ["SUPERSECRETKEY123456", "abc123secretXYZ", "ENCRYPTED-SECRET-MUST-NEVER-APPEAR", "NEVER-SHOWN-PARAM",
             "hunter2-", "ayse.yilmaz@example.com", "ahmet.kaya@firma.com.tr", "TR330006100519786457841326",
             "10000000146", "4111 1111 1111 1111", "0532 123 45 67", "+90 532 123 45 67", "Gizli123!",
             "eyJhbGciOiJIUzI1NiJ9", "login-name-must-never-appear", "settings-other-than-time-saved-are-not-read",
             # columns of the resource and access tables that are never selected
             "variable-value-must-never-appear", "api_key-must-never-appear", "agent-prompt-must-never-appear",
             "agent-message-must-never-appear", "agent-error-must-never-appear", "thread-title-must-never-appear",
             "directory-id-must-never-appear", "package.author@vendor.example"]


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(("  ok   " if ok else "  FAIL ") + name + (f" — {detail}" if detail and not ok else ""))


def leaks(body: str) -> list[str]:
    return [s for s in FORBIDDEN if s in body]


def login(client: TestClient, user: str, password: str):
    page = client.get("/login")
    token = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
    return client.post("/login", data={"username": user, "password": password, "csrf": token, "next": "/"},
                       follow_redirects=False)


OWNER_URL = "postgresql+psycopg://n8n:n8n-dev-pass@127.0.0.1:55432/n8n"  # n8n's own login in the throwaway dev stack


def make_config(**overrides) -> Config:
    """The dev configuration with overrides; secret fields go to Secrets, the rest to Config."""
    overrides.setdefault("database_url", OWNER_URL)
    overrides.setdefault("redact_persons", True)  # off by default; most checks below exercise the masking
    secret = {k: overrides.pop(k) for k in list(overrides) if k in Secrets.model_fields}
    return Config(secrets=Secrets(**secret), **overrides)


def run(label: str, **overrides) -> None:
    print(f"\n== {label}")
    settings = make_config(**{"show_sql": False, **overrides})  # the dev configuration switches the SQL viewer on
    app = create_app(settings)
    with TestClient(app) as client:
        st = app.state.ni
        watch(st.source_engine)
        if label.startswith("direct"):
            # ---- read-only guarantees
            try:
                with st.source_engine.connect() as conn:
                    conn.execute(text("DELETE FROM execution_metadata"))
                check("statement guard refuses a write", False)
            except Exception as exc:  # noqa: BLE001
                check("statement guard refuses a write", "read-only engine" in str(exc), str(exc)[:120])
            with st.source_engine.connect() as conn:
                ro = conn.execute(text("SHOW transaction_read_only")).scalar()
                check("session is in a read-only transaction", ro == "on", ro)
                raw = conn.connection.driver_connection
                try:
                    raw.execute("CREATE TABLE ni_should_not_exist (x int)")
                    check("database refuses DDL even past the guard", False)
                except Exception as exc:  # noqa: BLE001
                    check("database refuses DDL even past the guard", "read-only" in str(exc), str(exc)[:120])
                    raw.rollback()
                who = raw.execute("SELECT current_user, has_table_privilege('execution_entity', 'DELETE')").fetchone()
                check("the app is connected with n8n's own login, which could write — no database role protects n8n here",
                      who[0] == "n8n" and who[1] is True, str(who))
                open_writes = []
                for stmt in ("DELETE FROM execution_metadata", "UPDATE workflow_entity SET name = name",
                             "INSERT INTO tag_entity (id, name) VALUES ('ni-x', 'ni-x')", "TRUNCATE execution_metadata"):
                    try:  # past the statement guard, straight on the driver connection
                        raw.execute(stmt)
                        open_writes.append(stmt)
                    except Exception as exc:  # noqa: BLE001
                        if "read-only" not in str(exc):
                            open_writes.append(f"{stmt}: {str(exc)[:80]}")
                    raw.rollback()
                check("the driver connection itself refuses every write, even with a login that may write",
                      not open_writes, str(open_writes))

            # ---- auth
            check("page redirects to login when anonymous", client.get("/", follow_redirects=False).status_code == 303)
            check("API answers 401 when anonymous", client.get("/api/data/kpis").status_code == 401)
            check("export answers 401 when anonymous", client.get("/export/kpis/csv").status_code == 401)
            check("report answers 401 when anonymous", client.get("/report?fmt=html").status_code == 401)
            check("the data API does not exist unless it is switched on",
                  client.get("/api/v1/datasets", headers={"Authorization": "Bearer " + "x" * 40}).status_code == 404)
            with TestClient(create_app(make_config(show_sql=True))) as dev:
                login(dev, "mehmet", "mehmet-dev-pass")
                flt = "range=30d&project=projOperasyon0001&status=failed"
                card = dev.get(f"/api/data/workflow_stats?{flt}").json()
                shown = card["meta"].get("sql", [])
                with dev.app.state.ni.engine.connect() as conn:
                    again = conn.exec_driver_sql(shown[0]).all() if shown else []
                check("show_sql: a card carries its query with the filters written in, and it runs as shown",
                      len(shown) == 1 and "'projOperasyon0001'" in shown[0] and "%(" not in shown[0]
                      and len(again) == len(card["rows"]) > 0, str(shown)[:300])
                every, broken = [], []
                for name in DATASETS:
                    extra = "&id=wfSiparisSync001" if name == "workflow_nodes" else ""
                    every += [(name, s) for s in dev.get(f"/api/data/{name}?range=7d{extra}").json().get("meta", {}).get("sql", [])]
                with dev.app.state.ni.source_engine.connect() as conn:
                    for name, s in every:
                        try:
                            conn.exec_driver_sql(s).fetchmany(1)
                        except Exception as exc:  # noqa: BLE001
                            broken.append(f"{name}: {str(exc)[:120]}")
                            conn.rollback()
                check(f"show_sql: all {len(every)} statements of all datasets are reads that run as shown and hold no planted secret",
                      len(every) > 60 and not broken and all(s.lstrip("( ").upper().startswith(("SELECT", "WITH")) for _n, s in every)
                      and not leaks(" ".join(s for _n, s in every)), str(broken[:3]))
            token = "verify-" + "t0k3n" * 8
            with TestClient(create_app(make_config(api_enabled=True, api_tokens=f"verify:{token}"))) as api:
                auth = {"Authorization": f"Bearer {token}"}
                check("API: no token and a wrong token are refused",
                      api.get("/api/v1/datasets").status_code == 401
                      and api.get("/api/v1/datasets/kpis", headers={"Authorization": "Bearer " + "x" * 47}).status_code == 401)
                check("API: a token does not open the pages or the session endpoints",
                      api.get("/api/data/kpis", headers=auth).status_code == 401
                      and api.get("/", headers=auth, follow_redirects=False).status_code == 303
                      and api.post("/api/etl/sync", headers=auth).status_code == 401)
                listed = api.get("/api/v1/datasets", headers=auth).json()
                check("API: lists every dataset and the report sections",
                      {d["name"] for d in listed["datasets"]} == set(DATASETS) and len(listed["sections"]) == len(reports.SECTIONS))
                one = api.get("/api/v1/datasets/kpis?range=30d", headers=auth)
                check("API: a dataset as JSON, masked like the pages",
                      one.status_code == 200 and len(one.json()["rows"]) == 12 and one.json()["meta"]["redacted"] is True)
                people = api.get("/api/v1/datasets/users", headers=auth)
                errs = api.get("/api/v1/datasets/error_list?range=30d&format=csv", headers=auth)
                check("API: leaks nothing, as JSON or as a file",
                      people.status_code == 200 and not leaks(people.text) and errs.status_code == 200
                      and errs.headers["content-type"].startswith("text/csv") and "REDACTED" in errs.text and not leaks(errs.text))
                rep = api.get("/api/v1/report?fmt=html&range=7d&s=overview&s=license", headers=auth)
                check("API: the combined report, named after the token",
                      rep.status_code == 200 and "api:verify" in rep.text and 'id="license_kpis"' in rep.text and not leaks(rep.text))
                check("API: unknown dataset is 404, unknown section is 400",
                      api.get("/api/v1/datasets/nope", headers=auth).status_code == 404
                      and api.get("/api/v1/report?s=nope", headers=auth).status_code == 400)
            check("LDAP: wrong password rejected", login(client, "ayse", "nope").status_code == 401)
            check("LDAP: empty password rejected", login(client, "ayse", "").status_code in (401, 422))
            check("LDAP: unknown user rejected", login(client, "ghost", "x").status_code == 401)
            check("LDAP: filter injection rejected", login(client, "*)(cn=*", "ayse-dev-pass").status_code == 401)
            check("LDAP: a listed user outside the required group is denied",
                  login(client, "outsider", "mehmet-dev-pass").status_code == 403)
            # a second instance: only AYSE is on the list (matched case-insensitively), redaction is switched off
            with TestClient(create_app(make_config(ldap_allowed_users="AYSE, someone-else", redaction_enabled=False))) as other:
                check("LDAP: a user who is not on the allowed list is denied, with the right password",
                      login(other, "mehmet", "mehmet-dev-pass").status_code == 403)
                check("LDAP: a wrong password is 401 whether or not the name is on the list",
                      login(other, "mehmet", "nope").status_code == 401 and login(other, "ayse", "nope").status_code == 401)
                check("LDAP: a listed user signs in; the list ignores case", login(other, "ayse", "ayse-dev-pass").status_code == 303)
                raw = other.get("/api/data/error_list?range=30d")
                check("redaction off in the configuration: values are shown as stored, and the page says so",
                      bool(leaks(raw.text)) and raw.json()["meta"]["redacted"] is False and "Not redacted" in other.get("/").text)
            r = client.post("/login", data={"username": "ayse", "password": "ayse-dev-pass", "csrf": "bad"})
            check("login without CSRF token refused", r.status_code == 403)
            r = login(client, "mehmet", "mehmet-dev-pass")
            check("LDAP: login ok (service account finds the user, the user's own bind proves the password)",
                  r.status_code == 303, str(r.status_code))
            asked = client.get("/api/data/error_list?range=30d&reveal=1")
            home = client.get("/").text
            check("redaction cannot be switched off from the browser",
                  "REDACTED" in asked.text and not leaks(asked.text) and "reveal" not in home and "Redacted" in home)
        else:
            login(client, "mehmet", "mehmet-dev-pass")

        # executions that n8n itself produced (devstack/run_real_workflows.sh); their ids differ from stack to stack
        with st.engine.connect() as conn:
            real = dict(conn.execute(text("SELECT \"workflowId\", min(id) FROM execution_entity "
                                          "WHERE \"workflowId\" LIKE 'real%' GROUP BY 1")).all())
        http_fail, stop_error = real.get("realHttpFail0001", 0), real.get("realStopError001", 0)

        # ---- every dataset, several filter combinations
        combos = ["range=30d", "range=24h", "range=7d&status=failed&mode=webhook", "range=90d&grain=week&q=sipari",
                  "range=30d&workflow=wfSiparisSync001&min_ms=500", "range=custom&from=2026-11-20&to=2026-11-25&active=1",
                  "range=30d&tag=" + (st.options(st.engine.connect())["tags"] or [{"id": "x"}])[0]["id"],
                  "range=30d&project=projOperasyon0001&folder=fldUretim&retry=none"]
        shapes: dict[str, int] = {}
        for name in DATASETS:
            for combo in combos:
                extra = "&id=wfSiparisSync001" if name == "workflow_nodes" else f"&id={http_fail}" if name == "execution_trace" else ""
                r = client.get(f"/api/data/{name}?{combo}{extra}")
                body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
                ok = r.status_code == 200 and "rows" in body
                if not ok:
                    check(f"dataset {name} [{combo}]", False, r.text[:300])
                    continue
                found = leaks(r.text)
                if found:
                    check(f"dataset {name} [{combo}] leaks nothing", False, str(found))
                if combo == "range=30d":
                    shapes[name] = len(body["rows"])
        check(f"all {len(DATASETS)} datasets × {len(combos)} filter sets answer without leaking",
              not any(not ok for n, ok, _ in RESULTS if n.startswith("dataset ")))
        print("     rows (30d):", json.dumps(shapes, ensure_ascii=False))
        unavailable = [n for n in DATASETS if client.get(f"/api/data/{n}?range=30d").json()["meta"].get("unavailable")]
        print("     unavailable here:", unavailable or "none")

        # ---- numbers agree with an independent SQL count
        with st.engine.connect() as conn:
            f = "\"startedAt\" >= now() - interval '30 days'" if st.dia.pg else "\"startedAt\" >= datetime('now', '-30 days')"
            n = conn.execute(text(f"SELECT count(*) FROM execution_entity WHERE {f}")).scalar()
            nf = conn.execute(text(f"SELECT count(*) FROM execution_entity WHERE {f} AND status IN ('error','crashed')")).scalar()
        k = {r["key"]: r["value"] for r in client.get("/api/data/kpis?range=30d").json()["rows"]}
        check("KPI total matches raw SQL (±1 for the moving window)", abs(k["total"] - n) <= 1, f"{k['total']} vs {n}")
        check("KPI failed matches raw SQL", abs(k["failed"] - nf) <= 1, f"{k['failed']} vs {nf}")
        tl = client.get("/api/data/timeline?range=30d").json()["rows"]
        check("timeline buckets sum to the KPI total", abs(sum(r["total"] for r in tl) - k["total"]) <= 1)
        ew = client.get("/api/data/error_workflows?range=30d").json()["rows"]
        check("per-workflow failures sum to the KPI failed", abs(sum(r["failed"] for r in ew) - k["failed"]) <= 1)

        # ---- the insights find what was planted in the seed data
        g = client.get("/api/data/error_groups?range=30d").json()
        check("error fingerprinting collapses failures into groups", 3 <= len(g["rows"]) <= 40 and g["meta"]["analyzed"] > 100,
              f"{len(g['rows'])} groups from {g['meta'].get('analyzed')}")
        # the seed is a snapshot: frequent workflows turn silent for real as it ages, so only the two planted cases are judged
        silent = {r["workflow_id"]: r for r in client.get("/api/data/silent?range=30d").json()["rows"]}
        check("silent detection finds the stock alert and the never-run workflow",
              (silent.get("wfStokUyari00006", {}).get("ratio") or 0) >= 3 and silent.get("wfHicCalismaz011", {}).get("runs") == 0,
              str(list(silent)))
        broken = [r["workflow_id"] for r in client.get("/api/data/broken_now?range=7d").json()["rows"]]
        check("failure-streak detection finds payment reconciliation", "wfOdemeMutabk007" in broken, str(broken))
        dep = {r["version"]: r for r in client.get("/api/data/deploys?range=30d&workflow=wfFaturaMail0002").json()["rows"]}
        worst = max((r["delta"] or 0) for r in dep.values()) if dep else 0
        check("deploy correlation shows the invoice regression", worst > 8, f"delta {worst}")
        cu = {r["name"]: r for r in client.get("/api/data/credential_usage").json()["rows"]}
        check("blast radius: ERP Postgres is shared by 6 workflows", cu.get("ERP Postgres (prod)", {}).get("workflows") == 6,
              str({k: v["workflows"] for k, v in cu.items()}))
        lag = client.get("/api/data/queue_lag?range=7d&grain=day").json()["rows"]
        check("queue lag shows the planted backlog", max((r["p95_ms"] or 0) for r in lag) > 4000)
        rel = client.get("/api/data/kpis?range=30d&workflow=wfSiparisSync001").json()["rows"]
        kk = {r["key"]: r["value"] for r in rel}
        check("retry-aware error rate is below the raw rate", kk["eff_error_rate"] < kk["error_rate"] and kk["recovered"] > 0)
        live = client.get("/api/data/live").json()["rows"]
        check("open executions listed", {r["status"] for r in live} == {"running", "waiting", "new"}, str(live)[:200])
        ex = client.get("/api/data/executions?range=30d&sort=duration&dir=desc&size=5").json()
        d = [r["duration_ms"] for r in ex["rows"]]
        check("execution explorer pages and sorts server-side", ex["meta"]["total"] > 1000 and d == sorted(d, reverse=True) and len(d) == 5)

        # ---- reliability, anomalies, node-level analytics
        def rows(q):
            return client.get("/api/data/" + q).json()["rows"]
        an = {r["workflow_id"]: r["signals"] for r in rows("anomalies?range=7d")}
        check("anomalies: volume drop, volume spike, slowdown and failure burst are told apart",
              "volume drop" in an.get("wfStokUyari00006", []) and "volume spike" in an.get("wfCrmGuncelle003", [])
              and "slower" in an.get("wfSiparisSync001", []) and "more failures" in an.get("wfOdemeMutabk007", []), str(an))
        objective = {r["workflow_id"]: r for r in rows("slo?range=30d")}
        pay = objective.get("wfOdemeMutabk007", {})
        check("SLO: payment reconciliation has overspent its error budget",
              pay.get("status") == "breached" and pay["budget_used"] > 100 and pay["failed"] > pay["allowed"], str(pay))
        inc = rows("incidents?range=30d&workflow=wfOdemeMutabk007")
        # the seeded 12-hour outage holds a random number of runs, so judge it by its length, not its failure count
        healed = [r for r in inc if r["status"] == "recovered" and r["duration_ms"] > 6 * 3.6e6]
        check("incidents: one ongoing outage and an earlier one that recovered after ~12 h",
              sum(r["status"] == "ongoing" for r in inc) == 1 and len(healed) == 1 and healed[0]["duration_ms"] < 16 * 3.6e6,
              str(inc)[:300])
        rec = {r["workflow_id"]: r for r in rows("recovery?range=30d")}
        check("recovery time (MTTR) is computed per workflow", (rec.get("wfOdemeMutabk007", {}).get("mttr_ms") or 0) > 3.6e6)
        tiles = {r["key"]: r["value"] for r in rows("reliability_kpis?range=30d")}
        check("reliability tiles agree with the incident list", tiles["incidents"] == len(rows("incidents?range=30d")), str(tiles))
        found = {(r["kind"], r["workflow_id"] or r["detail"]) for r in rows("cleanup")}
        check("cleanup: never-ran workflow and unused credential are listed",
              ("Active, but never ran", "wfHicCalismaz011") in found
              and any(k == "Unused credential" and "Legacy FTP" in d for k, d in found), str(found))
        eg = client.get("/api/data/error_groups?range=5d").json()
        check("new vs. recurring: the Slack error that started 5 days ago is new",
              any(r["state"] == "new" and "slack" in (r["node_type"] or "") for r in eg["rows"])
              and any(r["state"] == "recurring" for r in eg["rows"]), str([(r["state"], r["node_type"]) for r in eg["rows"]]))
        et = client.get("/api/data/error_trend?range=7d").json()
        keys = [s["key"] for s in et["meta"]["series"]]
        check("error trend splits every analysed failure into its group",
              len(keys) >= 3 and sum(r[k] for r in et["rows"] for k in keys) == et["meta"]["analyzed"])
        tl = client.get("/api/data/timeline?range=30d").json()
        check("timeline carries the previous period and the invoice deploy as a marker",
              sum(r["prev_total"] for r in tl["rows"]) > 1000
              and any("Invoice e-mail delivery" in m["workflows"] for m in tl["meta"]["markers"]), str(tl["meta"]["markers"]))
        perf = rows("node_perf?range=7d&workflow=wfSiparisSync001")
        check("node bottleneck: ‘Write to ERP’ takes the largest share of the order sync",
              perf and max(perf, key=lambda r: r["time_share"])["node"] == "Write to ERP", str([(r["node"], r["time_share"]) for r in perf]))
        ai = {r["node"]: r for r in rows("ai_usage?range=7d")}
        check("AI token usage is read for the model nodes only",
              set(ai) == {"OpenAI Model", "Summarize"} and all(r["tokens"] > 0 and r["estimate"] >= r["tokens"] for r in ai.values()),
              str(ai)[:300])
        att = {r["key"]: r["value"] for r in rows("attention?range=7d")}
        check("attention strip reports anomalies and new error types",
              len(att) == 6 and att["unusual"] >= 3 and att["failing"] >= 1, str(att))

        # ---- projects, owners, licence
        ps = {r["project"]: r for r in rows("project_stats?range=30d")}
        check("project breakdown: Operations leads, personal projects are told apart, totals add up",
              max(ps, key=lambda k: ps[k]["total"]) == "Operations" and ps["Operations"]["members"] == 3
              and sum(k.startswith("Personal · ") for k in ps) >= 3 and "Marketing" in ps
              and abs(sum(r["total"] for r in ps.values()) - k["total"]) <= 1, str({n: r["total"] for n, r in ps.items()}))
        owners = rows("owner_stats?range=30d")
        check("owner breakdown flags the disabled account that still owns a live workflow",
              sum(r["risk"] == "disabled account" for r in owners) == 1 and any(r["kind"] == "team project" for r in owners),
              str([(r["label"], r["risk"]) for r in owners]))
        can = "00000000-0000-4000-8000-000000000004"
        mine = client.get(f"/api/data/workflow_stats?range=30d&owner={can}").json()["rows"]
        check("owner filter narrows every analysis to that person's workflows",
              [r["workflow_id"] for r in mine] == ["wfSlackBildir005"], str([r["workflow_id"] for r in mine]))
        pt = client.get("/api/data/project_timeline?range=30d").json()
        pk = [s["key"] for s in pt["meta"]["series"]]
        check("project timeline adds up to the KPI total", abs(sum(r[x] for r in pt["rows"] for x in pk) - k["total"]) <= 1)
        ed = rows("editors?range=30d")
        check("editors: saved versions are attributed to their authors", len(ed) >= 2 and all(r["versions"] >= 1 for r in ed), str(ed)[:200])
        lic = {r["key"]: r for r in rows("license_kpis")}
        with st.engine.connect() as conn:
            start = client.get("/api/data/license_kpis").json()["meta"]["period_start"]
            cmp = f"\"startedAt\" >= '{start}T00:00:00+03:00'" if st.dia.pg else f"\"startedAt\" >= datetime('{start} 00:00:00', '-3 hours')"
            want = conn.execute(text(f"SELECT count(*) FROM execution_entity WHERE {cmp} AND mode NOT IN ('manual','integrated','internal','error','chat','agent') AND coalesce(status, '') <> 'canceled'")).scalar()
        check("licence: counted executions match raw SQL for the current period",
              abs(lic["used"]["value"] - want) <= 3 and lic["used_pct"]["value"] > 0 and lic["projected"]["value"] >= lic["used"]["value"],
              f"{lic['used']['value']} vs {want}")
        lm = {r["mode"]: r["counts"] for r in rows("license_modes")}
        lw = rows("license_workflows")
        check("licence: manual runs are not counted; projects add up; n8n's lifetime counter is shown",
              lm.get("manual") is False and lm.get("webhook") is True
              and sum(r["counted"] for r in rows("license_projects")) == sum(r["counted"] for r in lw)
              and any((r["all_time"] or 0) > r["counted"] for r in lw), str(lm))
        ld = rows("license_daily")
        check("licence: daily series covers the whole period with a quota pace line",
              28 <= len(ld) <= 31 and ld[-1]["pace"] == 25000 and ld[-1]["cumulative"] is None and ld[-1]["projected"] > 0)
        meta = client.get("/api/data/license_kpis").json()["meta"]
        check("licence: the limit is read from n8n and wins over the configured quota",
              (meta["source"], meta["quota"], meta["period"]) == ("n8n", 25000, "month") and lic["limit"]["value"] == 25000
              and lic["n8n_counted"]["value"] > 0 and lic["blocked"]["value"] is not None, str(meta))
        ll = {r["project_id"]: r for r in rows("license_limits")}
        check("licence: instance and project limits with usage and n8n's own counters",
              ll[""]["limit"] == 25000 and ll[""]["used"] == lic["used"]["value"]
              and ll["projOperasyon0001"]["limit"] == 20000 and ll["projOperasyon0001"]["used"] > 0
              and ll["projOperasyon0001"]["scope"] == "Operations" and ll["projOperasyon0001"]["n8n_counted"] > 0
              and ll["projPazarlama0001"]["limit"] == 2000 and ll["projPazarlama0001"]["blocked"] > 0, str(ll)[:400])
        page = client.get("/license")
        check("licence page names the source of the limit", page.status_code == 200 and "25,000 per month" in page.text
              and "set in n8n" in page.text and not leaks(page.text))

        # ---- real n8n payloads (executions 2 and 3 were produced by n8n itself)
        if label.startswith("direct"):
            tr = client.get(f"/api/data/execution_trace?id={http_fail}").json()["rows"]
            check("trace of a real n8n execution", [r["node"] for r in tr] == ["Manual Trigger", "Query CRM"]
                  and tr[1]["status"] == "error" and tr[0]["items"] == 1, str(tr)[:300])
            page = client.get(f"/executions/{stop_error}")
            check("real error message is shown redacted", page.status_code == 200 and "not found" in page.text
                  and "a***@example.com" in page.text and not leaks(page.text), str(leaks(page.text)))
            page = client.get(f"/executions/{http_fail}")
            check("real HTTP failure categorised as network", "ECONNREFUSED" in page.text and ">network<" in page.text.replace(" ", ""))

        # ---- pages
        for path in ["/", "/workflows", "/workflows/wfSiparisSync001", "/executions", f"/executions/{http_fail}", "/errors",
                     "/errors?fp=abc", "/reliability", "/insights", "/projects", "/license", "/dependencies", "/storage", "/system", "/reports",
                     "/access", "/resources", "/agents?range=30d",
                     "/?range=custom&from=bad"]:
            r = client.get(path)
            check(f"page {path}", r.status_code == 200 and not leaks(r.text), f"{r.status_code} {leaks(r.text)}")
        ex_data = client.get("/api/data/executions?range=30d&size=100").json()
        ex_cols = {c["key"]: c for c in ex_data["columns"]}
        check("executions carry their project and owner, linked for drill-down",
              all(r["project"] for r in ex_data["rows"]) and any(r["owner"] for r in ex_data["rows"])
              and ex_cols["project"]["link"] == "/projects/{project_id}" and ex_cols["owner"]["link"] == "/users/{owner_id}",
              str(ex_cols.get("owner")))
        team = client.get("/projects/projPazarlama0001?range=30d")
        check("project page: team project opens with its members, unknown id is 404",
              team.status_code == 200 and "Marketing" in team.text and "project_members" in team.text
              and client.get("/projects/no-such-project").status_code == 404, str(team.status_code))

        def find(q):
            return client.get("/api/search", params={"q": q}).json()["results"]
        check("search finds workflows and projects by name and executions by id",
              any(r["kind"] == "Workflow" for r in find("order")) and any(r["href"] == "/projects/projPazarlama0001" for r in find("market"))
              and [r["kind"] for r in find(str(ex_data["rows"][0]["id"])) if r["kind"] == "Execution"] == ["Execution"],
              str(find("market")))
        check("every signed-in user has the Users page in the menu", 'href="/users"' in client.get("/").text)
        # ---- reports: everything in one file
        import zipfile

        from openpyxl import load_workbook
        rp = client.get("/reports?range=7d&project=projOperasyon0001").text
        check("reports page: in the menu, carries the filters into the report and into the single exports",
              'href="/reports"' in rp and 'name="range" value="7d"' in rp and 'name="project" value="projOperasyon0001"' in rp
              and "/export/kpis/csv?range=7d&amp;project=projOperasyon0001" in rp and rp.count('name="s"') == len(reports.SECTIONS))
        standard = [n for key, _t, names in reports.SECTIONS if key in reports.DEFAULT_SECTIONS for n in names]
        x = client.get("/report?fmt=xlsx&range=30d")
        wb = load_workbook(io.BytesIO(x.content), read_only=True)
        cells = " ".join(str(c) for ws in wb for row in ws.iter_rows(values_only=True) for c in row if c is not None)
        check("report: Excel has a summary and one sheet per table, and leaks nothing",
              x.status_code == 200 and wb.sheetnames[0] == "Summary" and len(wb.sheetnames) == len(standard) + 1
              and "Key metrics" in cells and "REDACTED" in cells and not leaks(cells), f"{x.status_code} {len(wb.sheetnames)}")
        h = client.get("/report?fmt=html&range=30d&s=errors&s=organization")
        check("report: HTML is one self-contained file with only the chosen sections, masked",
              h.status_code == 200 and "attachment" in h.headers["content-disposition"] and "<script" not in h.text
              and "http://" not in h.text.replace("http://localhost", "") and 'id="error_groups"' in h.text and 'id="users"' in h.text
              and 'id="kpis"' not in h.text and "A. Y." in h.text and not leaks(h.text), str(leaks(h.text)))
        hc = client.get("/report?fmt=html&range=30d&s=overview&s=errors&s=organization&s=resources")
        check("report: HTML draws the charts as inline SVG (no script), masked like the tables",
              hc.status_code == 200 and hc.text.count("<svg") >= 10 and "<script" not in hc.text
              and "Execution timeline" in hc.text and "Top failing workflows" in hc.text and not leaks(hc.text),
              f"{hc.text.count('<svg')} {leaks(hc.text)}")
        plain = client.get("/export/timeline/pdf?range=30d")
        check("export: the PDF of a dataset with charts holds them (drawn as vector shapes)",
              plain.status_code == 200 and plain.content.startswith(b"%PDF")
              and len(plain.content) > len(client.get("/export/by_status/pdf?range=30d").content) + 3000,
              str(len(plain.content)))
        z = client.get("/report?fmt=csv&range=30d&s=overview&s=executions")
        with zipfile.ZipFile(io.BytesIO(z.content)) as arch:
            names = set(arch.namelist())
            ex_rows = arch.read(next(n for n in names if n.endswith("_executions/executions.csv"))).decode("utf-8-sig").count("\r\n") - 1
            everything = " ".join(arch.read(n).decode("utf-8-sig") for n in names)
        check("report: CSV is a zip with one file per table; the data formats hold the full tables",
              z.headers["content-type"] == "application/zip" and {"README.txt", "01_overview/kpis.csv"} <= names
              and ex_rows > 1000 and not leaks(everything), f"{sorted(names)[:4]} {ex_rows}")
        pdf = client.get("/report?fmt=pdf&range=7d&s=overview&s=license")
        check("report: PDF", pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and len(pdf.content) > 8000)
        check("report: unknown format is 404, unknown section is 400",
              client.get("/report?fmt=doc").status_code == 404 and client.get("/report?fmt=html&s=nope").status_code == 400)
        check("unknown workflow is a 404", client.get("/workflows/nope").status_code == 404)
        check("unknown dataset is a 404", client.get("/api/data/nope").status_code == 404)
        with TestClient(create_app(make_config(redact_persons=False, show_sql=False, **overrides))) as named:
            login(named, "mehmet", "mehmet-dev-pass")
            people = named.get("/api/data/users").json()
            shown = " ".join(str(v) for r in people["rows"] for v in r.values())
            check("redact_persons off (the default): user names and e-mails are shown, everything else stays masked",
                  Config.model_fields["redact_persons"].default is False and "@" in shown and "A. Y." not in shown
                  and people["meta"]["redacted"] is True and not leaks(named.get("/api/data/error_list?range=30d").text),
                  shown[:120])
        about = client.get("/api/data/license_modes").json()["meta"]["info"]
        check("every card says what it shows, how to read it and why it matters",
              set(about) == {"what", "read", "why"} and "counts towards the quota" in about["what"]
              and all(client.get(f"/api/data/{n}?range=7d").json()["meta"].get("info") for n in ("kpis", "heatmap", "system")))
        sysrows = {r["key"]: r["value"] for r in client.get("/api/data/system").json()["rows"]}
        home = client.get("/").text
        check("the n8n version is read from n8n's own version history and shown in the sidebar and on System",
              re.fullmatch(r"\d+\.\d+\.\d+", sysrows.get("n8n version", "")) is not None
              and f'<span class="ver">{sysrows["n8n version"]}</span>' in home, str(sysrows.get("n8n version")))
        check("no SQL is sent unless show_sql is on", "sql" not in client.get("/api/data/workflow_stats?range=7d").json()["meta"])
        r = client.get("/")
        check("strict CSP + no-store headers", "script-src 'self'" in r.headers["content-security-policy"]
              and r.headers["cache-control"] == "no-store" and "<script>" not in r.text and "style=" not in r.text)

        # ---- exports
        from openpyxl import load_workbook
        for name in ("error_list", "workflow_stats", "executions", "credential_usage", "kpis"):
            for fmt in ("csv", "xlsx", "pdf"):
                r = client.get(f"/export/{name}/{fmt}?range=30d")
                ok = r.status_code == 200 and len(r.content) > 200
                detail = str(r.status_code)
                if ok and fmt == "csv":
                    txt = r.content.decode("utf-8-sig")
                    ok = r.content[:3] == b"\xef\xbb\xbf" and txt.count("\r\n") > 1 and not leaks(txt)
                    detail = str(leaks(txt))
                elif ok and fmt == "xlsx":
                    wb = load_workbook(io.BytesIO(r.content))
                    cells = " ".join(str(c) for row in wb["Data"].iter_rows(values_only=True) for c in row)
                    info = " ".join(str(c) for row in wb["Info"].iter_rows(values_only=True) for c in row)
                    ok = wb["Data"].max_row > 1 and not leaks(cells) and "redacted" in info
                    detail = str(leaks(cells))
                elif ok:
                    ok = r.content[:5] == b"%PDF-"
                if not ok:
                    check(f"export {name}.{fmt}", False, detail)
        check("CSV / Excel / PDF exports for 5 datasets", not any(not ok for n, ok, _ in RESULTS if n.startswith("export ")))
        r = client.get("/export/executions/csv?range=30d&status=failed")
        rows = r.content.decode("utf-8-sig").strip().split("\r\n")
        check("export honours filters and is not limited to one page", 500 < len(rows) - 1 == ex_count(client), f"{len(rows) - 1}")
        os.makedirs("data/verify", exist_ok=True)
        for fmt in ("csv", "xlsx", "pdf"):
            with open(f"data/verify/error_groups.{fmt}", "wb") as fh:
                fh.write(client.get(f"/export/error_groups/{fmt}?range=30d").content)

        # ---- a second account sees exactly the same
        if label.startswith("direct"):
            client.post("/logout", data={"csrf": re.search(r'data-csrf="([^"]+)"', client.get("/").text).group(1)})
            check("logout ends the session", client.get("/api/data/kpis").status_code == 401)
            check("LDAP: second account login ok", login(client, "ayse", "ayse-dev-pass").status_code == 303)
        else:
            client.post("/logout", data={"csrf": re.search(r'data-csrf="([^"]+)"', client.get("/").text).group(1)})
            login(client, "ayse", "ayse-dev-pass")

        # ---- user analytics
        body = client.get("/api/data/users?range=30d")
        us = {r["user_id"][-1]: r for r in body.json()["rows"]
              if r["user_id"].startswith("00000000-0000-4000-8000") and r["kind"] == "person"}
        service = [r for r in body.json()["rows"] if r["kind"] == "service"]
        check("users: the accounts n8n made for agents are told apart and not flagged as people",
              len(service) == 4 and all(r["role"] == "agent" and not r["flags"] for r in service)
              and "Seats in use: 5 active" in body.json()["meta"]["note"], body.json()["meta"]["note"])
        check("users: risky accounts are flagged",
              len(us) == 5 and "disabled, owns active workflows" in us["4"]["flags"] and "inactive 90+ days" in us["3"]["flags"]
              and {"never signed in", "admin without MFA"} <= set(us["5"]["flags"]) and not us["1"]["flags"],
              str({n: r["flags"] for n, r in us.items()}))
        check("users: ownership and activity are attributed; names and e-mails are masked",
              us["3"]["active_workflows"] == 1 and us["3"]["executions"] > 500 and us["1"]["team_projects"] == 2
              and us["1"]["versions"] >= 1 and us["1"]["user"] == "A. Y." and "@" in us["1"]["email"] and not leaks(body.text),
              str(us["1"]))
        pm = client.get("/api/data/project_members").json()["rows"]
        check("project members list the team roles", len(pm) == 5 and {r["role"] for r in pm} == {"admin", "editor", "viewer"}, str(pm)[:200])
        lc = client.get("/api/data/license_limit_changes")
        check("limit changes: n8n's audit trail, with the person masked and no login name",
              len(lc.json()["rows"]) == 3 and {r["field"] for r in lc.json()["rows"]} == {"Instance limit", "Project limit"}
              and all(r["by"] == "A. Y." for r in lc.json()["rows"]) and not leaks(lc.text), lc.text[:300])
        person = "00000000-0000-4000-8000-000000000003"
        mine = client.get(f"/api/data/project_members?user={person}").json()["rows"]
        up = client.get(f"/users/{person}?range=30d")
        check("user page: one person's access and workflows, masked",
              up.status_code == 200 and "Z. K." in up.text and not leaks(up.text) and {r["user_id"] for r in mine} == {person}
              and any(r["type"] == "personal" for r in mine) and client.get("/users/no-such-user").status_code == 404,
              str(mine)[:200])
        hits = client.get("/api/search", params={"q": "z. k."}).json()["results"]
        real = client.get("/api/search", params={"q": "zeynep"}).json()["results"]
        check("search: users are found by the name shown, never by the masked real name",
              any(r["kind"] == "User" and r["href"] == f"/users/{person}" for r in hits) and not any(r["kind"] == "User" for r in real),
              str(hits)[:200])
        own = client.get("/api/data/executions?range=30d&size=5").json()["columns"]
        check("an owner name links to the user page", next(c["link"] for c in own if c["key"] == "owner") == "/users/{owner_id}")
        page = client.get("/users")
        check("the Users page opens", page.status_code == 200 and not leaks(page.text))

        # ---- resources
        def rows_of(name: str, query: str = "", key: str = "name") -> dict:
            got = client.get(f"/api/data/{name}?range=30d{query}")
            assert got.status_code == 200 and not leaks(got.text), f"{name}: {got.status_code} {leaks(got.text)}"
            return {r[key]: r for r in got.json()["rows"]}
        cr = rows_of("credentials")
        check("credentials: ownership, sharing and use, with the risky ones flagged",
              len(cr) == 7 and cr["Bank API key"]["flags"] == ["no owner"] and cr["Bank API key"]["workflows"] == 1
              and {"not used", "owner disabled"} <= set(cr["Legacy FTP account"]["flags"])
              and cr["Corporate SMTP"]["shared_with"] == 2 and "available to everyone" in cr["Corporate SMTP"]["flags"]
              and cr["OpenAI"]["agents"] == 3 and cr["OpenAI"]["owner"] == "Z. K." and cr["OpenAI"]["shared_projects"] == ["Operations"]
              and cr["ERP Postgres (prod)"]["project"] == "Operations" and cr["ERP Postgres (prod)"]["workflows"] >= 5,
              str({k: (v["flags"], v["shared_with"], v["agents"]) for k, v in cr.items()}))
        mk = rows_of("credentials", "&project=projPazarlama0001")
        check("credentials: a project sees what it owns and what is shared with it", set(mk) == {"ERP Postgres (prod)", "Corporate SMTP"}, str(set(mk)))
        ct = rows_of("credential_types", key="type")
        check("credential types add up", sum(t["credentials"] for t in ct.values()) == 7 and ct["httpBasicAuth"]["unused"] == 1)
        dt = rows_of("data_tables")
        check("data tables: definitions only",
              len(dt) == 3 and dt["Order ledger"]["columns"] == 4 and dt["Order ledger"]["project"] == "Operations"
              and "customerEmail" in dt["Order ledger"]["column_names"] and "2 string" in dt["Order ledger"]["column_types"],
              str(dt)[:300])
        va = client.get("/api/data/variables").json()
        check("variables: names and scope, never a value",
              len(va["rows"]) == 4 and "value" not in {c["key"] for c in va["columns"]}
              and [r["overrides_global"] for r in va["rows"] if r["key"] == "REGION" and r["scope"] == "project"] == [True]
              and sum(1 for r in va["rows"] if r["scope"] == "global") == 2
              and len(client.get("/api/data/variables?project=projOperasyon0001").json()["rows"]) == 3, str(va["rows"])[:300])
        pk = rows_of("community_packages", key="package")
        check("community packages: what is installed and whether a workflow needs it",
              pk["n8n-nodes-acme"]["workflows"] == 1 and pk["n8n-nodes-acme"]["nodes"] == 2 and not pk["n8n-nodes-acme"]["flags"]
              and pk["n8n-nodes-unused-toolkit"]["flags"] == ["not used"], str(pk)[:300])
        rp = rows_of("resource_projects", key="project")
        ops = rp["Operations"]
        check("resources by project: every kind is counted where it lives",
              (ops["workflows"], ops["credentials"], ops["shared_credentials"], ops["data_tables"], ops["variables"], ops["agents"])
              == (6, 4, 1, 1, 1, 2) and rp["(instance-wide)"]["variables"] == 2 and rp["Marketing"]["shared_credentials"] == 2,
              str({k: v for k, v in ops.items() if isinstance(v, int)}) + str(rp.get("(instance-wide)")))
        rk = rows_of("resource_kpis", key="key")
        check("resource totals", (rk["credentials"]["value"], rk["data_tables"]["value"], rk["variables"]["value"],
                                  rk["agents"]["value"], rk["api_keys"]["value"], rk["packages"]["value"]) == (7, 3, 4, 3, 4, 2)
              and rk["users"]["value"] >= 5, str({k: v["value"] for k, v in rk.items()}))

        # ---- roles and access
        ro = rows_of("roles", key="role")
        check("roles: n8n's own catalogue with scopes and how often each is assigned",
              len(ro) >= 14 and ro["global:admin"]["assigned"] == 2 and ro["global:agent"]["assigned"] == 4
              and ro["project:editor"]["assigned"] == 2 and ro["project:viewer"]["active"] == 1
              and ro["credential:owner"]["assigned"] >= 6 and ro["workflow:owner"]["assigned"] >= 11
              and ro["global:owner"]["scopes"] > ro["global:member"]["scopes"] > 0
              and set(rows_of("roles", "&type=project", key="role")) == {r for r in ro if r.startswith("project:")},
              str({k: (v["assigned"], v["scopes"]) for k, v in ro.items()}))
        rs = client.get("/api/data/role_scopes?role=project:viewer").json()["rows"]
        check("role scopes: one row per permission, for one role on request",
              len(rs) == ro["project:viewer"]["scopes"] and {r["role"] for r in rs} == {"project:viewer"}
              and all(r["scope"] == f"{r['resource']}:{r['action']}" for r in rs), str(rs[:2]))
        ir = rows_of("instance_roles", key="role")
        check("instance roles: accounts, and admins without MFA", ir["admin"]["users"] == 2 and ir["admin"]["no_mfa"] == 1
              and ir["member"]["disabled"] == 1 and ir["agent"]["service"] == 4 and ir["agent"]["no_mfa"] == 0, str(ir))
        pa = rows_of("project_access", key="project")
        check("project access: role counts and projects that hang on one admin",
              (pa["Operations"]["members"], pa["Operations"]["admins"], pa["Operations"]["editors"], pa["Operations"]["viewers"])
              == (3, 1, 1, 1) and pa["Operations"]["flags"] == ["single admin"] and pa["Marketing"]["members"] == 2, str(pa))
        ak = rows_of("api_keys", key="label")
        check("API keys: owner, scopes and last use, with stale and orphaned keys flagged — and no key",
              len(ak) == 4 and {"account disabled", "unused 90+ days"} <= set(ak["Old laptop script"]["flags"])
              and ak["Never used key"]["flags"] == ["never used"] and not ak["CI deployments"]["flags"]
              and ak["CI deployments"]["scopes"] == 3 and "workflow:activate" in ak["CI deployments"]["scope_list"]
              and ak["CI deployments"]["user"] == "A. Y." and ak["Grafana export"]["flags"] == ["unused 90+ days"]
              and len(client.get("/api/data/api_keys?user=00000000-0000-4000-8000-000000000002").json()["rows"]) == 1,
              str({k: v["flags"] for k, v in ak.items()}))
        ua = {r["user_id"][-3:]: r for r in client.get("/api/data/user_access").json()["rows"]}
        fnd = client.get("/api/data/account_findings").json()["rows"]
        flagged = {r["user_id"] for r in client.get("/api/data/users").json()["rows"] if r["flags"]}
        one = client.get(f"/api/data/account_findings?user={fnd[0]['user_id']}").json()["rows"] if fnd else []
        ts = rows_of("time_saved", key="workflow_id")
        tk = rows_of("time_saved_kpis", key="key")
        check("time saved: minutes per run from the workflow settings, hours from n8n's own totals",
              ts["wfSiparisSync001"]["per_run_min"] == 4 and ts["wfSiparisSync001"]["saved_h"] > 100
              and ts["wfAiDestek000008"]["mode"] == "not set" and not ts["wfAiDestek000008"]["saved_h"]
              and abs(tk["saved_h"]["value"] - sum(r["saved_h"] or 0 for r in ts.values())) < 1
              and client.get("/api/data/time_saved?range=30d").json()["meta"]["source"] == "insights", str(tk)[:200])
        est = client.get("/api/data/time_saved?range=30d&mode=webhook").json()
        est_rows = {r["workflow_id"]: r for r in est["rows"]}
        check("time saved: with a trigger filter it is estimated from the executions, and says so",
              est["meta"]["source"] == "estimate" and est_rows["wfSiparisSync001"]["saved_h"] > 100
              and not est_rows.get("wfFaturaMail0002", {}).get("saved_h"), str(est["meta"])[:160])
        long_tl = client.get("/api/data/timeline?range=180d").json()
        early = long_tl["rows"][:8]
        long_k = {r["key"]: r["value"] for r in client.get("/api/data/kpis?range=180d").json()["rows"]}
        short_k = {r["key"]: r["value"] for r in client.get("/api/data/kpis?range=30d").json()["rows"]}
        stored = client.get("/api/data/executions?range=180d&size=1").json()["meta"]["total"]
        check("a range that reaches past the stored executions is completed from n8n's insights totals",
              all(r["total"] > 0 and r["p95_ms"] is None for r in early) and "insights totals" in long_tl["meta"].get("note", "")
              and long_k["total"] > stored * 1.5 and "note" not in client.get("/api/data/kpis?range=7d").json()["meta"]
              and short_k["total"] < long_k["total"], f"{long_k['total']} vs {stored}")
        check("…but not when a filter asks for what the totals do not record",
              client.get("/api/data/timeline?range=180d&status=failed").json()["rows"][0]["total"] == 0)
        hist = client.get("/api/data/insights_history?range=180d").json()["rows"]
        check("long-term totals: n8n's own counts, marked where the executions are gone",
              hist[0]["total"] > 0 and hist[0]["stored"] is False and hist[-1]["stored"] is True and hist[2]["saved_h"] > 0)
        proj = client.get("/projects/projPazarlama0001").text
        check("a project page offers only its own workflows in the picker",
              'name="workflow"' in proj and "wfSiparisSync001" not in proj.split('name="workflow"')[1].split("</select>")[0])
        pg, ag = client.get("/users").text, client.get("/agents").text
        check("the filter bar offers a page only what it can use, and cards carry their own filters",
              'name="range"' in pg and 'name="status"' not in pg and 'name="project"' in ag
              and 'name="workflow"' not in ag and 'data-controls="agent|Agent|@ds:agents' in ag)
        one_agent = client.get("/api/data/agents").json()["rows"][0]
        check("a card filter narrows its own dataset (agent runs of one agent)",
              sum(r["runs"] for r in client.get(f"/api/data/agent_status?range=30d&agent={one_agent['agent_id']}").json()["rows"])
              <= sum(r["runs"] for r in client.get("/api/data/agent_status?range=30d").json()["rows"]))
        check("account findings: one row per flag, and one account on its own",
              bool(fnd) and flagged <= {r["user_id"] for r in fnd} and fnd[0]["status"] == "critical"
              and one and {r["user_id"] for r in one} == {fnd[0]["user_id"]}, str(fnd)[:200])
        check("access per user: sign-in method, project roles, reach and risky leftovers",
              ua["001"]["reach"].startswith("every project") and ua["001"]["sign_in"] == ["email"] and ua["001"]["admin_of"] == 2
              and ua["002"]["sign_in"] == ["ldap"] and ua["002"]["project_roles"] == ["Operations: editor"]
              and ua["002"]["workflows"] == 7 and ua["002"]["credentials"] == 5 and ua["001"]["credentials"] == 7
              and "disabled, still has an API key" in ua["004"]["flags"] and "admin without MFA" in ua["005"]["flags"]
              and ua["100"]["kind"] == "service" and ua["100"]["sign_in"] is None,
              str({k: (v["reach"], v["workflows"], v["credentials"], v["flags"]) for k, v in ua.items()}))

        # ---- agents
        ag = rows_of("agents")
        tri = ag["Support triage agent"]
        kp = rows_of("agent_kpis", key="key")
        tl = client.get("/api/data/agent_timeline?range=30d").json()["rows"]
        md = rows_of("agent_models", key="model")
        stt = rows_of("agent_status", key="status")
        check("agents: inventory, dependencies and run counters",
              len(ag) == 4 and tri["state"] == "published" and tri["mcp"] is True and (tri["workflows"], tri["credentials"]) == (2, 2)
              and tri["runs"] > 500 and tri["tokens"] > 0 and tri["cost"] > 0 and tri["threads"] < tri["runs"]
              and ag["Campaign ideas (draft)"]["state"] == "draft" and ag["Campaign ideas (draft)"]["runs"] == 0
              and ag["Old assistant"]["state"] == "archived" and ag["Old assistant"]["project"] == "(instance-wide)"
              and ag["Invoice helper"]["error_rate"] > tri["error_rate"], str({k: (v["state"], v["runs"]) for k, v in ag.items()}))
        total = sum(a["runs"] for a in ag.values())
        check("agents: totals, timeline, models and states agree with each other",
              kp["runs"]["value"] == total == sum(b["runs"] for b in tl) == sum(m["runs"] for m in md.values())
              == sum(s["runs"] for s in stt.values()) and kp["failed"]["value"] == stt["error"]["runs"]
              and set(md) == {"gpt-4.1-mini", "claude-sonnet-4-5"} and kp["cost"]["value"] > 0 and kp["p95_ms"]["value"] > 0
              and kp["runs"]["prev"] is not None, f"{kp['runs']['value']} {total} {set(md)}")
        check("agents: the project filter applies to the list and to the runs",
              set(rows_of("agents", "&project=projPazarlama0001")) == {"Campaign ideas (draft)"}
              and rows_of("agent_kpis", "&project=projPazarlama0001", key="key")["runs"]["value"] == 0
              # compared with the list under the same filter, asked at the same moment: the 30-day window keeps moving
              and rows_of("agent_kpis", "&project=projOperasyon0001", key="key")["runs"]["value"]
              == sum(a["runs"] for a in rows_of("agents", "&project=projOperasyon0001").values()) > 0)
        rep = client.get("/report?fmt=html&range=30d&s=access&s=resources&s=agents")
        check("report: the access, resources and agents sections",
              rep.status_code == 200 and all(f'id="{n}"' in rep.text for n in ("roles", "user_access", "api_keys", "credentials",
                                                                             "data_tables", "variables", "agents", "agent_models"))
              and not leaks(rep.text), str(leaks(rep.text)))
        up2 = client.get("/users/00000000-0000-4000-8000-000000000100")
        check("the page of a service account says so", up2.status_code == 200 and "service account" in up2.text)
    return


def ex_count(client) -> int:
    return client.get("/api/data/executions?range=30d&status=failed&size=1").json()["meta"]["total"]


def main() -> None:
    try:
        run("direct: n8n PostgreSQL, n8n's own login, LDAP")
        replica = os.path.abspath("data/verify/replica.db")
        for f in (replica, replica + "-wal", replica + "-shm"):
            if os.path.exists(f):
                os.remove(f)
        s = make_config(etl_enabled=True, replica_url=f"sqlite:///{replica}", etl_error_batch=5000)
        from app.state import AppState
        st = AppState(s)
        watch(st.source_engine)
        first = st.etl.run_once()
        second = st.etl.run_once()
        st.dispose()
        print("\n== ETL", first, second)
        check("ETL copies executions and extracts errors", first.get("executions", 0) > 30000 and first.get("errors", 0) > 1000, str(first))
        check("ETL second pass is incremental", second.get("executions") == 0 and "error" not in second, str(second))
        with open(replica, "rb") as fh:
            blob = fh.read()
        found = [s_ for s_ in FORBIDDEN if s_.encode() in blob]
        check("replica file holds no secrets / PII at rest", not found, str(found))
        run("replica: SQLite ETL copy", analytics_source="replica", replica_url=f"sqlite:///{replica}")
        # the same replica in PostgreSQL: a database of its own in the dev server, made new for every run
        from sqlalchemy import create_engine
        admin = create_engine(OWNER_URL, isolation_level="AUTOCOMMIT")
        with admin.connect() as conn:
            conn.execute(text("DROP DATABASE IF EXISTS ni_replica_verify WITH (FORCE)"))
            conn.execute(text("CREATE DATABASE ni_replica_verify"))
        admin.dispose()
        pg_replica = OWNER_URL.rsplit("/", 1)[0] + "/ni_replica_verify"
        st = AppState(make_config(etl_enabled=True, replica_url=pg_replica, etl_error_batch=5000))
        first = st.etl.run_once()
        second = st.etl.run_once()
        st.dispose()
        print("\n== ETL (PostgreSQL)", first, second)
        check("ETL into a PostgreSQL replica copies executions, errors and n8n's totals",
              first.get("executions", 0) > 30000 and first.get("errors", 0) > 1000 and first.get("insights", 0) > 1000
              and second.get("executions") == 0 and "error" not in second and not os.path.exists("data/etl.lock"), str(first))
        run("replica: PostgreSQL ETL copy", analytics_source="replica", replica_url=pg_replica)
        touched = sorted({c for c in NEVER_SELECTED for s_ in STATEMENTS if c in s_})
        writes = sorted({s_.split(None, 1)[0].upper() for s_ in STATEMENTS} - {"SELECT", "WITH", "SHOW"})
        check(f"none of the {len(STATEMENTS)} statements sent to n8n selects a secret column, and all are reads",
              len(STATEMENTS) > 150 and not touched and not writes, f"{touched} {writes}")
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("verification run completed", False, "exception")
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
