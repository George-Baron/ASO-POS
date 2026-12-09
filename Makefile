.PHONY: setup dev test schema backup

setup:
	scripts/setup
dev:
	scripts/dev
test:
	scripts/test
schema:
	cd backend && DJANGO_SETTINGS_MODULE=config.settings_test python manage.py spectacular --validate --fail-on-warn --file openapi.yaml
backup:
	ops/backup.sh ./backups
