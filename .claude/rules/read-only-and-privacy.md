# Read-only and privacy

These apply to every file in the project.

- The app never writes to the n8n database. No INSERT/UPDATE/DELETE/DDL against the source engine, no
  "small fix-up" statements, no temp tables. The only writer is `app/etl.py`, to its own replica.
- The read-only guard refuses everything except SELECT/WITH/SHOW, including SAVEPOINT. Never call
  `begin_nested()`. An optional read that may fail gets its own connection.
- Never read `credentials_entity.data`, the user's password, MFA secret, recovery codes or personal
  settings, or node parameter values. The same goes for variable values, API keys, data table
  rows, agent definitions and messages. No database role enforces this — the app must work with n8n's own login —
  so select named columns only and keep `NEVER_SELECTED` in `devstack/verify.py` complete.
- Sensitive text is redacted on the server, before the response is built. Never rely on the browser to hide it.
- Secrets come from `Config.secrets` (`SecretStr`). Do not log, print, return or render them. Do not open
  `config/secrets.json` or `.env`; use `config/secrets.example.json` for the shape and
  `python -m app.config` to see what is set.
- There are no roles in the dashboard: whoever may sign in (`ldap_allowed_users`) sees everything, masked by the
  redaction settings. Never add a per-user or per-request way around redaction.
- Dev credentials in `devstack/` are throwaway values for the local stack. Never suggest them for real use.
