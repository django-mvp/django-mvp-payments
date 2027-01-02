"""The system checks that tell a developer which Stripe setting is missing."""

import pytest
from django.core.checks import run_checks

# Django checks every model's fields, and a JSON field asks the database whether it
# can store one.
pytestmark = pytest.mark.django_db

SECRET = "sk_test_a_secret_value_that_must_not_be_printed"
WEBHOOK = "whsec_a_secret_value_that_must_not_be_printed"


LOCMEM = "django.core.cache.backends.locmem.LocMemCache"
DUMMY = "django.core.cache.backends.dummy.DummyCache"


@pytest.fixture(autouse=True)
def shared_cache(settings, tmp_path):
    """Keep entries where every worker could read them, which no check warns about."""
    settings.CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
            "LOCATION": str(tmp_path),
        }
    }


def stripe_findings():
    return [
        finding
        for finding in run_checks()
        if finding.id.startswith("mvp_payments_stripe.")
    ]


class TestSettingsChecks:
    def test_complete_settings_raise_nothing(self, settings):
        settings.MVP_PAYMENTS = {
            "STRIPE_SECRET_KEY": SECRET,
            "STRIPE_WEBHOOK_SECRET": WEBHOOK,
        }

        assert stripe_findings() == []

    @pytest.mark.parametrize(
        ("present", "missing", "error_id"),
        [
            ("STRIPE_WEBHOOK_SECRET", "STRIPE_SECRET_KEY", "mvp_payments_stripe.E001"),
            ("STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET", "mvp_payments_stripe.E002"),
        ],
    )
    def test_each_missing_setting_has_its_own_error_naming_it(
        self, settings, present, missing, error_id
    ):
        settings.MVP_PAYMENTS = {present: SECRET}

        findings = stripe_findings()

        assert [finding.id for finding in findings] == [error_id]
        assert missing in findings[0].msg

    @pytest.mark.parametrize("value", ["", None])
    def test_an_empty_setting_counts_as_missing(self, settings, value):
        settings.MVP_PAYMENTS = {
            "STRIPE_SECRET_KEY": value,
            "STRIPE_WEBHOOK_SECRET": WEBHOOK,
        }

        assert [finding.id for finding in stripe_findings()] == [
            "mvp_payments_stripe.E001"
        ]

    def test_both_missing_raises_both_errors(self, settings):
        settings.MVP_PAYMENTS = {}

        assert sorted(finding.id for finding in stripe_findings()) == [
            "mvp_payments_stripe.E001",
            "mvp_payments_stripe.E002",
        ]

    def test_no_mvp_payments_setting_at_all_raises_both_errors(self, settings):
        del settings.MVP_PAYMENTS

        assert len(stripe_findings()) == 2

    def test_a_message_names_no_configured_value(self, settings):
        settings.MVP_PAYMENTS = {"STRIPE_SECRET_KEY": SECRET}

        text = " ".join(
            f"{finding.msg} {finding.hint}" for finding in stripe_findings()
        )

        assert SECRET not in text
        assert WEBHOOK not in text


class TestCacheCheck:
    def test_a_dummy_default_cache_is_warned_about(self, settings):
        settings.CACHES = {"default": {"BACKEND": DUMMY}}

        findings = stripe_findings()

        assert [finding.id for finding in findings] == ["mvp_payments_stripe.W001"]
        assert "CACHES" in findings[0].msg

    def test_a_local_memory_cache_is_warned_about(self, settings):
        settings.CACHES = {"default": {"BACKEND": LOCMEM}}

        assert [finding.id for finding in stripe_findings()] == [
            "mvp_payments_stripe.W003"
        ]

    def test_a_cache_the_workers_share_is_not_warned_about(self):
        assert stripe_findings() == []


class TestSettingsShape:
    def test_a_setting_that_is_not_a_dictionary_is_an_error_not_a_crash(self, settings):
        settings.MVP_PAYMENTS = "sk_test_oops"

        assert [finding.id for finding in stripe_findings()] == [
            "mvp_payments_stripe.E003"
        ]

    @pytest.mark.parametrize("value", [None, "3600", 0, -5, 1.5, True])
    @pytest.mark.parametrize("name", ["STRIPE_TIMEOUT", "STRIPE_CATALOGUE_TIMEOUT"])
    def test_a_timeout_that_is_not_a_positive_integer_is_an_error(
        self, settings, name, value
    ):
        settings.MVP_PAYMENTS = {
            "STRIPE_SECRET_KEY": SECRET,
            "STRIPE_WEBHOOK_SECRET": WEBHOOK,
            name: value,
        }

        findings = stripe_findings()

        assert [finding.id for finding in findings] == ["mvp_payments_stripe.E004"]
        assert name in findings[0].msg

    def test_a_misspelt_key_is_warned_about_with_the_one_it_resembles(self, settings):
        settings.MVP_PAYMENTS = {
            "STRIPE_SECRET_KEY": SECRET,
            "STRIPE_WEBHOOK_SECRET": WEBHOOK,
            "STRIPE_CATALOG_TIMEOUT": 60,
        }

        findings = stripe_findings()

        assert [finding.id for finding in findings] == ["mvp_payments_stripe.W002"]
        assert "STRIPE_CATALOGUE_TIMEOUT" in findings[0].hint

    def test_the_documented_timeouts_raise_nothing(self, settings):
        settings.MVP_PAYMENTS = {
            "STRIPE_SECRET_KEY": SECRET,
            "STRIPE_WEBHOOK_SECRET": WEBHOOK,
            "STRIPE_TIMEOUT": 30,
            "STRIPE_CATALOGUE_TIMEOUT": 120,
        }

        assert stripe_findings() == []


EMAIL_SETTINGS = [
    "STRIPE_EMAIL_RECEIPT",
    "STRIPE_EMAIL_PAYMENT_FAILED",
    "STRIPE_EMAIL_TRIAL_ENDING",
    "STRIPE_EMAIL_PAYMENT_ACTION_REQUIRED",
]


class TestEmailSettings:
    @pytest.mark.parametrize("name", EMAIL_SETTINGS)
    def test_an_email_is_off_until_the_project_turns_it_on(self, settings, name):
        from mvp_payments.stripe import conf

        settings.MVP_PAYMENTS = {}

        assert conf.get(name) is False

    @pytest.mark.parametrize("value", [None, "yes", 1, 0, "on"])
    @pytest.mark.parametrize("name", EMAIL_SETTINGS)
    def test_an_email_setting_that_is_not_a_bool_is_an_error(
        self, settings, name, value
    ):
        settings.MVP_PAYMENTS = {
            "STRIPE_SECRET_KEY": SECRET,
            "STRIPE_WEBHOOK_SECRET": WEBHOOK,
            name: value,
        }

        findings = stripe_findings()

        assert [finding.id for finding in findings] == ["mvp_payments_stripe.E005"]
        assert name in findings[0].msg
        assert str(value) not in findings[0].msg

    @pytest.mark.parametrize("value", [True, False])
    def test_the_three_email_settings_raise_nothing_when_true_or_false(
        self, settings, value
    ):
        settings.MVP_PAYMENTS = {
            "STRIPE_SECRET_KEY": SECRET,
            "STRIPE_WEBHOOK_SECRET": WEBHOOK,
            **dict.fromkeys(EMAIL_SETTINGS, value),
        }

        assert stripe_findings() == []
