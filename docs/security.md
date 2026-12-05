# Security

## Summary for a reviewer

| Question | Answer |
|---|---|
| Can it change n8n? | No — whatever the database login is allowed to do. Three independent layers on the connection; see below. |
| What does it connect to? | The n8n database (read-only), the LDAP directory (sign-in), optionally its own replica. It makes no other outbound connection — no telemetry, no CDN, no update check. |
| What can a signed-in person see? | Everything the dashboard shows, masked by the redaction settings. There are no roles. |
| Who can sign in? | Directory users on `ldap_allowed_users` (and in `ldap_required_group`, if set). |
| Where are credentials kept? | In the secrets file or the environment, as `SecretStr`; never in logs, pages or exports. |
| What is stored about users of the dashboard? | Nothing server-side. The session is a signed cookie; actions are written to the audit log. |
| What leaves the server? | Pages, exports, reports and — if switched on — API responses. All pass the same redaction. |

## Read-only guarantee

No code path writes to the n8n database. The application enforces this on its own connection; it does not
depend on a database role, and nothing has to be set up in the database:

1. **Driver** — the connection is flagged read-only (psycopg `read_only`): every transaction starts as
   `BEGIN READ ONLY`. On SQLite the file is opened with `mode=ro` and `query_only`.
2. **Session** — connections open with `default_transaction_read_only=on`.
3. **Statement guard** — `app/db.py` refuses any statement that is not `SELECT`, `WITH` or `SHOW` before it
   reaches the driver. This includes `SAVEPOINT`, so code must not use nested transactions on these engines.

`db_statement_timeout_ms` (30 s) cancels long queries. The end-to-end check connects with n8n's own login —
which could write — and confirms that `DELETE`, `UPDATE`, `INSERT`, `TRUNCATE` and DDL are refused by the
database session even when sent past the guard.

**What this means for secrets.** Without a restricting role, the database would let the login read every
column. That the dashboard does not read credentials, passwords, API keys or variable values is a property
of the application: every statement names its columns and those columns are never among them. The end-to-end
check records every statement sent to n8n and fails if one mentions such a column. A DBA who wants the
database to enforce it as well can give the dashboard a login restricted with their own grants; the
dashboard copes with whatever it may not read.

The only engine that can write is the ETL's connection to its own replica.

## What is read, and what never is

| Data | Handling |
|---|---|
| `credentials_entity.data` (encrypted credentials) | Never read: the column is never selected. |
| User password hash, MFA secret, recovery codes, personal settings | Never read: the columns are never selected. |
| User id, e-mail, name, role, disabled, MFA on/off, last activity | Read for the Projects and Users pages. Shown as stored by default; names become initials and e-mails are masked when `redact_persons` is on. |
| Credential name, type, dates, global/managed flag, and which project owns or shares it | Read for the Resources and Dependencies pages. Names are masked like other free text. |
| Variables (`variables.value`) | The value is never read; the column is never selected. Key, type and project are. |
| Data tables | The definition (name, project, column names and types) is read. The rows are stored in other tables, which are never read. |
| API keys (`user_api_keys.apiKey`) | The key is never read; the column is never selected. Label, scopes, owner and dates are. |
| Sign-in identities (`auth_identity.providerId`) | Only which provider type an account uses. The identifier the provider knows the person by is never selected. |
| Roles and scopes (`role`, `role_scope`) | Read: they describe permissions and hold no personal data. |
| Agents | Name, project, state and dependencies are read; the definition (`schema`, `tools`, `skills`, `integrations`) is never selected. |
| Agent runs | Status, times, model, token counters and cost. The message, timeline, error text and thread title are never selected. |
| Community packages | Name and version; the author's name and e-mail are never selected. |
| n8n `settings` table (licence certificate, SSO/LDAP settings, …) | Only the single row with the execution limits is selected, by its key. The licence certificate is never read. |
| Execution limit audit trail | Read without the login name; the person who changed a limit is masked like every other name. |
| Workflow node parameters | Never shown. Node names and types are. |
| Workflow settings (`workflow_entity.settings`) | Only the two time-saved keys (`timeSavedPerExecution`, `timeSavedMode`) are used; the replica stores nothing else of it. |
| n8n insights totals (`insights_*`) | Counts, durations and minutes saved per workflow id. The workflow and project names stored there are never selected. |
| Execution payloads (`execution_data.data`) | Read for error messages, node timings and token counters only. Item contents are shown only with `show_payload_preview`, and then redacted. |
| AI prompts and completions | Never read; only the token counters. |

## Redaction

Applied on the server before data leaves it — to the screen and to every export alike.

- **By value:** e-mail addresses, phone numbers, Turkish national ids (checksum-verified), IBANs, card
  numbers (Luhn), JWTs, Bearer/Basic tokens, passwords in URLs, `?token=` / `password=` pairs, known API-key
  formats, long hex strings.
- **By key:** JSON fields whose name looks sensitive (`password`, `token`, `authorization`, …).
- **By column kind:** each dataset column declares `sens`: `text`, `json`, `person` (initials when `redact_persons` is on) or `wfname`
  (pseudonym when `redact_workflow_names` is on).

Extend it with `redact_extra_keys` and `redact_extra_patterns`.

Redaction is pattern based. It catches known formats, not every piece of personal data in free text — a
plainly written full name inside an error message is not recognised.

**On or off, in the configuration only.** `redaction_enabled` is the single switch and it applies to everyone;
nothing in the interface or the URL changes it. With `redaction_enabled: false` every value is shown and
exported as stored, the top bar says "Not redacted" and exports state "NOT REDACTED" in their header.

**Exports.** CSV and Excel cells that start with `=`, `+`, `-` or `@` are neutralised against formula injection.

