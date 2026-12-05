#!/usr/bin/env bash
# Regenerate docs/datasets.md from the code (needs the dev stack).
cd "$(dirname "$0")/.." && . devstack/env.sh && ~/.venvs/n8n-insights/bin/python -W ignore devstack/gen_dataset_docs.py
