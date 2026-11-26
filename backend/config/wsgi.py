import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
application = get_wsgi_application()

if os.environ.get("ASO_INPROCESS_SCHEDULER") == "1":
    # Single-service hosting with no separate worker: run the two scheduled jobs inside the one web process.
    # Use ONE gunicorn worker with this switch (render-start.sh does), or each worker would run them.
    from config.scheduler import start

    start()
