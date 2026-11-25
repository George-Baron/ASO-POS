.PHONY: setup dev test schema up backup
set# Optional: production-style container run (not needed for local use)
up:
	scripts/setup
dev:
	scripts/dev
test:
	scripts/test
schema:
	cd backend && DJANGO_SETTINGS_MODULE=config.settings_test python manage.py spectacular --validate --fail-on-warn --file openapi.yaml
# Optional: production-style container run (not needed for local use)
up:
	docker compose up --build
back# Optional: production-style container run (not needed for local use)
up:
	ops/backup.sh ./backups
