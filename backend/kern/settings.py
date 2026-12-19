import os
import secrets
import sys
from pathlib import Path

from kern.secretfile import read_or_create

BASE_DIR = Path(__file__).resolve().parent.parent
# Test mode (one shared database instead of one per user): `manage.py test`, or KERN_TESTING=1
# (pytest sets it, see kern_testenv.py). Only the command itself counts, so an argument that
# happens to be "test" (`manage.py demo --user test`) does not switch it on.
KERN_TESTING = sys.argv[1:2] == ["test"] or os.environ.get("KERN_TESTING") == "1"
if KERN_TESTING:
    os.environ.setdefault("KERN_NO_AUTO_BACKUP", "1")
DATA_DIR = Path(os.environ.get("KERN_DATA_DIR") or BASE_DIR / "data")
DATA_DIR.mkdir(parents=True, exist_ok=True)
# Each user's database, files and repositories live in DATA_DIR/users/<id>/ (see kern/tenancy.py).
HTTPS = os.environ.get("KERN_HTTPS", "0") == "1"  # served over HTTPS (by a proxy in front)
# Kern's own SearXNG for the home page's search (docker-compose.yml; never published on a port).
KERN_SEARXNG_URL = os.environ.get("KERN_SEARXNG_URL") or "http://searxng:8080"


def _secret_key() -> str:
    env = os.environ.get("KERN_SECRET_KEY")
    if env:
        return env
    # Created once, atomically: services starting together all read the same complete key.
    return read_or_create(DATA_DIR / "secret_key", lambda: secrets.token_urlsafe(50).encode()).decode()


SECRET_KEY = _secret_key()
DEBUG = os.environ.get("KERN_DEBUG", "0") == "1"
ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.sessions",
    "rest_framework",
    "accounts",
    "notes",
    "mail",
    "kernapps",
    "home",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "kern.middleware.SurfaceMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "kern.middleware.ApiGuardMiddleware",
    "kern.middleware.AccessMiddleware",
    "mail.api.guard.MailGuardMiddleware",
]

# ---- accounts and sessions
# Over HTTPS the cookie is "__Host-": the browser then only accepts it from this exact address, never set
# by a sibling address (with separate addresses, an app on the apps address can't plant one; README).
SESSION_COOKIE_NAME = "__Host-kern_sid" if HTTPS else "kern_sid"
SESSION_COOKIE_AGE = 60 * 60 * 24 * 30
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = HTTPS
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https") if HTTPS else None
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
DATABASE_ROUTERS = ["kern.router.TenantRouter"]
STORAGES = {
    "default": {"BACKEND": "kern.storage.TenantStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

ROOT_URLCONF = "kern.urls"
WSGI_APPLICATION = "kern.wsgi.application"
TEMPLATES = []

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "accounts.sqlite3",  # accounts, sessions, site settings
        "OPTIONS": {
            "transaction_mode": "IMMEDIATE",
            "timeout": 20,
            "init_command": (
                "PRAGMA journal_mode=WAL;"
                "PRAGMA synchronous=NORMAL;"
                "PRAGMA foreign_keys=ON;"
                "PRAGMA busy_timeout=20000;"
            ),
        },
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"

MEDIA_ROOT = DATA_DIR / "media"
MEDIA_URL = "/media/"
DATA_UPLOAD_MAX_MEMORY_SIZE = 64 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 8 * 1024 * 1024
# Big uploads (a backup to restore can be gigabytes) are spooled on the data volume, not in the
# container's own /tmp, which may be small.
FILE_UPLOAD_TEMP_DIR = DATA_DIR / "tmp"
FILE_UPLOAD_TEMP_DIR.mkdir(parents=True, exist_ok=True)

# ---- logging: everything to stderr, so `docker compose logs` shows it (also unhandled errors,
# which Django otherwise only mails to ADMINS). KERN_LOG_LEVEL=DEBUG|INFO|WARNING|ERROR.
LOG_LEVEL = (os.environ.get("KERN_LOG_LEVEL") or "").strip().upper()
if LOG_LEVEL not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):  # unset or a typo: never fail to start
    LOG_LEVEL = "WARNING" if KERN_TESTING else "INFO"
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"stderr": {"class": "logging.StreamHandler", "formatter": "plain"}},  # stderr by default
    "root": {"handlers": ["stderr"], "level": LOG_LEVEL},
    "loggers": {
        "django": {"handlers": ["stderr"], "level": LOG_LEVEL, "propagate": False},
        # Errors (500s, with the traceback) only: 4xx answers are part of normal use.
        "django.request": {"level": "ERROR"},
        "django.security.DisallowedHost": {"level": "ERROR"},
    },
}

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["accounts.auth.SessionUser"],
    "DEFAULT_PERMISSION_CLASSES": ["accounts.auth.IsSignedIn"],
    "UNAUTHENTICATED_USER": None,
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
        "rest_framework.parsers.MultiPartParser",
    ],
}

# Extra host names (comma separated) allowed as the Origin of writes, e.g. when a proxy rewrites Host.
KERN_TRUSTED_HOSTS = os.environ.get("KERN_TRUSTED_HOSTS", "").split(",")

# ---- mail (mail/): each user connects their own account in Settings → Mail.
# Processing pipeline for incoming mail, in order (see mail/pipeline/).
MAIL_PIPELINE = [
    "mail.pipeline.stages.RiskStage",
    "mail.pipeline.stages.ContactsStage",
    "mail.pipeline.stages.ContactPhotoStage",
    "mail.pipeline.stages.BlockListStage",
    "mail.pipeline.stages.SpamFilterStage",
    "mail.pipeline.stages.CategoryStage",
    "mail.pipeline.stages.PrivateSortStage",
    "mail.pipeline.stages.PackageStage",
    "mail.pipeline.stages.CodeStage",
    "mail.pipeline.stages.MuteStage",
    "mail.pipeline.stages.SnoozeReplyStage",
]
RISK_RULES_FILE = os.environ.get("KERN_RISK_RULES_FILE") or str(BASE_DIR / "mail" / "risk" / "rules.yaml")
IMAGE_PROXY_MAX_BYTES = 10 * 1024 * 1024
MAX_ATTACHMENT_BYTES = int(os.environ.get("KERN_MAIL_MAX_ATTACHMENT_MB") or "25") * 1024 * 1024
MAIL_TUNING = {
    "POLL_SECONDS": int(os.environ.get("KERN_MAIL_POLL_SECONDS") or "120"),
    "FETCH_BATCH": int(os.environ.get("KERN_MAIL_FETCH_BATCH") or "50"),
}

