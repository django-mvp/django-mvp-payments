"""The Stripe app's configuration."""

from importlib.util import find_spec
from types import ModuleType

from django.apps import AppConfig
from django.core.checks import Tags, register
from django.core.exceptions import ImproperlyConfigured
from django.utils.translation import gettext_lazy as _


class StripeConfig(AppConfig):
    """Configure the app that keeps each user's Stripe subscription in the database.

    Args:
        app_name: The app's dotted name.
        app_module: The app's module.

    Attributes:
        default_auto_field: The primary key type of the app's models.
        name: The app's dotted name.
        label: The app's label, which its tables are prefixed with.
        verbose_name: The name the admin shows.

    Raises:
        ImproperlyConfigured: If the ``stripe`` package is not installed, which the
            ``stripe-lite`` extra brings.
    """

    default_auto_field = "django.db.models.BigAutoField"
    name = "mvp_payments.stripe"
    label = "mvp_payments_stripe"
    verbose_name = _("Stripe")

    @property
    def catalogue(self):
        """The plans on offer, which the interface reaches without importing this app.

        Returns:
            The ``Catalogue`` class.
        """
        from .catalogue import Catalogue

        return Catalogue

    def __init__(self, app_name: str, app_module: ModuleType | None) -> None:
        if find_spec("stripe") is None:
            raise ImproperlyConfigured(
                "mvp_payments.stripe needs Stripe's Python package. "
                "Install it with the extra: pip install "
                "'django-mvp-payments[stripe-lite]'."
            )
        super().__init__(app_name, app_module)

    def ready(self) -> None:
        """Register the system checks and connect the receiver that sends the emails."""
        from . import checks, emails
        from .signals import stripe_event_received

        stripe_event_received.connect(
            emails.send_for_event, dispatch_uid="mvp_payments_stripe.send_for_event"
        )
        register(checks.check_settings, "mvp_payments_stripe")
        register(checks.check_cache, "mvp_payments_stripe", Tags.caches)
