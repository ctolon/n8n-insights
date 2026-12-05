# .claude

Project setup for Claude Code. `CLAUDE.md` in the project root is the entry point; this folder adds the rest.

| Path | What it is |
|---|---|
| `settings.json` | Shared permissions (lint/test commands allowed; real secrets files denied) and the hooks below |
| `rules/` | Standing rules. `read-only-and-privacy.md` always applies; the others load for the paths in their front matter |
| `skills/` | Step-by-step procedures: `verify`, `devstack`, `add-dataset`, `add-page`, `add-setting` |
| `agents/` | Reviewers to delegate to: `security-reviewer`, `analytics-reviewer` (both read-only), `docs-keeper` |
| `hooks/protect_secrets.py` | Before a tool call: blocks reading or changing `config/secrets.json` and `.env` |
| `hooks/check_conventions.py` | After an edit: flags writes to the database, `begin_nested()`, forbidden columns, logged secrets, inline script/style |
| `output-styles/n8n-insights.md` | Optional output style: reply in the user's language, keep the project English, report what was verified |

The hooks are Python scripts and need `python` on the PATH. Personal overrides go in
`settings.local.json`, which is not committed.
