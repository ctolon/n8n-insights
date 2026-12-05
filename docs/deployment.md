# Deployment

## Before you start

| You need | Notes |
|---|---|
| The n8n database | PostgreSQL (verified with 16). SQLite as the n8n database is experimental. |
| A login for the n8n database | n8n's own login works. No special role has to be created: the application opens every connection read-only. |
| Python 3.11 or newer, or a container runtime | The container image is the simpler path. |
| An LDAP directory, or local accounts | Search-then-bind with a service account is the recommended set-up. |
| A reverse proxy with TLS | The application speaks plain HTTP and expects HTTPS in front of it. |
| Network paths | Application → n8n database (5432), application → LDAP (636 or 389), proxy → application (8000). |

The whole installation is two JSON files.

## 1. Choose the database login

Use any login that can read the n8n tables — the one n8n itself uses is fine. There is nothing to run in the
database: no role, no grants, no view.

Being read-only is enforced by the application on its own connection, not by the privileges of the login:
the driver opens every transaction as `READ ONLY`, the session has `default_transaction_read_only=on`, and a
guard refuses any statement that is not a read (see [security.md](security.md#read-only-guarantee)). A login
that could write therefore still cannot write through the dashboard.

A restricted login that a DBA prefers also works. Whatever it may not read shows as "unavailable" on the
cards that need it; the rest of the dashboard is unaffected.

## 2. Write the configuration

```bash
mkdir -p config
cp config/config.example.json  config/config.json
cp config/secrets.example.json config/secrets.json && chmod 600 config/secrets.json
python -m app.config            # validates and prints what is in effect
```

Everything is described in [configuration.md](configuration.md). At minimum set `database_url` and
`secret_key` (secrets) and the sign-in settings (config).

## 3. Run

**Python**

```bash
python -m venv .venv && . .venv/bin/activate && pip install .
uvicorn app.main:app_factory --factory --host 0.0.0.0 --port 8000 --proxy-headers
```

**Container**

```bash
podman build -t n8n-insights .
podman run -p 8000:8000 \
  -v ./config:/srv/config:ro \
  -v ni-data:/srv/data \
  n8n-insights
```

The image runs as an unprivileged user from `/srv`, so `config/config.json` and `config/secrets.json` are
found at their default paths. To inject secrets from an orchestrator instead, mount the secret wherever it
lands and point `NI_SECRETS_FILE` at it, or pass `NI_DATABASE_URL` / `NI_SECRET_KEY` as environment
variables.

Run **one worker**. The caches and the sign-in throttle are per process; a second worker is safe but halves
their effect.

**Compose**

```yaml
services:
  n8n-insights:
    image: n8n-insights            # built from the Containerfile
    restart: unless-stopped
    ports: ["127.0.0.1:8000:8000"]
    volumes:
      - ./config:/srv/config:ro
      - ni-data:/srv/data          # the ETL replica, if you use it
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/healthz')"]
      interval: 30s
volumes:
  ni-data:
```

**systemd**

```ini
[Unit]
Description=n8n Insights
After=network-online.target

[Service]
User=n8n-insights
WorkingDirectory=/opt/n8n-insights
ExecStart=/opt/n8n-insights/.venv/bin/uvicorn app.main:app_factory --factory --host 127.0.0.1 --port 8000 --proxy-headers
Restart=on-failure
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=/opt/n8n-insights/data

[Install]
WantedBy=multi-user.target
```

**Kubernetes** — the points that matter: mount the config file from a ConfigMap and the secrets file from a
Secret (set `NI_CONFIG_FILE` / `NI_SECRETS_FILE` to the mount paths, or pass single secrets as `NI_*`
variables), use `/healthz` as the liveness and `/readyz` as the readiness probe, run one replica, and put a
volume on `/srv/data` only if the ETL replica is SQLite.

## 4. Put it behind HTTPS

Terminate TLS at a reverse proxy and set `cookie_secure: true`. Under a sub-path, set `root_path`:

```nginx
location /insights/ {
    proxy_pass http://127.0.0.1:8000/;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

with `"root_path": "/insights"`. Rate-limit `POST /login` at the proxy as well.

Health endpoints, both unauthenticated: `/healthz` (liveness, no I/O) and `/readyz` (the database answers).

## 5. Sign-in

**LDAP, search-then-bind (recommended).** A service account finds the user, then the user's own password is
checked with a bind.

```json
{
  "auth_mode": "ldap",
  "ldap_url": "ldaps://ldap.example.com:636",
  "ldap_bind_dn": "cn=svc-n8n-insights,ou=service,dc=example,dc=com",
  "ldap_user_base": "ou=people,dc=example,dc=com",
  "ldap_user_filter": "(uid={username})",
  "ldap_allowed_users": ["jdoe", "asmith"]
}
```

plus `ldap_bind_password` in the secrets file. Active Directory: `"ldap_user_filter":
"(sAMAccountName={username})"` and `"ldap_attr_username": "sAMAccountName"`. Directories without `memberOf`: set `ldap_group_base` and `ldap_group_filter`.

**Active Directory, complete example.**

```json
{
  "auth_mode": "ldap",
  "ldap_url": "ldaps://dc01.corp.example.com:636",
  "ldap_ca_file": "/srv/config/corp-ca.pem",
  "ldap_bind_dn": "CN=svc-n8n-insights,OU=Service Accounts,DC=corp,DC=example,DC=com",
  "ldap_user_base": "OU=Staff,DC=corp,DC=example,DC=com",
  "ldap_user_filter": "(&(objectCategory=person)(sAMAccountName={username}))",
  "ldap_attr_username": "sAMAccountName",
  "ldap_attr_name": "displayName",
  "ldap_allowed_users": ["jdoe", "asmith"]
}
```

People type their short login name (`jdoe`), not `CORP\jdoe` or their e-mail address. The service account
needs nothing beyond permission to search the user base.

How a sign-in runs with a bind user: the service account binds and searches for exactly one entry that
matches the filter; the application then binds as that entry with the password that was typed; only after
that does it compare the entry's login attribute with `ldap_allowed_users` and check the group. A wrong
password therefore gets the same answer whether or not the name is on the list.

**LDAP, direct bind.** No service account: `"ldap_user_dn_template": "uid={username},ou=people,dc=example,dc=com"`.

**Local users.** `python -m app.auth` prints a password hash; put `user:hash` entries in the
`local_users` secret. With `auth_mode: ldap` a local user works as a break-glass account when the directory
is down.

Who gets in: only the login names in `ldap_allowed_users` (leave it empty to admit every user the filter finds);
`ldap_required_group` can require a group as well. There are no roles: whoever signs in sees everything. See
[security.md](security.md#access).

## 6. Optional: the ETL replica

Turn it on when you want no analytics load on the n8n database, or history beyond what n8n keeps.

```json
{ "etl_enabled": true, "analytics_source": "replica" }
```

The copy goes to `replica_url` (secret). It is SQLite under `data/` by default — keep that directory on a volume —
or a PostgreSQL database of its own:

```json
// config/secrets.json
{ "replica_url": "postgresql+psycopg://insights:CHANGE-ME@db.example.com:5432/n8n_insights" }
```

The login needs to create tables in that database; the tables are created on the first start and columns added by
a newer version are added in place. Never point `replica_url` at the n8n database itself. With a PostgreSQL
replica the container needs no volume and several instances may run: a PostgreSQL advisory lock lets one of them
copy at a time (SQLite uses a lock file next to the database).

It holds execution and workflow *metadata* and redacted error summaries only: no node parameters, payloads
or credentials. How a pass works is described in [architecture.md](architecture.md#how-an-etl-pass-works). One-off run: `python -m app.etl`. Status is on the System page; a pass can be started
from there.

`etl_enabled: true` with `analytics_source: direct` builds the copy in the background without using it yet —
useful to fill it before switching.

## 7. Optional: the data API

For alerts and scheduled mails. Create a token with `python -m app.config --token`, then:

```json
// config/config.json                // config/secrets.json
{ "api_enabled": true }              { "api_tokens": "alerts:<token>" }
```

Callers send `Authorization: Bearer <token>` to `/api/v1/…`. See [api.md](api.md).

## Licence tracking

If execution limits are set in n8n, the License page
reads the limit, its period and n8n's usage counters from there. Otherwise set `license_executions` to the
quota in your n8n contract, and `license_period` / `license_period_start` to match its renewal. To use the
contract quota even though n8n has a limit, set `license_source` to `config`. See [analytics.md](analytics.md#license-usage) for what is counted.

## Upgrading

1. Deploy the new version.
2. `python -m app.config` — a removed or renamed setting is reported as unknown.
3. Restart.

The replica needs no migration step: missing tables are created at start-up.

## Production checklist

- [ ] `python -m app.config` passes, and the System page shows the data source as read-only.
- [ ] `secret_key` is random and at least 32 characters; `config/secrets.json` is mode `600` and not in version control.
- [ ] HTTPS in front, `cookie_secure: true`, and `POST /login` is rate-limited at the proxy.
- [ ] `auth_mode` is `ldap` (or `local`) — never `none` outside a test.
- [ ] `ldaps://` or StartTLS with `ldap_tls_verify: true`; a private CA is given with `ldap_ca_file`.
- [ ] `ldap_allowed_users` lists exactly the people who should get in.
- [ ] `redaction_enabled` is `true` unless you decided otherwise for everyone who signs in.
- [ ] `timezone` is set; `n8n_base_url` is set if you want "Open in n8n" links.
- [ ] `/healthz` and `/readyz` are wired to your monitoring; the `ni.audit` logger reaches your log pipeline.
- [ ] If the data API is on: it is reachable over HTTPS only and each caller has its own token.
- [ ] `python -m app.config` runs clean, and the System page shows the capabilities you expect.

Day-two tasks — logs, backups, rotating secrets, load — are in [operations.md](operations.md).
