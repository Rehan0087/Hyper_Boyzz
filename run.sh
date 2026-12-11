#!/usr/bin/env bash
# Linux/macOS launcher: creates a venv, installs requirements, starts the server.
set -euo pipefail
cd "$(dirname "$0")"
[ -d venv ] || python3 -m venv venv
source venv/bin/activate
pip install -q -r requirements.txt
[ -f .env ] || cp .env.example .env
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
