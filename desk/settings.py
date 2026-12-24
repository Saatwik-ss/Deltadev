import hashlib
import os
import secrets
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
DEV = os.getenv("DESK_DEV") == "1" and not os.getenv("RENDER")
DEBUG = False


def secret(key):
    value = os.environ.get(key) or (secrets.token_urlsafe(48) if DEV else "")
    if len(value) < 40:
        raise ImproperlyConfigured("Missing or weak deployment secret: " + key)
    return value


_session_secret = secret("DJANGO_SECRET_KEY")
SECRET_KEY = hashlib.sha512(_session_secret.encode()).hexdigest()
VAULT_KEY = secret("BROKER_ENCRYPTION_KEY")
if _session_secret == VAULT_KEY:
    raise ImproperlyConfigured("Use distinct deployment secrets")
DOMAIN = (
    f"127.0.0.1:{int(os.getenv('DESK_DEV_PORT', '8877'))}"
    if DEV
    else os.getenv("DESK_DOMAIN") or os.environ["RENDER_EXTERNAL_HOSTNAME"]
)
ORIGIN = ("http://" if DEV else "https://") + DOMAIN
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "testserver"] if DEV else [DOMAIN]
if os.getenv("RENDER_EXTERNAL_HOSTNAME") and not DEV:
    ALLOWED_HOSTS.append(os.environ["RENDER_EXTERNAL_HOSTNAME"])
ROOT_URLCONF = "desk.urls"
ASGI_APPLICATION = "desk.asgi.application"
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "desk",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "desk.files.stream_files",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "desk.security.Boundary",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
    }
]
DATABASES = (
    {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "dev.sqlite3",
            # Serialize the read-modify-write counters shared by HTTP and ASGI.
            "OPTIONS": {"transaction_mode": "IMMEDIATE", "timeout": 10},
        }
    }
    if DEV
    else {
        "default": dj_database_url.parse(
            os.environ["DATABASE_URL"], conn_max_age=0, conn_health_checks=True
        )
    }
)
if not DEV and DATABASES["default"]["ENGINE"] != "django.db.backends.postgresql":
    raise ImproperlyConfigured("Production requires PostgreSQL")
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "assets"]
# The navigation worker must be served at the root to cover the homepage.
WHITENOISE_ROOT = BASE_DIR / "public"
WHITENOISE_USE_FINDERS = DEV
WHITENOISE_AUTOREFRESH = DEV
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        if DEV
        else "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}
SECURE_PROXY_SSL_HEADER = None if DEV else ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = not DEV
SECURE_REDIRECT_EXEMPT = [r"^healthz$", r"^readyz$"]
SECURE_HSTS_SECONDS = 0 if DEV else 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEV
SECURE_HSTS_PRELOAD = False
SECURE_REFERRER_POLICY = "no-referrer"
SECURE_CONTENT_TYPE_NOSNIFF = True
SESSION_COOKIE_NAME = "desk_dev" if DEV else "__Host-dd"
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = not DEV
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_USE_SESSIONS = True
SESSION_COOKIE_AGE = 8 * 3600
CSRF_FAILURE_VIEW = "desk.security.denied"
X_FRAME_OPTIONS = "DENY"
DATA_UPLOAD_MAX_MEMORY_SIZE = 16384
DATA_UPLOAD_MAX_NUMBER_FIELDS = 18
FILE_UPLOAD_MAX_MEMORY_SIZE = 0
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "Asia/Kolkata"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation." + name}
    for name in (
        "CommonPasswordValidator",
        "NumericPasswordValidator",
        "UserAttributeSimilarityValidator",
    )
] + [
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 16},
    }
]
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"null": {"class": "logging.NullHandler"}},
    "loggers": {
        "django.request": {"handlers": ["null"], "propagate": False},
        "django.security": {"handlers": ["null"], "propagate": False},
        "urllib3": {"handlers": ["null"], "propagate": False},
    },
}
