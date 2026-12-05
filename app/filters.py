"""The global filter set. Parsed once from the query string, applied to every analysis."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

PRESETS = {"1h": 1 / 24, "6h": 0.25, "24h": 1, "3d": 3, "7d": 7, "14d": 14, "30d": 30, "90d": 90, "180d": 180, "365d": 365}
STATUSES = ("success", "error", "crashed", "canceled", "running", "waiting", "new", "unknown")
FAILED = ("error", "crashed")
GRAINS = ("hour", "day", "week", "month")


def _parse_local(value: str, tz: ZoneInfo, end_of_day: bool = False) -> datetime | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if len(value) <= 10 and end_of_day:
        dt += timedelta(days=1)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(UTC)


@dataclass
class Filters:
    start: datetime
    end: datetime
    preset: str = "7d"
    workflow_ids: list[str] = field(default_factory=list)
    statuses: list[str] = field(default_factory=list)
    modes: list[str] = field(default_factory=list)
    tag_ids: list[str] = field(default_factory=list)
    project_id: str = ""
    folder_id: str = ""
    owner_id: str = ""  # n8n user id: workflows in that user's personal project
    active: str = ""  # "", "1", "0"
    archived: str = ""  # "", "1" include, default exclude nothing
    q: str = ""
    min_ms: float | None = None
    max_ms: float | None = None
    grain: str = "auto"
    retry: str = ""  # "", "only" (retry attempts), "none" (first attempts)

    @classmethod
    def from_query(cls, qp, tz_name: str, max_days: int = 400, now: datetime | None = None) -> Filters:
        tz = ZoneInfo(tz_name)
        now = now or datetime.now(UTC)
        preset = qp.get("range", "7d")
        start = end = None
        if preset == "custom":
            start = _parse_local(qp.get("from", ""), tz)
            end = _parse_local(qp.get("to", ""), tz, end_of_day=True)
        if start is None or end is None or end <= start:
            if preset not in PRESETS:
                preset = "7d"
            end = now
            start = now - timedelta(days=PRESETS[preset])
        if end - start > timedelta(days=max_days):
            start = end - timedelta(days=max_days)

        def multi(name: str) -> list[str]:
            out: list[str] = []
            for v in qp.getlist(name):
                out += [p.strip() for p in v.split(",") if p.strip()]
            return out[:200]

        def num(name: str) -> float | None:
            try:
                v = float(qp.get(name, ""))
                return v if v >= 0 else None
            except ValueError:
                return None

        grain = qp.get("grain", "auto")
        return cls(
            start=start, end=end, preset=preset,
            workflow_ids=multi("workflow"),
            statuses=[s for s in multi("status") if s in STATUSES or s == "failed"],
            modes=multi("mode"), tag_ids=multi("tag"),
            project_id=qp.get("project", "").strip(), folder_id=qp.get("folder", "").strip(),
            owner_id=qp.get("owner", "").strip()[:64],
            active=qp.get("active", "") if qp.get("active", "") in ("0", "1") else "",
            q=qp.get("q", "").strip()[:200],
            min_ms=num("min_ms"), max_ms=num("max_ms"),
            grain=grain if grain in GRAINS else "auto",
            retry=qp.get("retry", "") if qp.get("retry", "") in ("only", "none") else "",
        )

    # ------------------------------------------------------------------
    @property
    def span(self) -> timedelta:
        return self.end - self.start

    def resolved_grain(self) -> str:
        if self.grain != "auto":
            # refuse grains that would produce an absurd number of buckets
            if self.grain == "hour" and self.span > timedelta(days=31):
                return "day"
            return self.grain
        days = self.span.total_seconds() / 86400
        if days <= 3:
            return "hour"
        if days <= 120:
            return "day"
        if days <= 730:
            return "week"
        return "month"

    def workflow_subquery(self, S):
        """SELECT id FROM workflow_entity WHERE <workflow-level filters>, or None."""
        wf = S.wf
        conds = []
        if self.q:
            needle = self.q.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")  # LIKE wildcards are literals here
            conds.append(wf.c.name.ilike(f"%{needle}%", escape="\\"))
        if self.active:
            conds.append(wf.c.active.is_(self.active == "1"))
        if self.tag_ids and S.has("wft"):
            conds.append(wf.c.id.in_(select(S.wft.c.workflowId).where(S.wft.c.tagId.in_(self.tag_ids))))
        if self.project_id and S.has("swf.projectId"):
            conds.append(wf.c.id.in_(select(S.swf.c.workflowId).where(S.swf.c.projectId == self.project_id)))
        if self.folder_id and S.has("wf.parentFolderId"):
            conds.append(wf.c.parentFolderId.in_(self.folder_ids or [self.folder_id]))
        if self.owner_id and S.has("prel") and S.has("swf.projectId"):
            own = select(S.swf.c.workflowId).join(S.prel, S.prel.c.projectId == S.swf.c.projectId) \
                .where(S.prel.c.userId == self.owner_id, S.prel.c.role == "project:personalOwner")
            conds.append(wf.c.id.in_(own))
        if not conds:
            return None
        return select(wf.c.id).where(*conds)

    folder_ids: list[str] = field(default_factory=list)  # folder + descendants, resolved by the app

    def conds(self, S, dia, start: datetime | None = None, end: datetime | None = None,
              time: bool = True, status: bool = True) -> list:
        ex = S.ex
        c = []
        if time:
            c.append(ex.c.startedAt >= dia.dt(start or self.start))
            c.append(ex.c.startedAt < dia.dt(end or self.end))
        if self.workflow_ids:
            c.append(ex.c.workflowId.in_(self.workflow_ids))
        if status and self.statuses:
            wanted = set(self.statuses)
            if "failed" in wanted:
                wanted.discard("failed")
                wanted.update(FAILED)
            c.append(ex.c.status.in_(sorted(wanted)))
        if self.modes:
            c.append(ex.c.mode.in_(self.modes))
        sub = self.workflow_subquery(S)
        if sub is not None:
            c.append(ex.c.workflowId.in_(sub))
        if self.min_ms is not None:
            c.append(dia.ms(ex.c.startedAt, ex.c.stoppedAt) >= self.min_ms)
        if self.max_ms is not None:
            c.append(dia.ms(ex.c.startedAt, ex.c.stoppedAt) <= self.max_ms)
        if self.retry and S.has("ex.retryOf"):
            c.append(ex.c.retryOf.isnot(None) if self.retry == "only" else ex.c.retryOf.is_(None))
        return c

    def describe(self, tz_name: str) -> list[tuple[str, str]]:
        """Human-readable summary, used in export headers."""
        tz = ZoneInfo(tz_name)
        fmt = "%Y-%m-%d %H:%M"
        out = [("Time range", f"{self.start.astimezone(tz).strftime(fmt)} → {self.end.astimezone(tz).strftime(fmt)} ({tz_name})")]
        for label, val in (("Workflow", self.workflow_ids), ("Status", self.statuses), ("Trigger", self.modes),
                           ("Tag", self.tag_ids)):
            if val:
                out.append((label, ", ".join(val)))
        for label, val in (("Project", self.project_id), ("Folder", self.folder_id), ("Owner", self.owner_id), ("Search", self.q),
                           ("Active", {"1": "yes", "0": "no"}.get(self.active, "")),
                           ("Retry", {"only": "retries only", "none": "first attempts only"}.get(self.retry, ""))):
            if val:
                out.append((label, val))
        if self.min_ms is not None:
            out.append(("Min duration (ms)", f"{self.min_ms:g}"))
        if self.max_ms is not None:
            out.append(("Max duration (ms)", f"{self.max_ms:g}"))
        return out
