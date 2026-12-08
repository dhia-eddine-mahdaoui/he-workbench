import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEBUG = os.environ.get("WORKBENCH_DEBUG", "1") == "1"
SECRET_KEY = os.environ.get("WORKBENCH_SECRET_KEY") or (
    "django-insecure-local-workbench-development-only" if DEBUG else None
)
ALLOWED_HOSTS = os.environ.get("WORKBENCH_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]").split(",")
PUBLIC_BASE_URL = os.environ.get("WORKBENCH_PUBLIC_BASE_URL", "").rstrip("/")

ROOT_URLCONF = "workbench.urls"
WSGI_APPLICATION = "workbench.wsgi.application"
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "wagtail",
    "wagtail.admin",
    "wagtail.documents",
    "wagtail.images",
    "wagtail.snippets",
    "wagtail.sites",
    "wagtail.users",
    "wagtail.embeds",
    "wagtail.search",
    "wagtail.contrib.forms",
    "wagtail.contrib.redirects",
    "modelcluster",
    "taggit",
    "rest_framework",
    "django.contrib.humanize",
    "reports",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("WORKBENCH_DB_NAME", "workbench"),
        "USER": os.environ.get("WORKBENCH_DB_USER", "workbench"),
        "PASSWORD": os.environ.get("WORKBENCH_DB_PASSWORD", "workbench"),
        "HOST": os.environ.get("WORKBENCH_DB_HOST", "127.0.0.1"),
        "PORT": os.environ.get("WORKBENCH_DB_PORT", "55473"),
    }
}
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
    ]},
}]

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LANGUAGE_CODE = "en-gb"
TIME_ZONE = "UTC"
USE_TZ = True
WAGTAIL_SITE_NAME = "HE Data Migration Workbench"
WAGTAILADMIN_BASE_URL = PUBLIC_BASE_URL or "http://127.0.0.1:8000"
