"""Database engines. The n8n source engine is read-only whatever the database login is allowed to do — the
application enforces it on the connection itself, by three independent guards:

1. the session itself (``default_transaction_read_only`` / ``mode=ro`` + ``query_only``),
2. psycopg's ``read_only`` connection flag (every transaction is ``BEGIN READ ONLY``),
3. a statement guard that refuses anything that is not a read.

No special database role is needed: n8n's own login works, and so does a restricted one.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, Integer, cast, create_engine, event, func, literal_column
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

READ_VERBS = {"SELECT", "WITH", "SHOW", "SET", "PRAGMA", "EXPLAIN", "VALUES"}


class ReadOnlyViolation(RuntimeError):
    pass


class _Percentile:
    """percentile_cont for SQLite: ni_percentile(value, fraction)."""

    def __init__(self) -> None:
        self.values: list[float] = []
        self.p = 0.5

    def step(self, value, p) -> None:
        if value is not None:
            self.values.append(float(value))
            self.p = float(p)

    def finalize(self):
        if not self.values:
            return None
        v = sorted(self.values)
        k = (len(v) - 1) * self.p
        lo = int(k)
        hi = min(lo + 1, len(v) - 1)
        return v[lo] + (v[hi] - v[lo]) * (k - lo)


def _sqlite_setup(dbapi_conn, read_only: bool) -> None:
    dbapi_conn.create_aggregate("ni_percentile", 2, _Percentile)
    cur = dbapi_conn.cursor()
    if read_only:
        cur.execute("PRAGMA query_only = ON")
    else:
        cur.execute("PRAGMA journal_mode = WAL")
        cur.execute("PRAGMA synchronous = NORMAL")
    cur.execute("PRAGMA busy_timeout = 15000")
    cur.close()


# ----------------------------------------------------------------------------- SQL capture (show_sql)
_capture: ContextVar[list | None] = ContextVar("ni_sql_capture", default=None)
SQL_MAX_STATEMENTS, SQL_MAX_CHARS = 25, 20_000


@contextmanager
def capture_sql():
    """Collect the statements this thread runs inside the block, with the values written in, so each can be
    copied and run as it is. Identical statements are listed once."""
    seen: list[str] = []
    token = _capture.set(seen)
    try:
        yield seen
    finally:
        _capture.reset(token)


@contextmanager
def sql_capture_paused():
    """Statements run inside the block are not collected: shared, cached lookups are not part of one card's query."""
    token = _capture.set(None)
    try:
        yield
    finally:
        _capture.reset(token)


def pretty_sql(sql: str) -> str:
    """Break a compiled statement into readable lines: one selected column per line, one condition per line.
    Only the top level is touched (not sub-queries, function arguments or text inside quotes)."""
    out, depth, quote, i = [], 0, "", 0
    breaks = ((" AND ", "\n  AND "), (" GROUP BY ", "\nGROUP BY "), (" ORDER BY ", "\nORDER BY "), (" LIMIT ", "\nLIMIT "),
              (" HAVING ", "\nHAVING "), (", ", ",\n       "))
    while i < len(sql):
        ch = sql[i]
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0:
            hit = next(((old, new) for old, new in breaks if sql.startswith(old, i)), None)
            if hit:
                out.append(hit[1])
                i += len(hit[0])
                continue
        out.append(ch)
        i += 1
    return "".join(out).replace(" \n", "\n")


def _trace(engine: Engine) -> None:
    @event.listens_for(engine, "before_execute")
    def _collect(conn, clause, multiparams, params, execution_options):
        seen = _capture.get()
        if seen is None or len(seen) >= SQL_MAX_STATEMENTS:
            return
        try:
            sql = str(clause.compile(dialect=conn.dialect, compile_kwargs={"literal_binds": True}))
        except Exception:  # noqa: BLE001 — a value with no literal form: show the statement and its parameters apart
            try:
                compiled = clause.compile(dialect=conn.dialect)
                given = params or (multiparams[0] if multiparams else None) or compiled.params
                sql = f"{compiled}\n-- parameters: {given!r}"
            except Exception:  # noqa: BLE001 — showing SQL must never break the query itself
                return
        sql = pretty_sql(sql.strip())[:SQL_MAX_CHARS]
        if sql not in seen:
            seen.append(sql)


def _guard(engine: Engine) -> None:
    @event.listens_for(engine, "before_cursor_execute")
    def _only_reads(conn, cursor, statement, parameters, context, executemany):
        head = statement.lstrip("( \r\n\t").split(None, 1)
        verb = head[0].upper() if head else ""
        if verb not in READ_VERBS:
            raise ReadOnlyViolation(f"refused non-read statement on a read-only engine: {verb or '<empty>'}")


