#!/usr/bin/env bash
# Linux/macOS test runner.
set -euo pipefail
cd "$(dirname "$0")"
[ -d venv ] || python3 -m venv venv
source venv/bin/activate
pip install -q -r requirements.txt
OPENAI_API_KEY= ANTHROPIC_API_KEY= python -m pytest -v "$@"
