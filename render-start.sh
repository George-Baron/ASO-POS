#!/usr/bin/env bash
# Render start step: update the database, create the first administrator once, then serve.
set -euo pipefail
cd backend
python manage.py migrate --noinput
if [ -n "${BOOTSTRAP_ADMIN_EMAIL:-}" ] && [ -n "${BOOTSTRAP_ADMIN_PASSWORD:-}" ]; then
  if [ "$(python manage.py shell -c 'from apps.core.models import Company; print(Company.objects.unscoped().count())' | tail -1)" = "0" ]; then
    printf '%s\n' "$BOOTSTRAP_ADMIN_PASSWORD" | python manage.py bootstrap_org \
      --organisation "${BOOTSTRAP_ORG:-My Organisation}" --company-code "${BOOTSTRAP_COMPANY_CODE:-MAIN}" \
      --company-name "${BOOTSTRAP_COMPANY_NAME:-My Company}" --admin-email "$BOOTSTRAP_ADMIN_EMAIL" \
      --currency "${BOOTSTRAP_CURRENCY:-NGN}" --password-stdin
  fi
fi
# One worker: the in-process scheduler (outbox and nightly stock check) must run once, not once per worker.
export ASO_INPROCESS_SCHEDULER=1
exec gunicorn config.wsgi --bind 0.0.0.0:${PORT:-8000} --workers 1 --threads 4 --timeout 60
