# Sourced by the dev scripts: point the app at the dev configuration files.
export NI_CONFIG_FILE=devstack/config.json NI_SECRETS_FILE=devstack/secrets.json
# The dev app connects with n8n's own database login (throwaway): being read-only is the application's job,
# not that of a database role.
export NI_DATABASE_URL=postgresql+psycopg://n8n:n8n-dev-pass@127.0.0.1:55432/n8n
