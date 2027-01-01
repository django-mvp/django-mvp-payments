"""What the site does with a verified event that one of its emails is written for.

The emails themselves arrive with their own tests. Here a throwaway email, whose
templates exist only for the test, stands in for them, and every event is delivered
through the real webhook.
"""

import logging
from datetime import UTC, datetime

import pytest
from django.core import mail
from django.core.mail.backends.base import BaseEmailBackend
from django.test import override_settings
from mvp.preferences import registry

from mvp_payments.stripe import emails
from mvp_payments.stripe.models import EmailedEvent
from tests.factories import EmailedEventFactory, StripeCustomerFactory, UserFactory
from tests.stripe_fake import event_payload, invoice_payload

pytestmark = pytest.mark.django_db

LOGGER = "mvp_payments.stripe.emails"
# 16:00 UTC on 21 September 2026, which is already the 22nd in Tokyo.
PAID_AT = 1_790_006_400
ADDRESS = "pat.private@example.com"
SECRET_TEXT = "text that must not reach a log"


class FailingBackend(BaseEmailBackend):
    """A mail backend that cannot send, and says whom it was sending to."""

    def send_messages(self, email_messages):
        raise OSError(f"could not reach the server for {ADDRESS}")


class ProbeEmail(emails.BillingEmail):
    """An email with templates of its own, for a test to send."""

    event_type = "invoice.paid"
    setting = "STRIPE_EMAIL_RECEIPT"
    prefix = "probe"
    explode = False

    def context(self, user, data):
        if self.explode:
            raise RuntimeError(f"{ADDRESS} {SECRET_TEXT}")
        return {
            **super().context(user, data),
            "moment": datetime.fromtimestamp(data.status_transitions.paid_at, tz=UTC),
        }


@pytest.fixture(autouse=True)
def probe_email(settings, tmp_path, monkeypatch):
    """Register the throwaway email, turn it on and give it templates."""
    directory = tmp_path / "templates" / "mvp_payments" / "stripe" / "email"
    directory.mkdir(parents=True)
    (directory / "probe_subject.txt").write_text("Paid {{ name }}")
    (directory / "probe_message.txt").write_text("{{ moment|date:'l j. F Y, H:i' }}")
    (directory / "probe_message.html").write_text(
        "<p>{{ moment|date:'l j. F Y, H:i' }}</p>"
    )
    templates = [dict(settings.TEMPLATES[0])]
    templates[0]["DIRS"] = [str(tmp_path / "templates")]
    settings.TEMPLATES = templates
    settings.MVP_PAYMENTS = {
        **settings.MVP_PAYMENTS,
        "STRIPE_EMAIL_RECEIPT": True,
    }
    monkeypatch.setitem(emails.EMAILS, "invoice.paid", ProbeEmail)
    monkeypatch.setattr(ProbeEmail, "explode", False)
    return ProbeEmail


@pytest.fixture
def post(deliver, django_capture_on_commit_callbacks):
    def deliver_and_commit(payload):
        with django_capture_on_commit_callbacks(execute=True):
            return deliver(payload)

    return deliver_and_commit


@pytest.fixture
def person():
    user = UserFactory(email=ADDRESS, first_name="Pat")
    StripeCustomerFactory(user=user, stripe_id="cus_1")
    return user


def paid(stripe_id="evt_1", customer="cus_1"):
    return event_payload(
        "invoice.paid",
        invoice_payload("in_1", customer, paid_at=PAID_AT),
        stripe_id=stripe_id,
    )


def emails_log_errors(caplog):
    return [
        record
        for record in caplog.records
        if record.name == LOGGER and record.levelno >= logging.ERROR
    ]


class TestWhenNothingIsSent:
    def test_an_email_whose_setting_is_off_sends_nothing(
        self, post, person, settings, caplog
    ):
        settings.MVP_PAYMENTS = {**settings.MVP_PAYMENTS, "STRIPE_EMAIL_RECEIPT": False}

        response = post(paid())

        assert response.status_code == 200
        assert mail.outbox == []
        assert not EmailedEvent.objects.exists()
        assert emails_log_errors(caplog) == []

    def test_an_event_no_email_is_written_for_sends_nothing(self, post, person, caplog):
        response = post(
            event_payload(
                "invoice.created",
                {"id": "in_1", "object": "invoice", "customer": "cus_1"},
            )
        )

        assert response.status_code == 200
        assert mail.outbox == []
        assert emails_log_errors(caplog) == []

    def test_a_customer_the_site_does_not_keep_sends_nothing(self, post, caplog):
        response = post(paid(customer="cus_unknown"))

        assert response.status_code == 200
        assert mail.outbox == []
        assert not EmailedEvent.objects.exists()
        assert emails_log_errors(caplog) == []

    @pytest.mark.parametrize("address", ["", None])
    def test_an_account_with_no_address_sends_nothing(
        self, post, person, address, caplog
    ):
        person.email = address or ""
        person.save()

        response = post(paid())

        assert response.status_code == 200
        assert mail.outbox == []
        assert emails_log_errors(caplog) == []

    def test_an_inactive_account_sends_nothing(self, post, person, caplog):
        person.is_active = False
        person.save()

        response = post(paid())

        assert response.status_code == 200
        assert mail.outbox == []
        assert emails_log_errors(caplog) == []


