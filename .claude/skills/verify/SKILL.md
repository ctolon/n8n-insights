---
name: verify
description: Run the full check suite for n8n Insights (lint, unit tests, end-to-end against the dev stack) and report the real results. Use before calling any change done, or when asked whether things still work.
---

# Verify a change

Run all three, in this order, from the project root. The Python environment and podman live in WSL; from
Windows wrap each command as `wsl -- bash -lc "cd '<project path under /mnt/c>' && <command>"`.

1. `ruff check app tests devstack` — must print "All checks passed!".
2. `bash devstack/t.sh` — unit tests, no services needed.
3. `bash devstack/v.sh` — end to end; needs the dev stack (see the `devstack` skill). Runs every dataset and
   page in direct mode, then again on a fresh SQLite replica. The last line is `N/N checks passed`.

If the change touched templates, CSS or JavaScript, also open the affected pages
(`bash devstack/serve.sh`, http://localhost:8765) at desktop width and at 375 px, and read the browser
console for errors. The server does not reload: restart it first.

## Reading failures

- `connection refused` on 55432 / 53893: the dev stack is not running.
- "open executions listed" fails after the n8n container restarted: n8n marked the seeded open executions
  as crashed. Run `bash devstack/reseed.sh`.
- A leak check fails: a planted secret from `FORBIDDEN` in `devstack/verify.py` reached a response. That is
  a real bug in redaction or in a new column's `sens`; do not weaken the check.
- `test_every_setting_is_in_the_configuration_reference` fails: a setting was added or removed without
  updating `docs/configuration.md`.

## Report

State the three results with their numbers. If a step could not run, say which and why — never report a
check as passed that did not run.
