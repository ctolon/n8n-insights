import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from starlette.datastructures import QueryParams

from app.analytics.base import Col, Result
from app.auth import LoginThrottle, hash_password, local_authenticate, login_allowed, verify_password
from app.config import Config, Secrets
from app.db import ReadOnlyViolation, make_engine
from app.exports import to_csv, to_pdf, to_xlsx
from app.filters import Filters

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


def F(q: str) -> Filters:
    return Filters.from_query(QueryParams(q), "Europe/Istanbul", 400, now=NOW)


def test_filter_parsing_and_bounds():
    f = F("range=24h&status=failed,success&status=bogus&workflow=a&workflow=b&min_ms=-5&grain=nope")
    assert f.end - f.start == timedelta(days=1) and f.statuses == ["failed", "success"] and f.workflow_ids == ["a", "b"]
    assert f.min_ms is None and f.grain == "auto" and f.resolved_grain() == "hour"
    f = F("range=custom&from=2026-11-01&to=2026-11-30")  # local dates, end inclusive
    assert f.start == datetime(2026, 10, 31, 21, 0, tzinfo=UTC) and f.end == datetime(2026, 11, 30, 21, 0, tzinfo=UTC)
    assert F("range=custom&from=x&to=y").preset == "7d"            # unparseable -> default
    assert F("range=custom&from=2020-01-01&to=2026-12-01").span == timedelta(days=400)  # capped
    assert F("range=90d&grain=hour").resolved_grain() == "day"      # no 2000-bucket charts


def test_sqlite_engine_is_read_only(tmp_path):
    path = tmp_path / "n8n.sqlite"
    con = sqlite3.connect(path)
    con.execute("create table t (x)")
    con.execute("insert into t values (1), (2), (3), (4)")
    con.commit()
    con.close()
    eng = make_engine(f"sqlite:///{path}", read_only=True)
    with eng.connect() as c:
        assert c.execute(text("select ni_percentile(x, 0.5) from t")).scalar() == 2.5
        with pytest.raises(ReadOnlyViolation):
            c.execute(text("delete from t"))
        with pytest.raises(Exception, match="readonly|read-only|query_only"):
            c.connection.driver_connection.execute("insert into t values (9)")  # past the guard: SQLite itself refuses


def test_ldap_allowed_users():
    def cfg(**kw):
        return Config(secrets=Secrets(database_url="sqlite:///x", secret_key="k" * 32), **kw)
    assert login_allowed(cfg(), "anyone")  # no list, no restriction
    listed = cfg(ldap_allowed_users=" jdoe, ASmith ,")
    assert login_allowed(listed, "JDoe") and login_allowed(listed, "asmith ")
    assert not login_allowed(listed, "jdoe2") and not login_allowed(listed, "") and not login_allowed(listed, "*")
    assert login_allowed(cfg(ldap_allowed_users=["jdoe"]), "jdoe")  # a JSON list in the config file


def test_local_auth_and_throttle():
    h = hash_password("correct-password")
    assert verify_password("correct-password", h) and not verify_password("wrong", h) and not verify_password("x", "garbage")
    s = Config(auth_mode="local", secrets=Secrets(database_url="sqlite:///x", secret_key="k" * 32,
                                                   local_users=f"alice:{h},bob:viewer:{h}"))
    assert local_authenticate(s, "alice", "correct-password").username == "alice"
    assert local_authenticate(s, "bob", "correct-password").username == "bob"  # the older user:role:hash form
    assert local_authenticate(s, "alice", "wrong") is None and local_authenticate(s, "nobody", "correct-password") is None
    t = LoginThrottle(3, 15)
    for _ in range(3):
        assert not t.blocked("u")
        t.fail("u")
    assert t.blocked("u") and not t.blocked("other")


def test_secret_key_must_be_long():
    with pytest.raises(Exception):
        Secrets(database_url="sqlite:///x", secret_key="short")


def test_exports():
    res = Result([Col("name", "Name"), Col("n", "Count", "int"), Col("d", "Duration", "ms"), Col("r", "Rate", "pct"),
                  Col("tags", "Tags", "list"), Col("ok", "Active", "bool")],
                 [{"name": "=HYPERLINK(\"http://evil\")", "n": 3, "d": 1234.5, "r": 12.345, "tags": ["a", "b"], "ok": True},
                  {"name": "Zoë → Ångström", "n": None, "d": None, "r": None, "tags": [], "ok": False}])
    csv = to_csv(res).decode("utf-8-sig")
    assert csv.splitlines()[0] == "Name,Count,Duration (ms),Rate (%),Tags,Active"
    assert "'=HYPERLINK" in csv and ",3,1234.5,12.345,\"a, b\",Yes" in csv        # formula neutralised
    from io import BytesIO

    from openpyxl import load_workbook
    ws = load_workbook(BytesIO(to_xlsx(res, "Title", [("Filter", "x")])))["Data"]
    assert ws["A2"].value.startswith("'=") and ws["A2"].data_type == "s" and ws["B2"].value == 3 and ws["C2"].value == 1234.5
    pdf = to_pdf(res, "Title éüñß", [("Time range", "a → b")])
    assert pdf[:5] == b"%PDF-" and len(pdf) > 1500


