"""App configuration for the demo project."""

from typing import Any

from django.apps import AppConfig, apps
from django.db.models.signals import post_migrate


def name_the_site(sender: AppConfig, **kwargs: Any) -> None:
    """Give the example site this project's name.

    The application shell puts the site's name in every page title and in the
    navbar, and ``django.contrib.sites`` seeds a row reading ``example.com``.
    There is no setting for the name, so it is written once the tables exist.

    Args:
        sender: The application whose migrations just ran.
        **kwargs: The rest of the ``post_migrate`` signal's arguments.
    """
    from django.conf import settings
    from django.contrib.sites.models import Site

    Site.objects.update_or_create(
        pk=settings.SITE_ID,
        defaults={"domain": "localhost:8020", "name": "django-mvp-payments"},
    )


class DemoConfig(AppConfig):
    """Configure the demo application."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "demo"
    verbose_name = "Demo"

    def ready(self):
        """Register the sidebar entries, the site-naming hook and the Stripe receiver."""
        from demo import menus  # noqa: F401
        from demo.receivers import log_failed_payment
        from mvp_payments.stripe.signals import stripe_event_received

        stripe_event_received.connect(
            log_failed_payment, dispatch_uid="demo-log-failed-payment"
        )

        # Django skips post_migrate for an app with no models, so the hook hangs off the
        # sites app, and connecting it before SiteConfig.ready() means example.com is never made.
        post_migrate.connect(name_the_site, sender=apps.get_app_config("sites"))