def make_engine(url: str, *, read_only: bool, timezone_name: str = "UTC",
                statement_timeout_ms: int = 30_000, pool_size: int = 5) -> Engine:
    u = make_url(url)
    backend = u.get_backend_name()
    if backend == "postgresql":
        if u.drivername == "postgresql":
            u = u.set(drivername="postgresql+psycopg")
        opts = [f"-c timezone={timezone_name}", "-c application_name=n8n-insights"]
        if read_only:
            opts += ["-c default_transaction_read_only=on", f"-c statement_timeout={int(statement_timeout_ms)}"]
        engine = create_engine(u, connect_args={"options": " ".join(opts)}, pool_size=pool_size,
                               max_overflow=pool_size, pool_pre_ping=True, pool_recycle=1800)
        if read_only:
            @event.listens_for(engine, "connect")
            def _ro(dbapi_conn, record):
                dbapi_conn.read_only = True
    elif backend == "sqlite":
        path = u.database or ""
        if read_only:
            def _creator():
                return sqlite3.connect(f"file:{quote(path)}?mode=ro", uri=True, check_same_thread=False, timeout=15)
            engine = create_engine("sqlite://", creator=_creator, poolclass=NullPool)
        else:
            engine = create_engine(u, poolclass=NullPool, connect_args={"timeout": 15})

        @event.listens_for(engine, "connect")
        def _setup(dbapi_conn, record):
            _sqlite_setup(dbapi_conn, read_only)
    else:
        raise ValueError(f"unsupported database backend: {backend} (use PostgreSQL or SQLite)")
    if read_only:
        _guard(engine)
    _trace(engine)
    return engine


class Dia:
    """The handful of SQL expressions that differ between PostgreSQL and SQLite."""

    def __init__(self, engine: Engine, tz_name: str):
        self.pg = engine.dialect.name == "postgresql"
        self.tz = ZoneInfo(tz_name)

    def _mod(self) -> str:
        # SQLite has no time zones; shift by the zone's current UTC offset.
        off = datetime.now(self.tz).utcoffset()
        return f"{int(off.total_seconds() // 60):+d} minutes"

    def dt(self, value: datetime):
        """Bind value for a timestamp comparison."""
        if self.pg:
            return value
        return value.astimezone(UTC).replace(tzinfo=None)

    def bucket(self, col, grain: str):
        if self.pg:
            return func.date_trunc(literal_column(f"'{grain}'"), col)  # literal: must match in GROUP BY
        mod = self._mod()
        if grain == "hour":
            return func.strftime("%Y-%m-%d %H:00:00", col, mod)
        if grain == "day":
            return func.strftime("%Y-%m-%d 00:00:00", col, mod)
        if grain == "week":  # ISO week, Monday start — same as date_trunc('week')
            return func.strftime("%Y-%m-%d 00:00:00", col, mod, "weekday 0", "-6 days")
        return func.strftime("%Y-%m-01 00:00:00", col, mod)

    def ms(self, start, stop):
        if self.pg:
            return func.extract("epoch", stop - start) * 1000.0
        return (func.julianday(stop) - func.julianday(start)) * 86_400_000.0

    def pct(self, expr, p: float):
        if self.pg:
            return func.percentile_cont(p).within_group(expr)
        return func.ni_percentile(expr, p)

    def hour(self, col):
        if self.pg:
            return cast(func.extract("hour", col), Integer)
        return cast(func.strftime("%H", col, self._mod()), Integer)

    def dow(self, col):
        """ISO day of week, 1 = Monday."""
        if self.pg:
            return cast(func.extract("isodow", col), Integer)
        return (cast(func.strftime("%w", col, self._mod()), Integer) + 6) % 7 + 1

    def bucket_key(self, value, grain: str) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        elif value.tzinfo is not None:
            value = value.astimezone(self.tz)
        return value.strftime("%Y-%m-%d %H:%M" if grain == "hour" else "%Y-%m-%d")

    def local(self, value):
        """DB timestamp -> 'YYYY-MM-DD HH:MM:SS' in the configured zone."""
        if value is None:
            return None
        if isinstance(value, str):
            try:
                value = datetime.fromisoformat(value)
            except ValueError:
                return value
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(self.tz).strftime("%Y-%m-%d %H:%M:%S")

    def aware(self, value):
        if value is None:
            return None
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value
