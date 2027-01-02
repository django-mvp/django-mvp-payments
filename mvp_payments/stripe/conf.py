"""The project's ``MVP_PAYMENTS`` settings, read in one place with their defaults."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

#: Seconds a request to Stripe may take when ``MVP_PAYMENTS["STRIPE_TIMEOUT"]`` is not
# set.
#: Every call the app makes is answered in well under a second, and a worker waiting
# longer
#: is one a public page cannot use. The SDK's own default is 80.
TIMEOUT = 10

#: Seconds the plans are kept when ``MVP_PAYMENTS["STRIPE_CATALOGUE_TIMEOUT"]`` is not
# set.
CATALOGUE_TIMEOUT = 3600

#: Every key the app reads, with the value it has when the project leaves it out.
DEFAULTS: dict[str, Any] = {
    "STRIPE_SECRET_KEY": "",
    "STRIPE_WEBHOOK_SECRET": "",
    "STRIPE_TIMEOUT": TIMEOUT,
    "STRIPE_CATALOGUE_TIMEOUT": CATALOGUE_TIMEOUT,
    "STRIPE_EMAIL_RECEIPT": False,
    "STRIPE_EMAIL_PAYMENT_FAILED": False,
    "STRIPE_EMAIL_TRIAL_ENDING": False,
    "STRIPE_EMAIL_PAYMENT_ACTION_REQUIRED": False,
}

#: The keys whose value is a number of seconds.
SECONDS = ("STRIPE_TIMEOUT", "STRIPE_CATALOGUE_TIMEOUT")

#: The keys whose value is ``True`` or ``False``: each turns one email on.
BOOLEANS = (
    "STRIPE_EMAIL_RECEIPT",
    "STRIPE_EMAIL_PAYMENT_FAILED",
    "STRIPE_EMAIL_TRIAL_ENDING",
    "STRIPE_EMAIL_PAYMENT_ACTION_REQUIRED",
)


def configured() -> dict[str, Any]:
    """Read what the project set in ``MVP_PAYMENTS``, exactly as it set it.

    Returns:
        The project's own entries, with none of the defaults added.

    Raises:
        ImproperlyConfigured: If ``MVP_PAYMENTS`` is not a dictionary.
    """
    value = getattr(settings, "MVP_PAYMENTS", {})
    if not isinstance(value, dict):
        raise ImproperlyConfigured(
            "MVP_PAYMENTS must be a dictionary, such as "
            "{'STRIPE_SECRET_KEY': ..., 'STRIPE_WEBHOOK_SECRET': ...}."
        )
    return value


def get(name: str) -> Any:
    """Read one setting, or its default when the project leaves it out.

    Args:
        name: A key of ``DEFAULTS``.

    Returns:
        The project's value for the key, otherwise the default.
    """
    return configured().get(name, DEFAULTS[name])


def is_seconds(value: object) -> bool:
    """Say whether a value is a whole, positive number of seconds.

    Args:
        value: What a project set for one of the ``SECONDS`` keys.

    Returns:
        ``True`` for an integer above zero. A ``bool`` is not one.
    """
    return isinstance(value, int) and not isinstance(value, bool) and value > 0
