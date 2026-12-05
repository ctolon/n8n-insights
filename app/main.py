from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware

from . import __version__, exports, reports
from .analytics import DATASETS, Ctx, Unavailable, run_dataset
from .analytics.executions import execution_info
from .analytics.info import about
from .analytics.search import search
from .auth import AuthDenied, AuthUnavailable, LoginThrottle, authenticate
from .config import Config, api_tokens, get_config
from .db import SQL_MAX_STATEMENTS, capture_sql
from .filters import PRESETS, STATUSES, Filters
from .state import AppState

log = logging.getLogger("ni")
audit = logging.getLogger("ni.audit")
HERE = os.path.dirname(__file__)
UNCACHED = {"live"}  # datasets that describe "right now"


_assets = {"at": 0.0, "v": ""}


def asset_version() -> str:
    """Changes whenever a static file changes, so assets can be cached for a year (re-checked every few seconds)."""
    if _assets["v"] and time.monotonic() - _assets["at"] < 5:
        return _assets["v"]
    h = hashlib.sha1(__version__.encode())
    for root, _dirs, files in sorted(os.walk(os.path.join(HERE, "static"))):
        for name in sorted(files):
            st = os.stat(os.path.join(root, name))
            h.update(f"{name}:{st.st_size}:{st.st_mtime_ns}".encode())
    _assets.update(at=time.monotonic(), v=h.hexdigest()[:10])
    return _assets["v"]

NAV = [
    ("Monitor", [("/", "Overview", "overview"), ("/workflows", "Workflows", "workflows"),
                 ("/executions", "Executions", "executions")]),
    ("Analyze", [("/errors", "Error Intelligence", "errors"), ("/reliability", "Reliability", "reliability"),
                 ("/insights", "Insights", "insights"), ("/agents", "AI Agents", "agents"),
                 ("/dependencies", "Dependencies", "dependencies")]),
    ("Organization", [("/projects", "Projects", "projects"), ("/users", "Users", "users"),
                      ("/access", "Roles & access", "access"), ("/resources", "Resources", "resources"),
                      ("/license", "License usage", "license")]),
    ("Platform", [("/reports", "Reports", "reports"), ("/storage", "Storage", "storage"), ("/system", "System", "system")]),
]
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
       "connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")