class TestSendingOnce:
    def test_a_verified_event_sends_one_email_to_the_account_address(
        self, post, person
    ):
        response = post(paid())

        assert response.status_code == 200
        (message,) = mail.outbox
        assert message.to == [ADDRESS]
        assert message.subject == "Paid Pat"
        assert message.alternatives[0][1] == "text/html"

    def test_the_same_event_delivered_twice_sends_one_email(self, post, person):
        post(paid())
        post(paid())

        assert len(mail.outbox) == 1

    def test_an_event_another_delivery_is_already_sending_sends_nothing(
        self, post, person, caplog
    ):
        EmailedEventFactory(event_id="evt_1")

        post(paid())

        assert mail.outbox == []
        assert emails_log_errors(caplog) == []

    def test_a_different_event_of_the_same_kind_sends_its_own_email(self, post, person):
        post(paid("evt_1"))
        post(paid("evt_2"))

        assert len(mail.outbox) == 2


class TestWhenTheSendFails:
    @pytest.fixture
    def failing(self, monkeypatch):
        monkeypatch.setattr(ProbeEmail, "explode", True)

    def test_the_webhook_still_answers_and_the_claim_is_released(
        self, post, person, failing
    ):
        response = post(paid())

        assert response.status_code == 200
        assert mail.outbox == []
        assert not EmailedEvent.objects.exists()

    def test_the_log_names_the_event_and_the_exception_class_only(
        self, post, person, failing, caplog
    ):
        post(paid())

        (record,) = emails_log_errors(caplog)
        message = record.getMessage()
        assert "evt_1" in message
        assert "invoice.paid" in message
        assert "RuntimeError" in message
        assert ADDRESS not in message
        assert SECRET_TEXT not in message
        assert record.exc_info is None

    def test_a_repeat_delivery_after_a_failure_sends_the_email(
        self, post, person, monkeypatch
    ):
        monkeypatch.setattr(ProbeEmail, "explode", True)
        post(paid())
        monkeypatch.setattr(ProbeEmail, "explode", False)

        post(paid())

        assert len(mail.outbox) == 1

    def test_a_mail_backend_that_fails_is_handled_the_same_way(
        self, post, person, caplog
    ):
        with override_settings(EMAIL_BACKEND=f"{__name__}.FailingBackend"):
            response = post(paid())

        assert response.status_code == 200
        assert not EmailedEvent.objects.exists()
        (record,) = emails_log_errors(caplog)
        assert ADDRESS not in record.getMessage()


class TestLanguageAndTimeZone:
    def write(self, user, **locale):
        registry.get_preferences(user).change("locale", **locale)
        user.save()

    def test_a_person_in_german_in_tokyo_gets_the_tokyo_day_in_german(
        self, post, person, settings
    ):
        settings.LANGUAGES = [("en", "English"), ("de", "Deutsch")]
        self.write(person, language="de", timezone="Asia/Tokyo")

        post(paid())

        (message,) = mail.outbox
        assert "Dienstag 22. September 2026, 01:00" in message.body
        assert "Dienstag 22. September 2026, 01:00" in message.alternatives[0][0]

    def test_a_person_on_automatic_gets_the_projects_language(
        self, post, person, settings
    ):
        settings.LANGUAGES = [("en", "English"), ("de", "Deutsch")]
        settings.LANGUAGE_CODE = "de"
        self.write(person, language="", timezone="UTC")

        post(paid())

        (message,) = mail.outbox
        assert "Montag 21. September 2026, 16:00" in message.body

    def test_a_project_with_one_language_still_sends(self, post, person, settings):
        settings.LANGUAGES = [("en", "English")]
        assert "language" not in registry.get_preferences(person)["locale"]

        post(paid())

        (message,) = mail.outbox
        assert "Monday 21. September 2026, 11:00" in message.body

    def test_the_active_language_and_zone_are_restored_afterwards(
        self, post, person, settings
    ):
        from django.utils import timezone, translation

        settings.LANGUAGES = [("en", "English"), ("de", "Deutsch")]
        self.write(person, language="de", timezone="Asia/Tokyo")
        before = (translation.get_language(), timezone.get_current_timezone_name())

        post(paid())

        assert (
            translation.get_language(),
            timezone.get_current_timezone_name(),
        ) == before
