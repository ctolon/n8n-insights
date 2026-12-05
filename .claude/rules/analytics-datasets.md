---
paths:
  - "app/analytics/**/*.py"
---

# Datasets

- One function per dataset: `@dataset("name", "Title")` taking `ctx: Ctx`, returning `Result`.
- Every column that can hold free text, a person, a workflow name or JSON declares `sens`
  (`text` | `json` | `person` | `wfname`). `Result.meta` is not redacted: redact by hand what goes there
  (`ctx.state.redactor`).
- Give columns the right `type` (`int`, `num`, `ms`, `pct`, `datetime`, `bytes`) — formatting and exports
  depend on it. Link to detail pages with `link="/workflows/{workflow_id}"`.
- Use `ctx.conds()` for the filter; pass `start=`/`end=` for another window and `status=False` to ignore the
  status filter. Use `rate()` for ratios (it handles zero).
- Reuse the shared readers before writing a new query: `_per_workflow` (workflows), `error_records`
  (errors), `node_samples` (nodes), `ctx.inventory()`, `ctx.directory()`.
- Memoise a read shared by several datasets on the ctx (see `node_samples`), not in a module global.
- Raise `Unavailable("why")` when the connected n8n lacks what the analysis needs.
- A number that is sampled, estimated or a lower bound says so in `meta.note`.
- Payload reads go through `ctx.src` / `ctx.SS` (always the n8n database), everything else through
  `ctx.conn` / `ctx.S` (may be the replica).
- New dataset: add a check to `devstack/verify.py` and a line to `docs/analytics.md`.
