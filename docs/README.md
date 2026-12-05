# n8n Insights documentation

Start with the page for what you are doing.

| I want to… | Read |
|---|---|
| use the dashboard: filters, search, drill-down, exports | [user-guide.md](user-guide.md) |
| install it: database login, container, reverse proxy, LDAP, ETL | [deployment.md](deployment.md) |
| look up a setting, the config and secrets files, or precedence | [configuration.md](configuration.md) |
| run it: logs, audit trail, backups, rotating secrets, load on n8n | [operations.md](operations.md) |
| fix a problem, or find a quick answer | [troubleshooting.md](troubleshooting.md) |
| review the read-only guarantee, sign-in, access, redaction | [security.md](security.md) |
| know what a page shows and how a number is calculated | [analytics.md](analytics.md) |
| produce the combined report, or read the data from a script | [api.md](api.md) |
| see every dataset and its columns | [datasets.md](datasets.md) |
| understand how a request becomes a chart, and where code lives | [architecture.md](architecture.md) |
| run the dev stack, test, and add a dataset, page or setting | [development.md](development.md) |

## By role

- **Dashboard user**: [user-guide.md](user-guide.md), then [analytics.md](analytics.md) for the numbers.
- **Operator**: [deployment.md](deployment.md) → [configuration.md](configuration.md) →
  [operations.md](operations.md); keep [troubleshooting.md](troubleshooting.md) at hand.
- **Security reviewer**: [security.md](security.md), `app/db.py`, and the audit lines in
  [operations.md](operations.md#logs).
- **Integrator** (alerts, scheduled mails): [api.md](api.md) and [datasets.md](datasets.md).
- **Developer**: [architecture.md](architecture.md), [development.md](development.md), and `CLAUDE.md` in
  the project root (the working guide for Claude Code).

## The product in five sentences

n8n Insights is a read-only analytics dashboard for a self-hosted n8n. It queries the n8n database directly
— nothing is installed in n8n and no workflow needs a special node. People sign in with LDAP; an allowed-users
list decides who gets in, and everyone who is in sees the same data. Sensitive values are masked on the
server before they reach a screen, an export or the API. An ETL replica and a token-protected data API are
optional extras.

## Conventions in these pages

- Settings are written as their JSON key (`ldap_allowed_users`); the environment variable is `NI_` plus the
  upper-cased name (`NI_LDAP_ALLOWED_USERS`).
- "Direct mode" reads the n8n database; "replica mode" reads the ETL copy.
- [datasets.md](datasets.md) is generated from the code (`bash devstack/docs.sh`); do not edit it by hand.
- The top-level [README](../README.md) is the short overview.