def test_ttl_cache_expires_and_stays_bounded():
    from app.analytics.base import TTLCache
    cache, calls = TTLCache(60, max_items=3), []
    assert cache.get("a", lambda: calls.append(1) or "A") == "A" and cache.get("a", lambda: calls.append(1) or "B") == "A"
    assert len(calls) == 1 and cache.peek("missing") is None
    for k in "bcde":
        cache.put(k, k)
    assert len(cache._data) <= 3 and cache.peek("e") == "e"
    expired = TTLCache(0)
    expired.put("x", 1)
    assert expired.peek("x") is None


def test_licence_plan_prefers_n8n_and_falls_back_to_config():
    from datetime import date

    from app.analytics.license import period_bounds, resolve_plan
    key = {"database_url": "sqlite:///x", "secret_key": "k" * 40}
    none = {"instance": None, "unit": "month"}
    n8n = {"instance": 25000, "unit": "week"}
    cfg = Config(secrets=Secrets(**key), license_executions=30000, license_period="year", license_period_start="2025-03-15")
    assert resolve_plan(cfg, n8n) == {"quota": 25000, "kind": "week", "anchor": "", "source": "n8n"}
    assert resolve_plan(cfg, none) == {"quota": 30000, "kind": "year", "anchor": "2025-03-15", "source": "config"}
    forced = Config(secrets=Secrets(**key), license_executions=30000, license_source="config")
    assert resolve_plan(forced, n8n)["source"] == "config"
    only = Config(secrets=Secrets(**key), license_executions=30000, license_source="n8n")
    assert resolve_plan(only, none)["quota"] == 0 and resolve_plan(Config(secrets=Secrets(**key)), none)["source"] == "none"
    friday = date(2026, 12, 4)
    assert period_bounds("week", "", friday) == (date(2026, 11, 30), date(2026, 12, 7))  # Monday to Monday, as n8n
    assert period_bounds("day", "", friday) == (friday, date(2026, 12, 5))
    assert period_bounds("month", "", friday) == (date(2026, 12, 1), date(2027, 1, 1))
    assert period_bounds("year", "2025-03-15", friday) == (date(2026, 3, 15), date(2027, 3, 15))


def test_report_formats_escape_and_keep_every_table():
    import io
    import zipfile

    from openpyxl import load_workbook

    from app import reports

    def run(name):
        if name == "by_mode":
            raise RuntimeError("boom")
        return Result([Col("name", "Name"), Col("n", "Count", "int")],
                      [{"name": "<script>alert(1)</script>", "n": 3}, {"name": "=1+1", "n": 4}, {"name": "Zoë", "n": 5}])

    sections = reports.collect(["overview", "storage"], run, max_rows=2)
    assert [s.key for s in sections] == ["overview", "storage"] and reports.pick([])[0][0] == "overview"
    assert "executions" not in [s[0] for s in reports.pick([])]
    tables = [t for s in sections for t in s.tables]
    assert all(len(t.result.rows) == 2 and t.total == 3 for t in tables if t.result) and sum(t.result is None for t in tables) == 1

    page = reports.to_html(sections, "Report <b>", [("Range", "7d & more")]).decode()
    assert "<script" not in page and "&lt;script&gt;alert(1)" in page and "Report &lt;b&gt;" in page
    assert "First 2 of 3 rows." in page and "Not included: This table could not be produced." in page

    wb = load_workbook(io.BytesIO(reports.to_xlsx(sections, "Report", [("Range", "7d")])))
    assert wb.sheetnames[0] == "Summary" and len(wb.sheetnames) == len(tables)  # summary + every table but the failed one
    assert len({n.lower() for n in wb.sheetnames}) == len(wb.sheetnames) and all(len(n) <= 31 for n in wb.sheetnames)
    assert wb[wb.sheetnames[1]]["A3"].value == "'=1+1"  # formula injection is neutralised in a report too

    with zipfile.ZipFile(io.BytesIO(reports.to_csv_zip(sections, "Report", []))) as z:
        assert "01_overview/kpis.csv" in z.namelist() and "01_overview/by_mode.csv" not in z.namelist()
        assert "by_mode.csv — not included" in z.read("README.txt").decode()
    assert reports.to_pdf(sections, "Report", [("Range", "7d")]).startswith(b"%PDF")
    used = set()
    assert reports._sheet_name("a/b:c" * 20, used) != reports._sheet_name("a/b:c" * 20, used)


def test_api_needs_a_long_token_when_enabled():
    from app.config import api_tokens

    def secrets(tokens=""):
        return Secrets(database_url="sqlite:///x", secret_key="k" * 32, api_tokens=tokens)
    assert Config(secrets=secrets()).api_enabled is False
    with pytest.raises(ValueError, match="at least one token"):
        Config(secrets=secrets(), api_enabled=True)
    with pytest.raises(ValueError, match="at least 32"):
        Config(secrets=secrets("alerts:short"), api_enabled=True)
    ok = Config(secrets=secrets(f"alerts:{'a' * 40}, mail:{'b' * 40},broken"), api_enabled=True)
    assert api_tokens(ok.secrets) == {"alerts": "a" * 40, "mail": "b" * 40}


