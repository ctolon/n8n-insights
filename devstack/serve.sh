#!/usr/bin/env bash
# Run the app against the dev stack: http://localhost:8765  (test accounts: ayse / ayse-dev-pass, mehmet / mehmet-dev-pass)
cd "$(dirname "$0")/.." && . devstack/env.sh
exec ~/.venvs/n8n-insights/bin/uvicorn app.main:app_factory --factory --host 0.0.0.0 --port 8765
