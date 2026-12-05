"""Jump-to search for the command palette: workflows, projects, users and execution ids."""
from __future__ import annotations

from sqlalchemy import select

from .base import Ctx

PER_KIND = 6


def search(ctx: Ctx, needle: str) -> list[dict]:
    """Up to PER_KIND hits per kind. Names are matched in the form this request may see them."""
    red, inv, people = ctx.state.redactor, ctx.inventory(), ctx.directory()
    out: list[dict] = []

    def take(kind: str, items) -> None:
        hits = [i for i in items if needle in i["label"].lower() or needle == i["id"].lower()]
        hits.sort(key=lambda i: (not i["label"].lower().startswith(needle), i["label"].lower()))
        out.extend({"kind": kind, "label": i["label"], "sub": i["sub"], "href": i["href"]} for i in hits[:PER_KIND])

    def wf_label(w: dict) -> str:
        return (red.wfname(w["name"])) or w["id"]

    take("Workflow", ({"id": w["id"], "label": wf_label(w), "sub": ctx.project_name(w), "href": f"/workflows/{w['id']}"}
                      for w in inv.values() if not w["archived"]))
    projects: dict[str, dict] = {}
    for w in inv.values():
        if w["project_id"] and not w["archived"]:
            p = projects.setdefault(w["project_id"], {"id": w["project_id"], "label": ctx.project_name(w), "n": 0})
            p["n"] += 1
    for pid, p in people["projects"].items():
        if p["type"] == "team":
            projects.setdefault(pid, {"id": pid, "label": p["name"] or pid, "n": 0})
    take("Project", ({"id": p["id"], "label": p["label"], "sub": f"{p['n']} workflows", "href": f"/projects/{p['id']}"}
                     for p in projects.values()))
    if people["available"]:
        take("User", ({"id": u["id"], "label": ctx.person(u["name"]) or u["id"][:8],
                       "sub": u["role"] + (" · disabled" if u["disabled"] else ""), "href": f"/users/{u['id']}"}
                      for u in people["users"].values()))
    if needle.isdigit() and len(needle) < 18:
        ex = ctx.S.ex
        row = ctx.conn.execute(select(ex.c.id, ex.c.workflowId, ex.c.status).where(ex.c.id == int(needle))).first()
        if row:
            w = inv.get(str(row.workflowId))
            out.append({"kind": "Execution", "label": f"#{row.id}", "href": f"/executions/{row.id}",
                        "sub": f"{row.status} · {wf_label(w) if w else 'deleted workflow'}"})
    return out