def create_app(settings: Config | None = None) -> FastAPI:
    settings = settings or get_config()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.ni = await run_in_threadpool(AppState, settings)
        task = None
        if settings.etl_enabled and app.state.ni.etl is not None:
            async def loop():
                while True:
                    stats = await run_in_threadpool(app.state.ni.etl.run_once)
                    # a pass that left work behind is followed quickly instead of waiting the full interval
                    await asyncio.sleep(15 if stats.get("backlog") else settings.etl_interval_minutes * 60)
            task = asyncio.create_task(loop())
        yield
        if task:
            task.cancel()
        app.state.ni.dispose()

    app = FastAPI(title="n8n-insights", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None, root_path=settings.root_path)
    templates = Jinja2Templates(directory=os.path.join(HERE, "templates"))
    templates.env.filters["ms"] = exports.human_ms
    templates.env.filters["bytes"] = exports.human_bytes
    templates.env.globals["asset_v"] = asset_version
    throttle = LoginThrottle(settings.login_max_attempts, settings.login_window_minutes)
    base = settings.root_path.rstrip("/")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", CSP)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        if not request.url.path.startswith(base + "/static"):
            response.headers.setdefault("Cache-Control", "no-store")
        elif response.status_code == 200:  # versioned URLs (?v=...) never change; anything else is revalidated hourly
            response.headers["Cache-Control"] = ("public, max-age=31536000, immutable" if request.query_params.get("v")
                                                 else "public, max-age=3600")
        return response

    app.add_middleware(SessionMiddleware, secret_key=settings.secrets.secret_key.get_secret_value(), session_cookie="ni_session",
                       max_age=settings.session_hours * 3600, same_site="lax", https_only=settings.cookie_secure)
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")

    # ------------------------------------------------------------------ helpers
    def state(request: Request) -> AppState:
        return request.app.state.ni

    def current_user(request: Request) -> dict | None:
        if settings.auth_mode == "none":
            return {"u": "anonymous", "n": "Anonymous", "m": ""}
        user = request.session.get("user")
        if not user or time.time() - user.get("t", 0) > settings.session_hours * 3600:
            request.session.pop("user", None)
            return None
        return user

    def csrf_token(request: Request) -> str:
        token = request.session.get("csrf")
        if not token:
            token = request.session["csrf"] = secrets.token_urlsafe(24)
        return token

    def check_csrf(request: Request, token: str | None) -> None:
        expected = request.session.get("csrf")
        if not expected or not token or not secrets.compare_digest(expected, token):
            raise HTTPException(403, "CSRF validation failed")

    def make_ctx(request: Request, conn, user: dict, export: bool = False) -> Ctx:
        st = state(request)
        f = Filters.from_query(request.query_params, settings.timezone, settings.max_range_days)
        if f.folder_id:
            f.folder_ids = st.folder_descendants(conn, f.folder_id)
        args = {**request.query_params, **request.path_params}
        return Ctx(st, conn, f, args, user, export=export)

    def safe_next(target: str | None) -> str:
        if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
            return target
        return base + "/"

    # ------------------------------------------------------------------ health
    ready = {"at": 0.0, "ok": False}

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"status": "ok"}  # liveness: no I/O

    @app.get("/readyz", include_in_schema=False)
    def readyz(request: Request):
        if time.monotonic() - ready["at"] > 20:
            try:
                with state(request).engine.connect() as conn:
                    conn.execute(text("SELECT 1"))
                ready["ok"] = True
            except SQLAlchemyError:
                ready["ok"] = False
            ready["at"] = time.monotonic()
        return JSONResponse({"ready": ready["ok"]}, status_code=200 if ready["ok"] else 503)

    # ------------------------------------------------------------------ auth
    @app.get("/login", response_class=HTMLResponse, include_in_schema=False)
    def login_form(request: Request, next: str = ""):
        if current_user(request):
            return RedirectResponse(safe_next(next), status_code=303)
        return templates.TemplateResponse(request, "login.html", {
            "base": base, "csrf": csrf_token(request), "next": next, "error": None, "mode": settings.auth_mode,
            "version": __version__})

    @app.post("/login", response_class=HTMLResponse, include_in_schema=False)
    def login(request: Request, username: str = Form(""), password: str = Form(""), csrf: str = Form(""),
              next: str = Form("")):
        check_csrf(request, csrf)
        ip = request.client.host if request.client else "?"
        keys = (f"ip:{ip}", f"user:{username.strip().lower()}")
        error, status = None, 401
        if throttle.blocked(*keys):
            error, status = "Too many failed attempts. Try again later.", 429
        else:
            try:
                user = authenticate(settings, username, password)
            except AuthUnavailable as exc:
                log.error("login unavailable: %s", exc)
                user, error, status = None, "The authentication service is unreachable.", 503
            except AuthDenied as exc:
                audit.warning("login denied (%s) user=%s ip=%s", exc, username.strip()[:64], ip)
                user, error, status = None, "This account is not allowed to access the dashboard.", 403
            if user is not None:
                throttle.reset(keys[1])
                request.session.clear()  # new session on login
                request.session["user"] = user.to_session()
                csrf_token(request)
                audit.info("login ok user=%s ip=%s", user.username, ip)
                return RedirectResponse(safe_next(next), status_code=303)
            if error is None:
                throttle.fail(*keys)
                audit.warning("login failed user=%s ip=%s", username.strip()[:64], ip)
                error = "Invalid username or password."
        return templates.TemplateResponse(request, "login.html", {
            "base": base, "csrf": csrf_token(request), "next": next, "error": error, "mode": settings.auth_mode,
            "version": __version__}, status_code=status)

    @app.post("/logout", include_in_schema=False)
    def logout(request: Request, csrf: str = Form("")):
        check_csrf(request, csrf)
        user = request.session.get("user") or {}
        audit.info("logout user=%s", user.get("u"))
        request.session.clear()
        return RedirectResponse(base + "/login", status_code=303)

    # ------------------------------------------------------------------ pages
    # The filter bar offers a page only what its cards can use. A page that is not listed gets every execution filter.
    every = frozenset(("range", "workflow", "project", "owner", "status", "mode", "tag", "q", "folder", "active", "retry",
                       "min_ms", "max_ms", "grain"))
    filter_sets = {
        "workflows.html": ("range project owner mode tag q folder active",
                           "The workflow filters narrow the list; the time range and the trigger apply to the "
                           "execution numbers beside each workflow."),
        "projects.html": ("range mode tag active grain",
                          "Counts are executions in the time range; the tag and state narrow the workflows that are counted."),
        "users.html": ("range", "The time range applies to the execution and version counts. Accounts, roles and "
                                "findings always show the current state; narrow them with the filters of each table."),
        "agents.html": ("range project grain", "Agent runs in the time range. Agents are separate from workflow "
                                               "executions, so the execution filters do not apply here."),
        "storage.html": ("range workflow project owner tag q folder active grain", ""),
        "resources.html": ("project", "Resources show the current state, whatever the time range; narrow each table "
                                      "with its own filters."),
    }

    def page(request: Request, template: str, title: str, **extra):
        user = current_user(request)
        if user is None:
            target = request.url.path + (("?" + request.url.query) if request.url.query else "")
            return RedirectResponse(f"{base}/login?next={quote(target)}", status_code=303)
        st = state(request)
        with st.engine.connect() as conn:
            ctx = make_ctx(request, conn, user)
            try:
                opts = st.options(conn)
                more = {k: (v(ctx) if callable(v) else v) for k, v in extra.items()}
            finally:
                ctx.close()
        if any(v is None for k, v in more.items() if k.endswith("_required")):
            raise HTTPException(404, "Not found")
        scope = more.pop("wf_scope", None)  # a project or user page offers only its own workflows in the picker
        if scope is not None:
            opts["workflows"] = [w for w in opts["workflows"] if str(w["id"]) in scope]
        f = ctx.f
        tz = st.dia.tz
        return templates.TemplateResponse(request, template, {
            "base": base, "title": title, "nav": NAV,
            "user": user, "csrf": csrf_token(request), "opts": opts,
            "f": f, "presets": list(PRESETS), "statuses": STATUSES, "path": request.url.path,
            "qs": request.url.query, "from_local": f.start.astimezone(tz).strftime("%Y-%m-%dT%H:%M"),
            "to_local": f.end.astimezone(tz).strftime("%Y-%m-%dT%H:%M"), "tz": settings.timezone,
            "features": st.schema.features(), "n8n_url": settings.n8n_base_url.rstrip("/"),
            "redaction": st.redactor.enabled, "etl": st.etl is not None,
            "version": __version__, "n8n_version": st.n8n_version()["version"],
            "args": ctx.args, "replica": settings.use_replica, "show_sql": settings.show_sql,
            "fs": frozenset(filter_sets[template][0].split()) if template in filter_sets else every,
            "filter_note": filter_sets.get(template, ("", ""))[1], **more})

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def overview(request: Request):
        return page(request, "overview.html", "Overview")

    @app.get("/workflows", response_class=HTMLResponse, include_in_schema=False)
    def workflows(request: Request):
        return page(request, "workflows.html", "Workflows")

    @app.get("/workflows/{id}", response_class=HTMLResponse, include_in_schema=False)
    def workflow_detail(request: Request, id: str):
        def load(ctx: Ctx):
            w = ctx.inventory().get(id)
            if w is None:
                return None
            name = ctx.state.redactor.wfname(w["name"])
            owner = ctx.state.redactor.person(w["owner"])
            return {**{k: w[k] for k in ("id", "active", "archived", "tags", "project", "folder", "triggers")},
                    "name": name, "owner": owner, "owner_id": w["owner_id"], "project_id": w["project_id"],
                    "project": ctx.project_name(w), "nodes": len(w["nodes"]), "created": ctx.dia.local(w["created"]),
                    "updated": ctx.dia.local(w["updated"])}
        return page(request, "workflow.html", "Workflow", wf_required=load)

    @app.get("/executions", response_class=HTMLResponse, include_in_schema=False)
    def executions(request: Request):
        return page(request, "executions.html", "Executions")

    @app.get("/executions/{id}", response_class=HTMLResponse, include_in_schema=False)
    def execution_detail(request: Request, id: int):
        return page(request, "execution.html", f"Execution #{id}", ex_required=lambda ctx: execution_info(ctx, id))

    @app.get("/errors", response_class=HTMLResponse, include_in_schema=False)
    def errors(request: Request):
        return page(request, "errors.html", "Error Intelligence")

    @app.get("/reliability", response_class=HTMLResponse, include_in_schema=False)
    def reliability(request: Request):
        return page(request, "reliability.html", "Reliability", slo_target=settings.slo_target)

    @app.get("/projects", response_class=HTMLResponse, include_in_schema=False)
    def projects(request: Request):
        return page(request, "projects.html", "Projects")

    @app.get("/projects/{id}", response_class=HTMLResponse, include_in_schema=False)
    def project_detail(request: Request, id: str):
        def load(ctx: Ctx):
            people = ctx.directory()
            owned = [w for w in ctx.inventory().values() if w["project_id"] == id and not w["archived"]]
            p = people["projects"].get(id)
            if p is None and not owned:
                return None
            personal = (p or {}).get("type") == "personal"
            owner = people["users"].get(people["owner_of"].get(id, ""))
            if owned:
                name = ctx.project_name(owned[0])
            else:
                name = "Personal · " + (ctx.person(owner["name"]) if owner else id[:6]) if personal else p["name"] or id
            return {"id": id, "name": name, "type": (p or {}).get("type") or "team", "workflows": len(owned),
                    "active": sum(1 for w in owned if w["active"]),
                    "members": len(people["members"].get(id, [])) if people["available"] else None,
                    "owner": ctx.person(owner["name"]) if personal and owner else None,
                    "owner_id": owner["id"] if personal and owner else None}
        return page(request, "project.html", "Project", project_required=load,
                    wf_scope=lambda ctx: {w["id"] for w in ctx.inventory().values() if w["project_id"] == id})

    @app.get("/users", response_class=HTMLResponse, include_in_schema=False)
    def users(request: Request):
        return page(request, "users.html", "Users")

    @app.get("/access", response_class=HTMLResponse, include_in_schema=False)
    def access(request: Request):
        return page(request, "access.html", "Roles & access")

    @app.get("/resources", response_class=HTMLResponse, include_in_schema=False)
    def resources(request: Request):
        return page(request, "resources.html", "Resources")

    @app.get("/agents", response_class=HTMLResponse, include_in_schema=False)
    def agents(request: Request):
        return page(request, "agents.html", "AI Agents")

    @app.get("/users/{id}", response_class=HTMLResponse, include_in_schema=False)
    def user_detail(request: Request, id: str):
        def load(ctx: Ctx):
            people = ctx.directory()
            u = people["users"].get(id)
            if u is None:
                return None
            red = ctx.state.redactor
            owned = [w for w in ctx.inventory().values() if w["owner_id"] == id and not w["archived"]]
            last = u["last_active"]
            return {"id": id, "name": ctx.person(u["name"]), "role": u["role"], "disabled": u["disabled"], "mfa": u["mfa"],
                    "kind": u["kind"],
                    "email": red.email(u["email"]) if u["email"] else None,
                    "last_active": str(last)[:10] if last else None, "created": ctx.dia.local(u["created"]),
                    "workflows": len(owned), "active": sum(1 for w in owned if w["active"]),
                    "projects": sum(1 for members in people["members"].values() if any(uid == id for uid, _ in members))}
        return page(request, "user.html", "User", person_required=load,
                    wf_scope=lambda ctx: {w["id"] for w in ctx.inventory().values() if w["owner_id"] == id})

    @app.get("/license", response_class=HTMLResponse, include_in_schema=False)
    def license_usage(request: Request):
        from .analytics.license import SOURCES, resolve_plan
        plan = resolve_plan(settings, state(request).execution_limits())
        return page(request, "license.html", "License usage", quota=plan["quota"], period=plan["kind"],
                    source=SOURCES[plan["source"]])

    @app.get("/insights", response_class=HTMLResponse, include_in_schema=False)
    def insights(request: Request):
        return page(request, "insights.html", "Insights")

    @app.get("/dependencies", response_class=HTMLResponse, include_in_schema=False)
    def dependencies(request: Request):
        return page(request, "dependencies.html", "Dependencies")

    @app.get("/storage", response_class=HTMLResponse, include_in_schema=False)
    def storage(request: Request):
        return page(request, "storage.html", "Storage")

    @app.get("/reports", response_class=HTMLResponse, include_in_schema=False)
    def reports_page(request: Request):
        catalog = [(key, title, [(n, DATASETS[n].title) for n in names]) for key, title, names in reports.SECTIONS]
        return page(request, "reports.html", "Reports", catalog=catalog, default_sections=reports.DEFAULT_SECTIONS,
                    report_max_rows=settings.report_max_rows, api_enabled=settings.api_enabled)

    @app.get("/system", response_class=HTMLResponse, include_in_schema=False)
    def system(request: Request):
        return page(request, "system.html", "System")

    # ------------------------------------------------------------------ data + export
    def load_dataset(request: Request, name: str, export: bool = False, user: dict | None = None):
        user = user or current_user(request)
        if user is None:
            raise HTTPException(401, "Sign-in required")
        ds = DATASETS.get(name)
        if ds is None:
            raise HTTPException(404, "Unknown dataset")
        st = state(request)
        with st.engine.connect() as conn:
            ctx = make_ctx(request, conn, user, export=export)
            try:
                if not settings.show_sql:
                    return run_dataset(name, ctx), ctx, user
                with capture_sql() as statements:
                    result = run_dataset(name, ctx)
                result.meta["sql"] = list(statements)
                result.meta["sql_capped"] = len(statements) >= SQL_MAX_STATEMENTS
                result.meta["sql_dialect"] = st.engine.dialect.name
                return result, ctx, user
            finally:
                ctx.close()

    @app.get("/api/data/{name}", include_in_schema=False)
    def api_data(request: Request, name: str):
        return data_response(request, name, current_user(request))

    def data_response(request: Request, name: str, user: dict | None):
        cache = state(request).response_cache
        key = None
        if user is not None and cache.ttl > 0 and name not in UNCACHED:
            # every signed-in user sees the same data, so the answer never depends on the person
            key = (name, tuple(sorted(request.query_params.multi_items())))
            body = None if "no-cache" in request.headers.get("cache-control", "") else cache.peek(key)
            if body is not None:
                return Response(body, media_type="application/json")
        try:
            result, _ctx, _user = load_dataset(request, name, user=user)
        except Unavailable as exc:
            return {"columns": [], "rows": [], "meta": {"unavailable": str(exc), "title": DATASETS[name].title,
                                                         "info": about(name)}}
        except SQLAlchemyError as exc:
            log.exception("dataset %s failed", name)
            timeout = "timeout" in str(exc).lower() or "canceling statement" in str(exc).lower()
            return JSONResponse({"error": "The query timed out; narrow the range." if timeout
                                 else "The query could not be run."}, status_code=504 if timeout else 500)
        body = JSONResponse({"columns": [asdict(c) for c in result.columns], "rows": result.rows, "meta": result.meta}).body
        if key is not None:
            cache.put(key, body)
        return Response(body, media_type="application/json")

    @app.get("/api/search", include_in_schema=False)
    def api_search(request: Request, q: str = ""):
        """Jump-to search over workflows, projects, users and execution ids. It matches the names as this user
        sees them (redacted names are searched in their redacted form, so the search is no way around masking)."""
        user = current_user(request)
        if user is None:
            raise HTTPException(401, "Sign-in required")
        needle = q.strip().lower()[:80]
        if not needle:
            return {"results": []}
        st = state(request)
        with st.engine.connect() as conn:
            ctx = make_ctx(request, conn, user)
            try:
                return {"results": search(ctx, needle)}
            finally:
                ctx.close()

    @app.get("/export/{name}/{fmt}", include_in_schema=False)
    def export(request: Request, name: str, fmt: str):
        return export_response(request, name, fmt, None)

    def export_response(request: Request, name: str, fmt: str, user: dict | None):
        if fmt not in exports.FORMATS:
            raise HTTPException(404, "Unsupported format")
        try:
            result, ctx, user = load_dataset(request, name, export=True, user=user)
        except Unavailable as exc:
            raise HTTPException(409, str(exc)) from exc
        truncated = len(result.rows) > settings.export_max_rows
        result.rows = result.rows[:settings.export_max_rows]
        title = result.meta.get("title", name)
        st = state(request)
        info = ctx.f.describe(settings.timezone) + [
            ("Generated by", user.get("u", "")), ("Generated at", datetime.now(st.dia.tz).strftime("%Y-%m-%d %H:%M")),
            ("Rows", f"{len(result.rows)}" + (" (truncated at the limit)" if truncated else "")),
            ("Sensitive data", "redacted" if result.meta.get("redacted") else "NOT REDACTED"),
        ]
        if result.meta.get("note"):
            info.append(("Note", result.meta["note"]))
        body = exports.render(fmt, result, title, info, settings, name)
        audit.info("export user=%s dataset=%s fmt=%s rows=%d redacted=%s", user.get("u"), name, fmt, len(result.rows),
                   result.meta.get("redacted"))
        filename = f"n8n-insights_{name}_{datetime.now(st.dia.tz).strftime('%Y%m%d-%H%M')}.{fmt}"
        return Response(body, media_type=exports.FORMATS[fmt],
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    @app.get("/report", include_in_schema=False)
    def report(request: Request):
        user = current_user(request)
        if user is None:
            raise HTTPException(401, "Sign-in required")
        return report_response(request, user)

    def report_response(request: Request, user: dict):
        """Many datasets in one file. Each runs exactly as its page and single export do, with the same filters."""
        fmt = request.query_params.get("fmt", "xlsx")
        if fmt not in reports.FORMATS:
            raise HTTPException(404, "Unsupported format")
        keys = request.query_params.getlist("s")
        known = {key for key, _title, _names in reports.SECTIONS}
        if any(k not in known for k in keys):
            raise HTTPException(400, "Unknown report section")
        full = fmt in ("xlsx", "csv")  # the readable formats keep each table short; the data formats hold everything
        seen: dict = {}

        def run(name: str):
            result, ctx, _user = load_dataset(request, name, export=full, user=user)
            seen["ctx"] = ctx
            return result

        st = state(request)
        sections = reports.collect(keys, run, settings.export_max_rows if full else settings.report_max_rows)
        now = datetime.now(st.dia.tz)
        f = seen["ctx"].f if seen else Filters.from_query(request.query_params, settings.timezone, settings.max_range_days)
        tables = [t for s in sections for t in s.tables]
        info = f.describe(settings.timezone) + [
            ("Generated by", user.get("u", "")), ("Generated at", now.strftime("%Y-%m-%d %H:%M")),
            ("Sections", ", ".join(s.title for s in sections)),
            ("Tables", f"{sum(1 for t in tables if t.result is not None)} of {len(tables)}"),
            ("Sensitive data", "redacted" if st.redactor.enabled else "NOT REDACTED"),
        ]
        if not full:
            info.append(("Rows per table", f"at most {settings.report_max_rows}; Excel and CSV hold the full tables"))
        body = reports.render(fmt, sections, "n8n Insights report", info, settings)
        audit.info("report user=%s fmt=%s sections=%s tables=%d redacted=%s", user.get("u"), fmt,
                   ",".join(s.key for s in sections), len(tables), st.redactor.enabled)
        media, ext = reports.FORMATS[fmt]
        filename = f"n8n-insights_report_{now.strftime('%Y%m%d-%H%M')}.{ext}"
        return Response(body, media_type=media, headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    # ------------------------------------------------------------------ optional data API (bearer token)
    tokens = api_tokens(settings.secrets) if settings.api_enabled else {}
    api_throttle = LoginThrottle(settings.login_max_attempts, settings.login_window_minutes)

    def api_user(request: Request) -> dict:
        """The caller of /api/v1, named after its token. The API does not exist unless it is switched on."""
        if not settings.api_enabled:
            raise HTTPException(404, "Not found")
        ip = f"ip:{request.client.host if request.client else '?'}"
        if api_throttle.blocked(ip):
            raise HTTPException(429, "Too many failed attempts. Try again later.")
        scheme, _, given = request.headers.get("authorization", "").partition(" ")
        name = None
        if scheme.lower() == "bearer" and given.strip():
            for candidate, token in tokens.items():  # every token is compared, so timing does not tell which matched
                if secrets.compare_digest(token.encode(), given.strip().encode()):
                    name = candidate
        if name is None:
            api_throttle.fail(ip)
            audit.warning("api denied %s path=%s", ip, request.url.path)
            raise HTTPException(401, "A valid bearer token is required", headers={"WWW-Authenticate": "Bearer"})
        return {"u": f"api:{name}", "n": name, "m": ""}

    @app.get("/api/v1/datasets", include_in_schema=False)
    def v1_datasets(request: Request):
        api_user(request)
        in_report = {n: key for key, _title, names in reports.SECTIONS for n in names}
        return {"datasets": [{"name": n, "title": d.title, "section": in_report.get(n), "about": about(n)}
                             for n, d in DATASETS.items()],
                "sections": [{"key": key, "title": title, "datasets": names} for key, title, names in reports.SECTIONS],
                "formats": {"dataset": ["json", *exports.FORMATS], "report": list(reports.FORMATS)}}

    @app.get("/api/v1/datasets/{name}", include_in_schema=False)
    def v1_dataset(request: Request, name: str, format: str = "json"):
        user = api_user(request)
        audit.info("api user=%s dataset=%s format=%s", user["u"], name, format)
        if format == "json":
            return data_response(request, name, user)
        return export_response(request, name, format, user)

    @app.get("/api/v1/report", include_in_schema=False)
    def v1_report(request: Request):
        return report_response(request, api_user(request))

    @app.post("/api/etl/sync", include_in_schema=False)
    def etl_sync(request: Request):
        user = current_user(request)
        if user is None:
            raise HTTPException(401, "Sign-in required")
        check_csrf(request, request.headers.get("x-csrf-token"))
        st = state(request)
        if st.etl is None:
            raise HTTPException(409, "ETL is not enabled")
        audit.info("etl sync requested user=%s", user.get("u"))
        stats = st.etl.run_once()
        st.response_cache.clear()
        return stats

    return app


def app_factory() -> FastAPI:
    settings = get_config()
    logging.basicConfig(level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s %(message)s")
    return create_app(settings)