**Replica.** The ETL stores error summaries, user e-mails and personal project names already masked.

## Sign-in and sessions

- LDAP passwords are verified by binding as the user; they are never stored or logged. With a bind user
  (`ldap_bind_dn`) the service account only searches for the entry.
- `ldap_allowed_users` limits sign-in to the listed login names. The list is compared with the directory's
  login attribute (`ldap_attr_username`), after the password was proven: a wrong password gets the same
  answer whether or not the name is listed.
- Local passwords are stored as salted scrypt hashes; verification takes the same time whether or not the
  user exists.
- Failed sign-ins are throttled by user name and by client address (`login_max_attempts` per
  `login_window_minutes`), per process.
- The session is a signed cookie (`HttpOnly`, `SameSite=Lax`, `Secure` when `cookie_secure` is on) that
  expires after `session_hours`. State-changing requests carry a CSRF token.
- Responses carry a strict Content-Security-Policy (no inline scripts or styles, no third-party origins),
  `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff` and `Referrer-Policy: same-origin`.

## Access

There are no roles. Everyone who can sign in sees every page, dataset and export, including the Users page,
and can start an ETL pass. Access is decided at sign-in: restrict it with `ldap_allowed_users` (and, if you
want, `ldap_required_group`).

There is no scoping by n8n project membership: everyone who can sign in sees statistics for all workflows.

Search matches names as they are displayed: while redaction is on, a masked workflow or person name cannot
be found by typing its real value.

## Secrets

Secrets live in their own class and file ([configuration.md](configuration.md)). They are `SecretStr` values:
masked in logs, `repr` and dumps, and unwrapped only where used. Keep `config/secrets.json` at mode `600`
and out of version control (`.gitignore` covers it).

## SQL viewer

Off unless `show_sql` is set. It shows every signed-in user the statements behind each card. That reveals the
n8n table and column names and the filter values in use — no data beyond what the card already shows, and no
credentials: the statement text holds no connection details. It does not give anyone a way to run SQL through
the dashboard; a copied statement runs only with the reader's own database access, where it returns unmasked
values. Leave it off where the schema should not be shown to dashboard users.

## Data API

Off unless `api_enabled` is set. A caller presents a bearer token from `api_tokens`; tokens are compared in
constant time, live only in the secrets file, and are never logged. A token reads what a signed-in user sees,
with the same redaction — it does not open the pages and cannot start an ETL pass. Failed attempts are
throttled per client address and written to the audit log, as is every API read (`api:<token name>`).
Serve it over HTTPS only. Details: [api.md](api.md).

## Audit log

The `ni.audit` logger records, with the user name: sign-in success, failure and denial (with the client
address and the reason), sign-out, every export and every combined report (what, which format, how many rows,
whether redacted), every API read and refused API call, and ETL passes started by hand. Passwords and tokens
never appear. The exact lines are listed in [operations.md](operations.md#logs); route the logger to your
log pipeline like any other Python logger.

## Threats and what answers them

| Threat | Mitigation |
|---|---|
| The dashboard is used to modify or delete n8n data | `SELECT`-only role, read-only sessions, statement guard. A bug in one layer is caught by the next. |
| A viewer reads credentials or secrets through the dashboard | The application never selects `credentials_entity.data`, variable values, API keys, password or MFA columns, agent definitions and messages, or any `settings` row but the execution limits; node parameters are never selected. Checked on every statement by the end-to-end run. |
| Personal data in error messages reaches a screen or a file | Server-side redaction by value pattern, by key name and by column kind, applied identically to pages, exports, reports and the API. |
| Someone outside the team signs in with a valid directory account | `ldap_allowed_users`, checked against the directory's login attribute. |
| Password guessing | Throttle per user name and per client address; identical answers for unknown users and wrong passwords; rate-limit at the proxy as well. |
| LDAP injection through the user name | The name is escaped for filters and for DNs; a filter that matches more than one entry is refused. |
| Anonymous bind mistaken for a sign-in | An empty password is rejected before the directory is contacted. |
| Session theft or forgery | Signed cookie, `HttpOnly`, `SameSite=Lax`, `Secure` behind HTTPS, fixed lifetime, a new session at sign-in. |
| Cross-site request forgery | A CSRF token on every state-changing request (sign-in, sign-out, ETL sync). |
| Cross-site scripting through workflow names or error text | Templates escape by default; the Content-Security-Policy allows no inline script and no third-party origin; the HTML report escapes every value and contains no script. |
| A malicious value runs as a formula in a spreadsheet | Cells starting with `=`, `+`, `-`, `@` are neutralised in CSV and Excel. |
| An expensive query hurts n8n | Statement timeout, bounded samples, a maximum range, response caching; optionally the replica. |
| A leaked API token | Tokens are per caller, read-only, long random values, revoked by removing them; every use is in the audit log. |

## What it does not do

Stated plainly, so nobody assumes otherwise:

- No per-project or per-user scoping: access is all or nothing.
- Redaction is pattern based. A full name written in plain words inside an error message is not recognised;
  describe organisation-specific formats with `redact_extra_patterns`.
- With `redaction_enabled: false`, or with `show_payload_preview: true`, more data is exposed to everyone
  who signs in. Both are deliberate choices in the configuration.
- The sign-in throttle lives in the process: it is reset by a restart and is per worker.
- There is no second factor in the dashboard itself; it relies on the directory's password policy.

## Hardening checklist

The list in [deployment.md](deployment.md#production-checklist) covers the security-relevant settings. In
addition: keep the application on an internal network or behind your SSO-aware proxy, give the LDAP service
account no rights beyond searching the user base, and review `ldap_allowed_users` and `api_tokens` when
people or integrations change.
