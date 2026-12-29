"""The Stripe app's configuration."""

import sys

import pytest
from django.apps import apps
from django.core.exceptions import ImproperlyConfigured

from mvp_payments.stripe.apps import StripeConfig


class TestStripeConfig:
    def test_the_app_is_installed_under_its_own_label(self):
        config = apps.get_app_config("mvp_payments_stripe")

        assert config.name == "mvp_payments.stripe"

    def test_primary_keys_are_big_integers(self):
        config = apps.get_app_config("mvp_payments_stripe")

        assert config.default_auto_field == "django.db.models.BigAutoField"


class TestMissingStripePackage:
    def test_the_error_names_the_extra_that_brings_it(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "stripe", None)
        module = sys.modules["mvp_payments.stripe"]

        with pytest.raises(
            ImproperlyConfigured, match=r"django-mvp-payments\[stripe-lite\]"
        ):
            StripeConfig("mvp_payments.stripe", module)
