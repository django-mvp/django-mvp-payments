"""Settings for the demo project.

Demonstration target, never deployed. It runs on the development server so the
components can be looked at in a browser while they are being built.
"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _dev_env() -> dict[str, str]:
    """Read `demo/.env`, which is untracked and never committed.

    It holds the provider sandbox credentials that make the provider's own
    hosted pages reachable from this demo. Without the file the demo still runs,
    on values that are obviously not real. `demo/.env.example` lists every value
    and where in the provider's dashboard it comes from.

    Returns:
        The file's values, empty when the file does not exist.
    """
    values: dict[str, str] = {}
    env_file = BASE_DIR / "demo" / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            key, separator, value = line.partition("=")
            if separator and not key.lstrip().startswith("#"):
                values[key.strip()] = value.strip().strip("\"'")
    values.update(
        {
            key: os.environ[key]
            for key in (
                "STRIPE_TEST_SECRET_KEY",
                "STRIPE_TEST_WEBHOOK_SECRET",
                "DEMO_ALLOWED_HOSTS",
                "DEMO_SECRET_KEY",
            )
            if key in os.environ
        }
    )
    return values


DEV_ENV = _dev_env()

# A value in `demo/.env` replaces this one, so a contributor who exposes the demo on a
# network does not do it on a key that is public in the repository.
SECRET_KEY = DEV_ENV.get("DEMO_SECRET_KEY") or "django-insecure-demo-project-only"

DEBUG = True

# Only this machine, unless `demo/.env` sets DEMO_ALLOWED_HOSTS, comma separated:
# the demo signs in with published passwords and shows tracebacks.
ALLOWED_HOSTS = [
    host.strip()
    for host in (
        DEV_ENV.get("DEMO_ALLOWED_HOSTS") or "localhost,127.0.0.1,[::1]"
    ).split(",")
    if host.strip()
]

# The development server speaks plain HTTP. A cookie marked Secure is discarded
# by the browser, which leaves GET pages rendering perfectly while every form
# post comes back 403.
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False

# Order matters: the first copy of a template name wins. `demo` supplies `base.html`,
# `mvp_payments` overrides and extends `mvp/account/overview.html`, and `mvp` sits
# directly above `daisy_cotton` so that its icon replaces daisy-cotton's.
INSTALLED_APPS = [
    "demo",
    "mvp_payments",
    "mvp_payments.stripe",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.sites",
    "django.contrib.staticfiles",
    "mvp",
    "object_preferences",
    "daisy_cotton",
    "mvp_layout",
    "easy_icons",
    "crispy_forms",
    "mvp_forms",
    "django_filters",
    "flex_menu",
    "django_cotton",
]

MVP_PAYMENTS = {
    # The Stripe app's two secrets. Without `demo/.env` they are obviously fake, which keeps
    # the system checks quiet and makes any call that needs the real ones fail visibly.
    "STRIPE_SECRET_KEY": DEV_ENV.get(
        "STRIPE_TEST_SECRET_KEY", "sk_test_not_a_real_key"
    ),
    "STRIPE_WEBHOOK_SECRET": DEV_ENV.get(
        "STRIPE_TEST_WEBHOOK_SECRET", "whsec_not_a_real_secret"
    ),
    # The site's own billing emails, each turned on by itself. Off by default; turn
    # off the matching Stripe customer email in its dashboard when turning one on.
    "STRIPE_EMAIL_RECEIPT": True,
    "STRIPE_EMAIL_PAYMENT_FAILED": True,
    "STRIPE_EMAIL_TRIAL_ENDING": True,
}

# Every email goes to Mailpit, a mail catcher whose inbox shows each one's HTML and
# plain text at phone and desktop widths: docker run -p 8025:8025 -p 1025:1025
# axllent/mailpit
EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = "localhost"
EMAIL_PORT = 1025
DEFAULT_FROM_EMAIL = "Payments demo <billing@example.com>"

SITE_ID = 1

# django-mvp keeps each person's preferences on the user model.
AUTH_USER_MODEL = "demo.User"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    # The shell puts the site's name in every page title and in the navbar,
    # reading it from request.site. This middleware is what puts it there;
    # without it the name renders empty and nothing raises.
    "django.contrib.sites.middleware.CurrentSiteMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "mvp.middleware.PreferencesMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "demo.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "mvp.context_processors.mvp_config",
            ],
        },
    },
]

WSGI_APPLICATION = "demo.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "demo.sqlite3",
    }
}

# The plans page reads its catalogue from the cache. Files, so the primed demo catalogue and the
# runserver process share it and it survives a restart.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": BASE_DIR / ".demo-cache",
    }
}

CRISPY_ALLOWED_TEMPLATE_PACKS = ["daisyui"]
CRISPY_TEMPLATE_PACK = "daisyui"

# django-mvp's development sign-in pages, registered by the Account Center's URLconf.
# The shell draws its sign-out control only when `account_logout` resolves.
LOGIN_URL = "account_login"
LOGIN_REDIRECT_URL = "account-center"

# Neither key is checked at startup: a missing one fails when a page first renders a menu.
FLEX_MENUS = {
    "renderers": {
        "sidebar": "mvp.renderers.SidebarRenderer",
        "dock": "mvp.renderers.MobileFooterNavRenderer",
    },
}

# Left unset, the first icon on the page raises.
EASY_ICONS = {
    "default": {
        "renderer": "easy_icons.renderers.ProviderRenderer",
        "config": {"tag": "i"},
        "packs": ["mvp.utils.BS5_ICONS"],
        "icons": {
            "payments": "bi bi-credit-card",
            "plan": "bi bi-collection",
            "subscription": "bi bi-arrow-repeat",
        },
    },
}

# Deep-merged over django-mvp's defaults, so only the differences appear here.
MVP_CONFIG = {
    "layout": {
        "sidebar": {
            "title": "django-mvp-payments",
            # Narrow to an icon rail rather than sliding away, so a pricing
            # page can be given the full width without losing its navigation.
            "collapse": "icons",
        },
        "navbar": {
            # The theme dropdown lists every theme by name, which a page
            # showing several themes needs. The one-button cycle django-mvp
            # draws by default only steps through light, dark and automatic.
            "actions": [
                "mvp.actions.theme-controller",
                "mvp.actions.language-switcher-modal",
            ],
        },
    },
    "theme": {
        # Several themes, so it can be seen that the components follow the site's theme.
        "choices": ["light", "dark", "corporate", "dracula"],
    },
}

STATIC_URL = "/static/"

USE_TZ = True
USE_I18N = True
LANGUAGE_CODE = "en-us"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
