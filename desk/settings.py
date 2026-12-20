import ipaddress
import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured

BASE = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("BOARD_DATA", BASE / ".data")).resolve()
DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
key = DATA / "secret"
if not key.exists():
    with os.fdopen(os.open(key, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
        f.write(secrets.token_urlsafe(64))
SECRET_KEY = key.read_text().strip()
PUBLIC_URL = os.environ.get("BOARD_URL", "http://127.0.0.1:8787").rstrip("/")
url = urlsplit(PUBLIC_URL)
LAN = None
if os.environ.get("BOARD_LAN") and url.scheme == "http":
    LAN = ipaddress.IPv4Network(os.environ["BOARD_LAN"])
    private = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    if (
        not any(LAN.subnet_of(ipaddress.IPv4Network(n)) for n in private)
        or ipaddress.IPv4Address(url.hostname) not in LAN
    ):
        raise ImproperlyConfigured(
            "BOARD_LAN must be a private subnet containing the HTTP address."
        )
if (
    not url.hostname
    or url.path
    or url.query
    or url.fragment
    or url.username
    or (
        url.scheme != "https"
        and not (
            url.scheme == "http" and (LAN or url.hostname in ("localhost", "127.0.0.1"))
        )
    )
):
    raise ImproperlyConfigured(
        "Use an HTTPS origin for BOARD_URL or explicitly set BOARD_LAN for private HTTP."
    )
ALLOWED_HOSTS = [url.hostname]
if url.scheme == "https":
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = 31536000
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
SESSION_COOKIE_AGE = 12 * 3600
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = True
SECURE_REFERRER_POLICY = "same-origin"
ROOT_URLCONF = "desk.urls"
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "desk",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "desk.access.Gate",
]
WHITENOISE_ROOT = BASE / "static"
WHITENOISE_MAX_AGE = 60
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA / "desk.sqlite3",
        "OPTIONS": {"transaction_mode": "IMMEDIATE", "timeout": 10},
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
TIME_ZONE = "UTC"
USE_TZ = True
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation." + name, **opts}
    for name, opts in [
        ("MinimumLengthValidator", {"OPTIONS": {"min_length": 14}}),
        ("CommonPasswordValidator", {}),
        ("UserAttributeSimilarityValidator", {}),
        ("NumericPasswordValidator", {}),
    ]
]
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024
FILE_UPLOAD_PERMISSIONS = 0o600
PASSWORD_RESET_TIMEOUT = 24 * 60 * 60
