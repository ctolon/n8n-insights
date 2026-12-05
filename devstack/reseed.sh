#!/usr/bin/env bash
# Replace the demo seed in the throwaway dev database (n8n's own rows are left alone).
set -eu
cd "$(dirname "$0")/.."
U=postgresql+psycopg://n8n:n8n-dev-pass@127.0.0.1:55432/n8n
[ -f devstack/_en.py ] && ~/.venvs/n8n-insights/bin/python devstack/_en.py "$U"
~/.venvs/n8n-insights/bin/python devstack/seed_demo.py "$U" --reset
