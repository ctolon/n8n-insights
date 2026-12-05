---
name: add-dataset
description: Add a new analysis (dataset) to n8n Insights - the function, redaction, widget, verification and docs. Use when asked for a new metric, breakdown, table or chart.
---

# Add a dataset

Read `docs/architecture.md` (the dataset contract) and one existing dataset close to what is wanted before
writing anything.

1. **Decide where the number comes from.** Which n8n tables and columns? Is it exact, sampled or a lower
   bound? If n8n does not store it (for example who started an execution), say so instead of approximating
   silently.
2. **Write the function** in the fitting `app/analytics/<topic>.py`:
   - `@dataset("snake_name", "Title")`.
   - Filter with `ctx.conds()`; reuse `_per_workflow`, `error_records`, `node_samples`, `ctx.inventory()`,
     `ctx.directory()` where they fit.
   - SQLAlchemy Core + `ctx.dia`; raise `Unavailable` when `ctx.S.has(...)` says the table or column is missing.
   - Return `Result(columns, rows, meta)`. Set each `Col`'s `type`, and `sens` on anything that can hold
     free text, a person, a workflow name or JSON.
   - Put "sampled / estimated / lower bound" in `meta["note"]`.
3. **New module?** Import it in `app/analytics/__init__.py`.
4. **Show it**: add a widget to the page template with the macros in `app/templates/_w.html`
   (see the `add-page` skill for widget options).
5. **Verify it**: add a named check to `devstack/verify.py` that asserts something true about the seeded
   data, not just "returns rows". Extend
   `devstack/seed_demo.py` if the demo data cannot show the feature.
6. **Document it**: a row in `docs/analytics.md` saying what it is and how it is calculated.
7. Run the `verify` skill.

For a non-trivial metric, ask the `analytics-reviewer` agent to check the calculation; for anything touching
people, credentials or payloads, the `security-reviewer` agent.
