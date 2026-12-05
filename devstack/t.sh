cd "$(dirname "$0")/.." && ~/.venvs/n8n-insights/bin/python -m pytest -q 2>&1 | tail -25
