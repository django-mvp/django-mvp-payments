"""System checks for the settings the Stripe app cannot run without, or run well without."""

from __future__ import annotations

import difflib
from typing import Any

from django.conf import settings
from django.core import checks
from django.core.checks import CheckMessage, Error
from django.core.exceptions import ImproperlyConfigured
from django.utils.translation import gettext as _

from . import conf

REQUIRED = (
    ("STRIPE_SECRET_KEY", "mvp_payments_stripe.E001"),
    ("STRIPE_WEBHOOK_SECRET", "mvp_payments_stripe.E002"),
)

DUMMY_CACHE = "django.core.cache.backends.dummy.DummyCache"
LOCAL_MEMORY_CACHE = "django.core.cache.backends.locmem.LocMemCache"


def check_settings(app_configs: Any, **kwargs: Any) -> list[CheckMessage]:
    """Report each ``MVP_PAYMENTS`` setting that is missing, malformed or unknown.

    Args:
        app_configs: The app configs being checked, ignored.
        **kwargs: The rest of the check framework's arguments.

    Returns:
        One error for each missing secret, each timeout that is not a whole, positive
        number of seconds and each email setting that is not ``True`` or ``False``,
        and one warning for each key the app does not read. A message names the
        setting, never a value.
    """
    try:
        configured = conf.configured()
    except ImproperlyConfigured as error:
        return [
            Error(
                str(error),
                hint=_("Set MVP_PAYMENTS to a dictionary in the project's settings."),
                id="mvp_payments_stripe.E003",
            )
        ]
    messages: list[CheckMessage] = [
        Error(
            _("MVP_PAYMENTS['%(name)s'] is not set.") % {"name": name},
            hint=_("Set it in the project's settings, from runtime configuration."),
            id=check_id,
        )
        for name, check_id in REQUIRED
        if not configured.get(name)
    ]
    messages.extend(
        Error(
            _("MVP_PAYMENTS['%(name)s'] must be a whole number of seconds above zero.")
            % {"name": name},
            hint=_(
                "An integer such as %(default)s. A value that is not one would keep "
                "the "
                "setting from doing what it names."
            )
            % {"default": conf.DEFAULTS[name]},
            id="mvp_payments_stripe.E004",
        )
        for name in conf.SECONDS
        if name in configured and not conf.is_seconds(configured[name])
    )
    messages.extend(
        Error(
            _("MVP_PAYMENTS['%(name)s'] must be True or False.") % {"name": name},
            hint=_("Set it to True to send the email, or leave it out or False."),
            id="mvp_payments_stripe.E005",
        )
        for name in conf.BOOLEANS
        if name in configured and not isinstance(configured[name], bool)
    )
    for name in configured:
        if name in conf.DEFAULTS:
            continue
        close = difflib.get_close_matches(str(name), conf.DEFAULTS, n=1)
        messages.append(
            checks.Warning(
                _("MVP_PAYMENTS['%(name)s'] is not a setting this app reads.")
                % {"name": name},
                hint=_("Did you mean %(close)s?") % {"close": close[0]}
                if close
                else _("The settings are %(names)s.")
                % {"names": ", ".join(conf.DEFAULTS)},
                id="mvp_payments_stripe.W002",
            )
        )
    return messages


def check_cache(app_configs: Any, **kwargs: Any) -> list[CheckMessage]:
    """Warn when the default cache cannot do everything the Stripe app asks of it.

    The default cache carries the plans catalogue, the minute Stripe is remembered as
    unavailable, the count behind each person's rate limit on checkout and the portal,
    and the pause on the return from Stripe. The dummy cache keeps none of them, and a
    cache each process keeps for itself splits them between workers.

    Args:
        app_configs: The app configs being checked, ignored.
        **kwargs: The rest of the check framework's arguments.

    Returns:
        One warning when the default cache is Django's dummy cache, and one when it is
        the local-memory cache.
    """
    backend = settings.CACHES.get("default", {}).get("BACKEND")
    if backend == DUMMY_CACHE:
        return [
            checks.Warning(
                _(
                    "CACHES['default'] is the dummy cache, so the Stripe catalogue is "
                    "never kept, the rate limits cannot count and refuse every "
                    "checkout "
                    "and portal request, and the pause on the return from Stripe "
                    "never holds."
                ),
                hint=_(
                    "Use a cache that keeps entries, shared by every worker, so the "
                    "plans "
                    "page does not ask Stripe on every view and the limits work."
                ),
                id="mvp_payments_stripe.W001",
            )
        ]
    if backend == LOCAL_MEMORY_CACHE:
        return [
            checks.Warning(
                _(
                    "CACHES['default'] is a local-memory cache, which each process "
                    "keeps "
                    "for itself. With more than one worker each counts its own rate "
                    "limits, "
                    "and a change to the plans that Stripe reports reaches only the "
                    "worker "
                    "that heard of it."
                ),
                hint=_(
                    "Local memory suits a single process. Use a cache that every "
                    "worker "
                    "shares, such as Redis, Memcached, the database or files."
                ),
                id="mvp_payments_stripe.W003",
            )
        ]
    return []
