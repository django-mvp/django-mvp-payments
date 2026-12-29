"""The Stripe app's configuration."""

import sys

import pytest
from django.core.exceptions import ImproperlyConfigured

from mvp_payments.stripe.apps import StripeConfig


class TestMissingStripePackage:
    def test_the_error_names_the_extra_that_brings_it(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "stripe", None)
        module = sys.modules["mvp_payments.stripe"]

        with pytest.raises(
            ImproperlyConfigured, match=r"django-mvp-payments\[stripe-lite\]"
        ):
            StripeConfig("mvp_payments.stripe", module)
