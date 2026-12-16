import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from core.legacy_config import parse_mysql_uri


BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _ensure_mysql_driver() -> None:
    use_mysql = (
        os.environ.get("REDGED_USE_MARIADB", "0") == "1"
        or os.environ.get("DATABASE_URL", "").strip().startswith("mysql://")
    )
    if not use_mysql:
        return
    try:
        import MySQLdb  # noqa: F401
    except ImportError:
        try:
            import pymysql

            pymysql.install_as_MySQLdb()
        except ImportError:
            pass


_ensure_mysql_driver()

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "redged-development-key-change-me")
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = os.environ.get(
    "DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1"
).split(",")
CSRF_TRUSTED_ORIGINS = os.environ.get(
    "DJANGO_CSRF_TRUSTED_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173",
).split(",")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "core.apps.CoreConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.AppErrorLogMiddleware",
]

ROOT_URLCONF = "ged_project.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]
WSGI_APPLICATION = "ged_project.wsgi.application"

def _sqlite_database():
    custom_path = os.environ.get("REDGED_SQLITE_PATH", "").strip()
    db_name = Path(custom_path) if custom_path else BASE_DIR / "db.sqlite3"
    return {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": db_name,
    }


def _mariadb_options() -> dict:
    options: dict = {
        "charset": "utf8mb4",
        "init_command": "SET sql_mode='STRICT_TRANS_TABLES'",
    }
    if os.environ.get("MARIADB_SSL", "0") == "1":
        ssl_options: dict = {}
        ca_path = os.environ.get("MARIADB_SSL_CA", "").strip()
        if ca_path:
            ssl_options["ca"] = ca_path
        else:
            ssl_options["check_hostname"] = False
        options["ssl"] = ssl_options
    return options


def _build_default_database():
    if "test" in sys.argv and os.environ.get("REDGED_TEST_USE_MARIADB", "0") != "1":
        return _sqlite_database()

    database_url = os.environ.get("DATABASE_URL", "").strip()
    use_mariadb = os.environ.get("REDGED_USE_MARIADB", "0") == "1"

    mariadb = None
    if database_url.startswith("mysql://"):
        mariadb = parse_mysql_uri(database_url)
    elif use_mariadb:
        port_raw = os.environ.get("MARIADB_PORT", "3306")
        try:
            port = int(port_raw)
        except (TypeError, ValueError):
            port = 3306
        mariadb = parse_mysql_uri(
            "mysql://%(user)s:%(password)s@%(host)s:%(port)s/%(name)s"
            % {
                "user": os.environ.get("MARIADB_USER", "ged-user"),
                "password": os.environ.get("MARIADB_PASSWORD", ""),
                "host": os.environ.get("MARIADB_HOST", "127.0.0.1"),
                "port": port,
                "name": os.environ.get("MARIADB_DATABASE", "GED_DB"),
            }
        )

    if mariadb:
        mysql_engine = "django.db.backends.mysql"
        if os.environ.get("REDGED_MARIADB_LEGACY_VERSION", "1") == "1":
            mysql_engine = "ged_project.db_backends.legacy_mariadb"
        return {
            "ENGINE": mysql_engine,
            "NAME": mariadb.database,
            "USER": mariadb.user,
            "PASSWORD": mariadb.password,
            "HOST": mariadb.host,
            "PORT": str(mariadb.port),
            "OPTIONS": _mariadb_options(),
        }

    return _sqlite_database()


DATABASES = {"default": _build_default_database()}

AUTHENTICATION_BACKENDS = [
    "core.auth_backends.LdapBackend",
    "django.contrib.auth.backends.ModelBackend",
]
if os.environ.get("REDGED_LEGACY_AUTH", "0") == "1":
    AUTHENTICATION_BACKENDS = [
        "core.auth_backends.LdapBackend",
        "core.auth_backends.Web2pyLegacyBackend",
        "django.contrib.auth.backends.ModelBackend",
    ]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
_media_root = os.environ.get("REDGED_MEDIA_ROOT", "").strip()
MEDIA_ROOT = Path(_media_root) if _media_root else BASE_DIR / "media"
MEDIA_URL = "/media/"

if os.environ.get("DJANGO_BEHIND_PROXY", "0") == "1":
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    USE_X_FORWARDED_HOST = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "EXCEPTION_HANDLER": "core.drf_exception_handler.redged_exception_handler",
}
