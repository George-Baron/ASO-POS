#!/usr/bin/env bash
# Render build step: install Python packages, build the till/office app, collect static files.
set -euo pipefail
pip install -r backend/requirements.txt
( cd frontend && npm ci && npm run build )
( cd backend && python manage.py collectstatic --noinput )
