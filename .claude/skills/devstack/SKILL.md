---
name: devstack
description: Start, seed, reset or troubleshoot the local n8n + PostgreSQL + LDAP dev stack for n8n Insights, and run the app against it. Use when the dev database, demo data or the local server is needed.
---

# Dev stack

A throwaway podman pod, `n8n-insights-dev`, inside WSL: PostgreSQL (55432), n8n (55678), GLAuth LDAP
(53893). The app runs on 8765. Touch only this pod and its containers; other containers on the machine
belong to the user.

| Goal | Command |
|---|---|
| Start the pod | `bash devstack/up.sh` |
| Run a few real workflows in n8n (real payloads) | `bash devstack/run_real_workflows.sh` |
| Seed demo data, check the dev LDAP | `bash devstack/prepare.sh` |
| Replace the demo data | `bash devstack/reseed.sh` |
| Run the app | `bash devstack/serve.sh` (background; no auto-reload) |
| Show the effective configuration | `. devstack/env.sh && python -m app.config` |

Configuration for the stack is `devstack/config.json` and `devstack/secrets.json`; test accounts are in the
first lines of `devstack/serve.sh`. These are local test values only.

## Rules

- `devstack/seed_demo.py` is the only code that writes to n8n tables, and only in this database. It keeps
  n8n's own rows.
- To restart the app, stop the running serve task and start it again. Do not `pkill uvicorn` in WSL.
- Recreating the n8n container changes seeded open executions to crashed; reseed afterwards.
- New demo data must be English and must not contain real personal data. If it plants a new secret-like
  value, add it to `FORBIDDEN` in `devstack/verify.py`.
