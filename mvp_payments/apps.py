"""The application configuration."""

from django.apps import AppConfig
from django.core.checks import Tags, register
from django.utils.translation import gettext_lazy as _


class MvpPaymentsConfig(AppConfig):
    """Configure the payments application."""

    name = "mvp_payments"
    label = "mvp_payments"
    verbose_name = _("Payments")

    def ready(self) -> None:
        """Register the system checks and each installed backend's navigation group."""
        from . import checks
        from .namespaces import available_contributions

        register(checks.check_app_order, "mvp_payments")
        register(checks.check_urls_are_mounted, "mvp_payments", Tags.urls)

        for contribution in available_contributions():
            contribution.register()