def test_sql_capture_is_literal_readable_and_scoped(tmp_path):
    from sqlalchemy import column, select, table

    from app.analytics.base import TTLCache
    from app.db import capture_sql, pretty_sql

    path = tmp_path / "c.db"
    with sqlite3.connect(path) as db:
        db.execute("create table t (id integer, name text)")
        db.execute("insert into t values (1, 'a'), (2, 'b')")
    engine = make_engine(f"sqlite:///{path}", read_only=True)
    t = table("t", column("id"), column("name"))
    stmt = select(t.c.id, t.c.name).where(t.c.id >= 1, t.c.name != "it's, AND ok").order_by(t.c.id)
    cache = TTLCache(60)
    with engine.connect() as c:
        c.execute(stmt)  # nothing is collected outside a capture
        with capture_sql() as seen:
            c.execute(stmt)
            c.execute(stmt)  # the same statement is listed once
            cache.get("names", lambda: c.execute(select(t.c.name)).all())  # a shared, cached lookup is not listed
        assert len(seen) == 1 and ":" not in seen[0] and "?" not in seen[0]
        assert "t.id >= 1" in seen[0] and "'it''s, AND ok'" in seen[0]  # values written in; text in quotes left alone
        assert seen[0].count("\n") == 5 and "\n  AND t.name" in seen[0] and "\nORDER BY t.id" in seen[0]
        assert c.exec_driver_sql(seen[0]).all() == [(1, "a"), (2, "b")]  # runs exactly as shown
    assert pretty_sql("SELECT f(a, b) FROM (SELECT x, y FROM t WHERE p AND q) AS s") == \
        "SELECT f(a, b) FROM (SELECT x, y FROM t WHERE p AND q) AS s"  # only the top level is broken up


def test_charts_are_drawn_from_a_result_and_escape_their_labels():
    from app import charts, reports

    rows = [{"bucket": f"2026-11-{d:02d}", "success": d * 3, "failed": d % 4, "other": 0, "error_rate": 10.0 + d,
             "prev_error_rate": 12.0, "p50_ms": 800 + d, "p95_ms": 4000 + 10 * d} for d in range(1, 15)]
    figs = charts.figures("timeline", Result([Col("bucket", "Time")], rows))
    assert [f.title for f in figs] == ["Execution timeline", "Error rate", "Execution duration"]
    assert figs[0].time_axis and figs[1].prev and "Nov 1" in charts.svg(figs[0]) and "stroke-dasharray" in charts.svg(figs[1])

    bars = charts.figures("by_mode", Result([Col("mode", "Mode")], [{"mode": "<script>x</script>", "total": 7},
                                                                    {"mode": "webhook", "total": 0}]))
    picture = charts.svg(bars[0])
    assert "<script" not in picture and "&lt;script&gt;" in picture and "webhook" not in picture  # empty bars are left out

    assert charts.figures("by_mode", Result([Col("mode", "Mode")], [{"mode": "manual", "total": 0}])) == []
    assert charts.figures("kpis", Result([Col("total", "Total", "int")], [{"total": 3}])) == []  # no chart declared
    auto = Result([Col("bucket", "Time")], [{"bucket": "2026-11-01", "g0": 2, "other": 1}],
                  {"series": [{"key": "g0", "label": "timeout"}, {"key": "other", "label": "Other groups"}]})
    assert "Other groups" in charts.svg(charts.figures("error_trend", auto)[0])
    many = Result([Col("role", "Role")], [{"role": f"r{i}", "active": 1, "disabled": 0} for i in range(50)])
    assert "first 30 of 50" in charts.svg(charts.figures("instance_roles", many)[0])
    assert all(name in reports.DATASETS for name in charts.CHARTS)

    sections = reports.collect(["overview"], lambda name: Result([Col("bucket", "Time")], [dict(r) for r in rows]), max_rows=2)
    page = reports.to_html(sections, "Report", []).decode()
    assert page.count("<svg") >= 3 and "<script" not in page and "Nov 13" in page  # charts use every row, not the first 2
    assert len(reports.to_pdf(sections, "Report", [])) > len(reports.to_pdf(
        reports.collect(["storage"], lambda name: Result([Col("x", "X")], [{"x": 1}]), max_rows=2), "Report", []))
    assert to_pdf(Result([Col("bucket", "Time")], rows), "Timeline", [], name="timeline").startswith(b"%PDF")


def test_every_dataset_says_what_it_is_for():
    from app import reports
    from app.analytics.info import INFO, about

    assert set(INFO) == set(reports.DATASETS)
    assert all(len(part) > 20 and part.endswith((".", "?\"")) for parts in INFO.values() for part in parts)
    assert set(about("kpis")) == {"what", "read", "why"} and about("nope") is None
