#!/usr/bin/env bash
# Local verification stack: real n8n (creates the genuine schema) + Postgres + GLAuth (LDAP).
# Dev-only credentials; never use these outside this throwaway stack.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
POD=n8n-insights-dev
podman pod exists "$POD" && podman pod rm -f "$POD"
podman pod create --name "$POD" -p 55432:5432 -p 55678:5678 -p 53893:3893
podman run -d --pod "$POD" --name "$POD-pg" \
  -e POSTGRES_USER=n8n -e POSTGRES_PASSWORD=n8n-dev-pass -e POSTGRES_DB=n8n \
  docker.io/library/postgres:16
until podman exec "$POD-pg" pg_isready -U n8n -d n8n >/dev/null 2>&1; do sleep 1; done
sleep 2
podman run -d --pod "$POD" --name "$POD-n8n" \
  -e DB_TYPE=postgresdb -e DB_POSTGRESDB_HOST=127.0.0.1 -e DB_POSTGRESDB_PORT=5432 \
  -e DB_POSTGRESDB_DATABASE=n8n -e DB_POSTGRESDB_USER=n8n -e DB_POSTGRESDB_PASSWORD=n8n-dev-pass \
  -e N8N_ENCRYPTION_KEY=dev-only-encryption-key -e N8N_DIAGNOSTICS_ENABLED=false \
  -e N8N_VERSION_NOTIFICATIONS_ENABLED=false -e N8N_PERSONALIZATION_ENABLED=false \
  -e EXECUTIONS_DATA_SAVE_ON_SUCCESS=all -e EXECUTIONS_DATA_SAVE_ON_ERROR=all \
  -e EXECUTIONS_DATA_PRUNE=false -e EXECUTIONS_DATA_SAVE_MANUAL_EXECUTIONS=true -e GENERIC_TIMEZONE=Europe/Istanbul \
  docker.io/n8nio/n8n:latest
# GLAuth copies its config at start, so mount a private copy
mkdir -p "$HOME/.cache/n8n-insights-dev" && cp "$HERE/glauth.cfg" "$HOME/.cache/n8n-insights-dev/config.cfg"
podman run -d --pod "$POD" --name "$POD-ldap" \
  -v "$HOME/.cache/n8n-insights-dev/config.cfg:/app/config/config.cfg:Z" \
  docker.io/glauth/glauth:latest
echo "waiting for n8n migrations..."
for i in $(seq 1 120); do
  curl -fsS http://127.0.0.1:55678/healthz >/dev/null 2>&1 && { echo "n8n ready"; break; }
  sleep 2
done
podman ps --pod --filter "pod=$POD" --format '{{.Names}} {{.Status}}'
