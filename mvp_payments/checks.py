"""System checks for an install that is slightly wrong, so it says what to change."""

from __future__ import annotations

from typing import Any

from django.apps import apps
from django.core import checks
from django.core.checks import CheckMessage, Error
from django.urls import NoReverseMatch, reverse
from django.utils.translation import gettext as _


def check_app_order(app_configs: Any, **kwargs: Any) -> list[CheckMessage]:
    """Warn when django-mvp is installed before this package.

    The overview card reaches the Account Center through a template that has the same
    name as django-mvp's own, and Django finds the first of them in ``INSTALLED_APPS``
    order. With ``mvp`` first, the card is never drawn and nothing says why.

    Args:
        app_configs: The app configs being checked, ignored.
        **kwargs: The rest of the check framework's arguments.

    Returns:
        One warning when ``mvp`` comes before ``mvp_payments``.
    """
    names = [config.name for config in apps.get_app_configs()]
    if "mvp" not in names or names.index("mvp") < names.index("mvp_payments"):
        return [
            checks.Warning(
                _(
                    "'mvp' comes before 'mvp_payments' in INSTALLED_APPS, so the "
                    "payments "
                    "card is missing from the Account Center overview."
                ),
                hint=_("Move 'mvp_payments' above 'mvp' in INSTALLED_APPS."),
                id="mvp_payments.W001",
            )
        ]
    return []


def check_urls_are_mounted(app_configs: Any, **kwargs: Any) -> list[CheckMessage]:
    """Report a Stripe app whose pages are not mounted, which the plans page needs.

    Args:
        app_configs: The app configs being checked, ignored.
        **kwargs: The rest of the check framework's arguments.

    Returns:
        One error when the Stripe app is installed and the checkout address does not
        reverse, which is the case until the project includes ``mvp_payments.urls``.
    """
    if not apps.is_installed("mvp_payments.stripe"):
        return []
    # Imported here: the application config registers this module while the
    # package's own modules are still importing one another.
    from .contributions import APP_NAMESPACE

    try:
        reverse(f"{APP_NAMESPACE}:stripe-checkout")
    except NoReverseMatch:
        return [
            Error(
                _(
                    "'%(name)s:stripe-checkout' does not reverse, so the plans page "
                    "cannot send anyone to checkout."
                )
                % {"name": APP_NAMESPACE},
                hint=_(
                    "Include 'mvp_payments.urls' in the project's URL configuration, "
                    "as "
                    "well as 'mvp_payments.plans_urls'."
                ),
                id="mvp_payments.E001",
            )
        ]
    return []
