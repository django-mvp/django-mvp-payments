"""The checks that tell a developer an install is slightly wrong."""

import pytest
from django.core.checks import run_checks
from django.urls import NoReverseMatch, reverse

from mvp_payments.checks import check_app_order, check_urls_are_mounted

pytestmark = pytest.mark.django_db


def findings(prefix):
    return [finding for finding in run_checks() if finding.id.startswith(prefix)]


class TestAppOrder:
    def test_the_demos_order_raises_nothing(self):
        assert findings("mvp_payments.W") == []

    def test_mvp_before_mvp_payments_is_warned_about(self, settings):
        apps_in_order = [
            name for name in settings.INSTALLED_APPS if name != "mvp_payments"
        ]
        apps_in_order.insert(apps_in_order.index("mvp") + 1, "mvp_payments")
        settings.INSTALLED_APPS = apps_in_order

        found = check_app_order(None)

        assert [finding.id for finding in found] == ["mvp_payments.W001"]
        assert "mvp_payments" in found[0].hint

    def test_a_project_without_mvp_has_no_order_to_get_wrong(self, settings):
        settings.INSTALLED_APPS = [
            name for name in settings.INSTALLED_APPS if name != "mvp"
        ]

        assert check_app_order(None) == []


@pytest.mark.urls("tests.urls_without_payments")
class TestUrlsAreMounted:
    def test_the_stripe_app_without_the_main_include_is_an_error(self):
        with pytest.raises(NoReverseMatch):
            reverse("payments:stripe-checkout")

        assert [finding.id for finding in check_urls_are_mounted(None)] == [
            "mvp_payments.E001"
        ]


class TestUrlsAreMountedByTheDemo:
    def test_the_demos_urls_raise_nothing(self):
        assert check_urls_are_mounted(None) == []
