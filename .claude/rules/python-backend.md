---
paths:
  - "app/**/*.py"
  - "tests/**/*.py"
  - "devstack/**/*.py"
---

# Python backend

- SQLAlchemy 2 Core, not the ORM. Tables come from the reflected schema by role (`ctx.S.ex`, `ctx.S.wf`);
  check optional ones with `ctx.S.has("role")` or `ctx.S.has("role.column")`.
- Portable SQL only: use `Dia` (`ctx.dia`) for time buckets, durations, percentiles and time zones. The same
  statement must run on PostgreSQL and SQLite.
- Endpoints are synchronous functions; FastAPI runs them in its thread pool. Do not add `async def` routes
  that call the database.
- Bound every read: honour `ctx.conds()`, limit payload reads, and say so in `meta.note` when sampling.
- Catch specific exceptions. A bare `except Exception` needs a reason next to it.
- Settings: `ctx.settings.<name>` / `settings.<name>`; secrets: `settings.secrets.<name>.get_secret_value()`
  at the point of use only.
- Line length 130, ruff rules from `pyproject.toml`. Comments explain why.
- No new runtime dependency without asking.
- Tests: unit tests in `tests/` need no services. Anything that needs the database goes in
  `devstack/verify.py` as a named check.
