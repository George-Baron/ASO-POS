from .settings import *  # noqa: F403

DATABASES["default"] = env.db(  # noqa: F405
    "TEST_DATABASE_URL", default="postgres://aso:aso@localhost:5433/aso"
)
DATABASES["default"]["ATOMIC_REQUESTS"] = False
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # speed only; never in settings.py
CASHIER_PIN_ITERATIONS = 1000  # speed only
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
CELERY_TASK_ALWAYS_EAGER = True
SECURE_SSL_REDIRECT = False
DEFAULT_THROTTLE = REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]  # noqa: F405
REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] = {  # noqa: F405
    "login": "1000/min",
    "invite_accept": "1000/min",
    "sensitive": "1000/min",
    "device": "1000/min",
    "store": "1000/min",
    "store_pay": "1000/min",
}
LOGGING["root"]["level"] = "WARNING"  # noqa: F405
INSTALLED_APPS = [*INSTALLED_APPS, "apps.core.tests.testdocs"]  # noqa: F405
