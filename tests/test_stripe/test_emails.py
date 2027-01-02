"""What the site does with a verified event that one of its emails is written for.

A throwaway email, whose templates exist only for the test, stands in for the real ones
while the receiver is tested, and every event is delivered through the real webhook. The
receipt is tested after them, with Stripe answered by a fake.
"""

import logging
import re
from datetime import UTC, datetime

import pytest
from django.conf import settings
from django.contrib.sites.models import Site
from django.core import mail
from django.core.mail.backends.base import BaseEmailBackend
from django.test import override_settings
from django.urls import reverse
from django.utils import formats, timezone, translation
from mvp.preferences import registry

from mvp_payments.money import Money
from mvp_payments.stripe import emails
from mvp_payments.stripe.models import EmailedEvent, from_epoch
from tests.factories import (
    EmailedEventFactory,
    StripeCustomerFactory,
    StripeSubscriptionFactory,
    UserFactory,
)
from tests.stripe_fake import (
    card_charge_payload,
    customer_payload,
    declined_intent_payload,
    event_payload,
    invoice_line_payload,
    invoice_payload,
    invoice_payment_payload,
    price_payload,
    product_payload,
    subscription_payload,
)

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

    def test_an_account_with_no_address_sends_nothing(self, post, person, caplog):
        person.email = ""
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


@pytest.fixture
def stripe(stripe_fake):
    stripe_fake.respond("GET", "/v1/products/prod_1", product_payload("prod_1", "Team"))
    return stripe_fake


class ReceiptCase:
    """Tests of the real receipt, which replace the throwaway email."""

    @pytest.fixture(autouse=True)
    def probe_email(self, settings):
        settings.MVP_PAYMENTS = {**settings.MVP_PAYMENTS, "STRIPE_EMAIL_RECEIPT": True}


def stripe_has(stripe, invoice, pages=None, payments=None):
    """Let the fake answer for an invoice, the pages of its lines and its payments."""
    stripe.respond("GET", f"/v1/invoices/{invoice['id']}", invoice)
    stripe.respond_with_pages(
        f"/v1/invoices/{invoice['id']}/lines",
        pages if pages is not None else [invoice["lines"]["data"]],
    )
    stripe.respond_with_list("/v1/invoice_payments", payments or [])


def paid_invoice(invoice, stripe_id="evt_1"):
    return event_payload("invoice.paid", invoice, stripe_id=stripe_id)


def sent_receipt():
    (message,) = mail.outbox
    return message, message.alternatives[0][0]


def as_the_person_reads_it(user, epoch):
    """A moment as the email formats it: the person's language and time zone."""
    locale = registry.get_preferences(user)["locale"]
    language = locale.get("language") or settings.LANGUAGE_CODE
    with translation.override(language), timezone.override(locale["timezone"]):
        return formats.date_format(timezone.localtime(from_epoch(epoch)), "DATE_FORMAT")


class TestTheReceipt(ReceiptCase):
    def test_it_goes_to_the_account_and_states_what_stripe_states(
        self, post, person, stripe
    ):
        StripeSubscriptionFactory(
            customer=person.stripe_customer, stripe_id="sub_1", product_name="Team plan"
        )
        invoice = invoice_payload("in_1", "cus_1", number="INV-0042")
        stripe_has(stripe, invoice)

        response = post(paid_invoice(invoice))

        assert response.status_code == 200
        message, html = sent_receipt()
        assert message.to == [ADDRESS]
        for text in (message.subject, message.body, html):
            assert "Team plan" in text
        for text in (message.body, html):
            assert "INV-0042" in text
            assert str(Money(2000, "usd")) in text
            assert "https://invoice.stripe.com/i/in_1" in text
            assert "https://pay.stripe.com/invoice/in_1/pdf" in text
        assert "Pat" in message.body

    def test_it_states_the_day_it_was_paid_and_the_period_each_line_covers(
        self, post, person, stripe
    ):
        start, end = 1_788_000_000, 1_790_600_000
        line = invoice_line_payload("il_1", 2000, period_start=start, period_end=end)
        invoice = invoice_payload("in_1", "cus_1", paid_at=PAID_AT, lines=[line])
        stripe_has(stripe, invoice)

        post(paid_invoice(invoice))

        message, html = sent_receipt()
        paid_on = as_the_person_reads_it(person, PAID_AT)
        period = (
            f"{as_the_person_reads_it(person, start)} \u2013 "
            f"{as_the_person_reads_it(person, end)}"
        )
        assert paid_on not in period
        for text in (message.body, html):
            assert f"{paid_on}" in text
            assert period in text
        assert f"Paid on: {paid_on}" in message.body

    def test_it_states_the_subtotal_with_no_discount_or_tax(self, post, person, stripe):
        lines = [
            invoice_line_payload("il_1", 1200),
            invoice_line_payload("il_2", 1300),
        ]
        invoice = invoice_payload(
            "in_1", "cus_1", amount_paid=2500, subtotal=2500, total=2500, lines=lines
        )
        stripe_has(stripe, invoice)

        post(paid_invoice(invoice))

        message, html = sent_receipt()
        assert f"Subtotal: {Money(2500, 'usd')}" in message.body
        assert re.search(
            rf"Subtotal.*?{re.escape(str(Money(2500, 'usd')))}", html, re.DOTALL
        )

    def test_the_plan_falls_back_to_the_product_stripe_names(
        self, post, person, stripe
    ):
        invoice = invoice_payload("in_1", "cus_1")
        stripe_has(stripe, invoice)

        post(paid_invoice(invoice))

        message, _ = sent_receipt()
        assert "Team" in message.subject

    def test_without_a_pdf_there_is_no_pdf_link(self, post, person, stripe):
        invoice = {**invoice_payload("in_1", "cus_1"), "invoice_pdf": None}
        stripe_has(stripe, invoice)

        post(paid_invoice(invoice))

        message, html = sent_receipt()
        assert "/pdf" not in message.body
        assert "/pdf" not in html
        assert "https://invoice.stripe.com/i/in_1" in message.body

    def test_without_a_first_name_there_is_no_greeting(self, post, person, stripe):
        person.first_name = ""
        person.save()
        invoice = invoice_payload("in_1", "cus_1")
        stripe_has(stripe, invoice)

        post(paid_invoice(invoice))

        message, _ = sent_receipt()
        assert "Hi " not in message.body
        assert str(Money(2000, "usd")) in message.body

    def test_a_zero_decimal_currency_is_stated_as_stripe_states_it(
        self, post, person, stripe
    ):
        invoice = invoice_payload(
            "in_1",
            "cus_1",
            currency="jpy",
            amount_paid=2000,
            subtotal=2000,
            total=2000,
        )
        stripe_has(stripe, invoice)

        post(paid_invoice(invoice))

        message, _ = sent_receipt()
        assert str(Money(2000, "jpy")) in message.body
        assert str(Money(2000, "usd")) not in message.body


class TestTheCardOnTheReceipt(ReceiptCase):
    def test_it_names_the_brand_and_last_four_digits_of_the_card_charged(
        self, post, person, stripe
    ):
        invoice = invoice_payload("in_1", "cus_1")
        charge = card_charge_payload("ch_1", brand="visa", last4="4242")
        intent = {"id": "pi_1", "object": "payment_intent", "latest_charge": charge}
        stripe_has(
            stripe,
            invoice,
            payments=[
                invoice_payment_payload("inpay_1", "in_1", payment_intent=intent)
            ],
        )

        post(paid_invoice(invoice))

        message, html = sent_receipt()
        assert "Paid with: Visa ending 4242" in message.body
        assert "Visa ending 4242" in html
        (asked,) = [
            params
            for method, path, params in stripe.requests
            if path == "/v1/invoice_payments"
        ]
        assert asked["invoice"] == ["in_1"]

    def test_a_charge_with_no_payment_intent_names_its_card_too(
        self, post, person, stripe
    ):
        invoice = invoice_payload("in_1", "cus_1")
        charge = card_charge_payload("ch_1", brand="mastercard", last4="4444")
        stripe_has(
            stripe,
            invoice,
            payments=[invoice_payment_payload("inpay_1", "in_1", charge=charge)],
        )

        post(paid_invoice(invoice))

        message, html = sent_receipt()
        for text in (message.body, html):
            assert "Mastercard ending 4444" in text

    def test_a_brand_it_does_not_know_is_named_by_the_digits_alone(
        self, post, person, stripe
    ):
        invoice = invoice_payload("in_1", "cus_1")
        charge = card_charge_payload("ch_1", brand="somecard", last4="1881")
        stripe_has(
            stripe,
            invoice,
            payments=[invoice_payment_payload("inpay_1", "in_1", charge=charge)],
        )

        post(paid_invoice(invoice))

        message, html = sent_receipt()
        for text in (message.body, html):
            assert "Card ending 1881" in text
            assert "somecard" not in text

    @pytest.mark.parametrize(
        "payments",
        [
            [],
            [
                invoice_payment_payload(
                    "inpay_1",
                    "in_1",
                    charge=card_charge_payload("ch_1", method_type="sepa_debit"),
                )
            ],
            [
                invoice_payment_payload(
                    "inpay_1",
                    "in_1",
                    charge=card_charge_payload("ch_1", last4="0002", status="failed"),
                )
            ],
        ],
        ids=["no payment", "not a card", "a failed charge"],
    )
    def test_without_a_card_charged_no_card_is_named(
        self, post, person, stripe, payments
    ):
        invoice = invoice_payload("in_1", "cus_1")
        stripe_has(stripe, invoice, payments=payments)

        post(paid_invoice(invoice))

        message, html = sent_receipt()
        for text in (message.body, html):
            assert "Paid with" not in text
            assert "ending" not in text

    def test_a_failure_to_read_the_payments_sends_the_receipt_without_the_card(
        self, post, person, stripe, caplog
    ):
        """A restricted key may not read invoice payments; the card is a detail."""
        invoice = invoice_payload("in_1", "cus_1")
        stripe_has(stripe, invoice)
        stripe.respond_with_error(
            "GET", "/v1/invoice_payments", code="permission_denied", status=403
        )

        post(paid_invoice(invoice))

        message, _ = sent_receipt()
        assert "Paid with" not in message.body
        assert "in_1" in caplog.text
        assert "canned permission_denied" not in caplog.text


class TestTheLines(ReceiptCase):
    def test_every_page_of_lines_is_stated(self, post, person, stripe):
        first = [invoice_line_payload(f"il_{n}", 100) for n in range(3)]
        second = [invoice_line_payload("il_last", 777)]
        invoice = invoice_payload(
            "in_1",
            "cus_1",
            amount_paid=1077,
            subtotal=1077,
            total=1077,
            lines=first,
            has_more_lines=True,
        )
        stripe_has(stripe, invoice, pages=[first, second])

        post(paid_invoice(invoice))

        message, html = sent_receipt()
        assert str(Money(777, "usd")) in message.body
        assert str(Money(777, "usd")) in html
        assert message.body.count(str(Money(100, "usd"))) == 3

    def test_credit_remaining_time_and_seats_are_each_labelled_and_stated(
        self, post, person, stripe
    ):
        lines = [
            invoice_line_payload("il_1", -500, proration=True),
            invoice_line_payload("il_2", 1500, proration=True),
            invoice_line_payload("il_3", 5000, quantity=5),
        ]
        invoice = invoice_payload(
            "in_1",
            "cus_1",
            amount_paid=6000,
            subtotal=6000,
            total=6000,
            lines=lines,
        )
        stripe_has(stripe, invoice)

        post(paid_invoice(invoice))

        message, _ = sent_receipt()
        body = message.body
        assert str(Money(-500, "usd")) in body
        assert str(Money(1500, "usd")) in body
        assert str(Money(5000, "usd")) in body
        assert "\u00d7 5" in body
        labels = [
            line.split(" (")[0] for line in body.splitlines() if " \u2013 " in line
        ]
        assert len(labels) == len(set(labels)) == 3

    def test_a_discount_and_a_tax_are_stated_under_the_subtotal(
        self, post, person, stripe
    ):
        stripe.respond(
            "GET",
            "/v1/tax_rates/txr_1",
            {"id": "txr_1", "object": "tax_rate", "display_name": "VAT"},
        )
        invoice = invoice_payload(
            "in_1",
            "cus_1",
            amount_paid=2160,
            subtotal=2400,
            total=2160,
            total_discount_amounts=[{"amount": 400, "discount": "di_1"}],
            total_taxes=[
                {
                    "amount": 160,
                    "tax_behavior": "exclusive",
                    "tax_rate_details": {"tax_rate": "txr_1"},
                }
            ],
        )
        stripe_has(stripe, invoice)

        post(paid_invoice(invoice))

        message, _ = sent_receipt()
        body = message.body
        assert str(Money(2400, "usd")) in body
        assert str(Money(-400, "usd")) in body
        assert "VAT" in body
        assert str(Money(160, "usd")) in body
        assert str(Money(2160, "usd")) in body

    @pytest.mark.parametrize(
        ("behavior", "label"),
        [("inclusive", "Includes VAT"), ("exclusive", "VAT")],
    )
    def test_a_tax_is_labelled_by_whether_the_subtotal_already_holds_it(
        self, post, person, stripe, behavior, label
    ):
        stripe.respond(
            "GET",
            "/v1/tax_rates/txr_1",
            {"id": "txr_1", "object": "tax_rate", "display_name": "VAT"},
        )
        invoice = invoice_payload(
            "in_1",
            "cus_1",
            amount_paid=2000,
            subtotal=2000,
            total=2000,
            total_taxes=[
                {
                    "amount": 320,
                    "tax_behavior": behavior,
                    "tax_rate_details": {"tax_rate": "txr_1"},
                }
            ],
        )
        stripe_has(stripe, invoice)

        post(paid_invoice(invoice))

        message, html = sent_receipt()
        row = f"{label}: {Money(320, 'usd')}"
        assert row in message.body
        assert ("Includes VAT" in html) is (behavior == "inclusive")
        assert ("Includes VAT" in message.body) is (behavior == "inclusive")
        assert str(Money(2000, "usd")) in message.body

    def test_a_starting_balance_shows_stripes_total_beside_the_amount_paid(
        self, post, person, stripe
    ):
        invoice = invoice_payload(
            "in_1",
            "cus_1",
            amount_paid=1200,
            subtotal=2000,
            total=2000,
            starting_balance=-800,
        )
        stripe_has(stripe, invoice)

        post(paid_invoice(invoice))

        message, html = sent_receipt()
        for text in (message.body, html):
            assert str(Money(1200, "usd")) in text
            assert str(Money(2000, "usd")) in text


class TestWhenNoReceiptIsSent(ReceiptCase):
    @pytest.mark.parametrize(
        "changes",
        [
            {"amount_paid": 0, "total": 0, "subtotal": 0, "amount_due": 0},
            {"subscription": None},
        ],
        ids=["an invoice of nothing", "an invoice for no subscription"],
    )
    def test_no_receipt(self, post, person, stripe, caplog, changes):
        invoice = invoice_payload("in_1", "cus_1", **changes)
        stripe_has(stripe, invoice)

        response = post(paid_invoice(invoice))

        assert response.status_code == 200
        assert mail.outbox == []
        assert emails_log_errors(caplog) == []

    def test_the_same_event_twice_sends_one_receipt(self, post, person, stripe):
        invoice = invoice_payload("in_1", "cus_1")
        stripe_has(stripe, invoice)

        post(paid_invoice(invoice))
        post(paid_invoice(invoice))

        assert len(mail.outbox) == 1

    def test_a_stripe_error_sends_nothing_and_a_repeat_delivery_sends_it(
        self, post, person, stripe, caplog
    ):
        invoice = invoice_payload("in_1", "cus_1")
        stripe.become_unreachable("GET", "/v1/invoices/in_1")

        response = post(paid_invoice(invoice))

        assert response.status_code == 200
        assert mail.outbox == []
        assert len(emails_log_errors(caplog)) == 1
        stripe_has(stripe, invoice)

        post(paid_invoice(invoice))

        assert len(mail.outbox) == 1


NEXT_ATTEMPT = 1_790_300_000  # 1 October 2026
NEXT_ATTEMPT_YEAR = "2026"


class FailedPaymentCase:
    """Tests of the real failed-payment email, which replace the throwaway email."""

    @pytest.fixture(autouse=True)
    def probe_email(self, settings):
        settings.MVP_PAYMENTS = {
            **settings.MVP_PAYMENTS,
            "STRIPE_EMAIL_PAYMENT_FAILED": True,
        }


def open_invoice(stripe_id="in_1", **changes):
    return invoice_payload(
        stripe_id,
        "cus_1",
        **{
            "status": "open",
            "amount_paid": 0,
            "amount_due": 2000,
            "paid_at": None,
            "next_payment_attempt": NEXT_ATTEMPT,
            **changes,
        },
    )


def failed_invoice(invoice, stripe_id="evt_1"):
    return event_payload("invoice.payment_failed", invoice, stripe_id=stripe_id)


def links_in(text):
    """Every address in the text, in the order it appears."""
    return re.findall(r"https?://[^\s\"'<>]+", text)


def subscriptions_address():
    domain = Site.objects.get_current().domain
    return f"//{domain}{reverse('payments:stripe-subscription')}"


def the_two_links(text):
    """The subscriptions page and the hosted invoice, in the order they appear."""
    return [
        address
        for address in links_in(text)
        if subscriptions_address() in address or "invoice.stripe.com" in address
    ][:2]


class TestTheFailedPaymentEmail(FailedPaymentCase):
    def test_it_names_the_plan_and_the_amount_due_and_says_when_stripe_tries_again(
        self, post, person, stripe
    ):
        StripeSubscriptionFactory(
            customer=person.stripe_customer, stripe_id="sub_1", product_name="Team plan"
        )
        invoice = open_invoice(number="INV-0042")
        stripe_has(stripe, invoice)

        response = post(failed_invoice(invoice))

        assert response.status_code == 200
        message, html = sent_receipt()
        assert message.to == [ADDRESS]
        for text in (message.subject, message.body, html):
            assert "Team plan" in text
        for text in (message.body, html):
            assert str(Money(2000, "usd")) in text
            assert "INV-0042" in text
            assert as_the_person_reads_it(person, NEXT_ATTEMPT) in text
        assert "Pat" in message.body

    def test_with_a_next_attempt_the_subscriptions_page_comes_before_the_invoice(
        self, post, person, stripe
    ):
        invoice = open_invoice()
        stripe_has(stripe, invoice)

        post(failed_invoice(invoice))

        message, html = sent_receipt()
        for text in (message.body, html):
            first, second = the_two_links(text)
            assert subscriptions_address() in first
            assert "https://invoice.stripe.com/i/in_1" in second

    def test_with_no_next_attempt_the_invoice_comes_before_the_subscriptions_page(
        self, post, person, stripe
    ):
        invoice = open_invoice(next_payment_attempt=None)
        stripe_has(stripe, invoice)

        post(failed_invoice(invoice))

        message, html = sent_receipt()
        assert NEXT_ATTEMPT_YEAR not in message.body
        assert NEXT_ATTEMPT_YEAR not in html
        for text in (message.body, html):
            first, second = the_two_links(text)
            assert "https://invoice.stripe.com/i/in_1" in first
            assert subscriptions_address() in second

    def test_the_two_variants_differ_in_their_subject(self, post, person, stripe):
        retry = open_invoice("in_1")
        final = open_invoice("in_2", next_payment_attempt=None)
        stripe_has(stripe, retry)
        stripe_has(stripe, final)

        post(failed_invoice(retry, "evt_1"))
        post(failed_invoice(final, "evt_2"))

        first, second = mail.outbox
        assert first.subject != second.subject

    def test_the_plan_falls_back_to_the_product_stripe_names(
        self, post, person, stripe
    ):
        invoice = open_invoice()
        stripe_has(stripe, invoice)

        post(failed_invoice(invoice))

        message, _ = sent_receipt()
        assert "Team" in message.subject

    def test_the_subscriptions_link_is_the_absolute_address_on_the_current_site(
        self, post, person, stripe
    ):
        Site.objects.filter(pk=Site.objects.get_current().pk).update(
            domain="billing.example.com"
        )
        Site.objects.clear_cache()
        invoice = open_invoice()
        stripe_has(stripe, invoice)

        post(failed_invoice(invoice))

        message, html = sent_receipt()
        expected = f"//billing.example.com{reverse('payments:stripe-subscription')}"
        assert expected in message.body
        assert expected in html

    def test_without_a_first_name_there_is_no_greeting(self, post, person, stripe):
        person.first_name = ""
        person.save()
        invoice = open_invoice()
        stripe_has(stripe, invoice)

        post(failed_invoice(invoice))

        message, _ = sent_receipt()
        assert "Hi " not in message.body
        assert str(Money(2000, "usd")) in message.body


THE_PLAIN_FIRST_LINE = (
    f"Hi Pat, we couldn't take your payment of {Money(2000, 'usd')} for Team."
)


def declined(decline_code=None, code="card_declined"):
    """The invoice's one payment, declined for the reason given."""
    intent = declined_intent_payload("pi_1", code=code, decline_code=decline_code)
    return [
        invoice_payment_payload("inpay_1", "in_1", payment_intent=intent, status="open")
    ]


class TestTheDeclineReason(FailedPaymentCase):
    @pytest.mark.parametrize(
        ("decline_code", "code", "words"),
        [
            (
                "insufficient_funds",
                "card_declined",
                "Your card didn't have enough funds.",
            ),
            (None, "expired_card", "Your card has expired."),
            ("expired_card", "expired_card", "Your card has expired."),
        ],
        ids=["a decline code", "an error code alone", "both"],
    )
    def test_a_reason_a_cardholder_may_be_told_is_given(
        self, post, person, stripe, decline_code, code, words
    ):
        invoice = open_invoice()
        stripe_has(stripe, invoice, payments=declined(decline_code, code))

        post(failed_invoice(invoice))

        message, html = sent_receipt()
        for text in (message.body, html):
            assert words in text

    @pytest.mark.parametrize(
        "decline_code",
        [
            "fraudulent",
            "lost_card",
            "stolen_card",
            "merchant_blacklist",
            "pickup_card",
            "restricted_card",
            "security_violation",
            "generic_decline",
            "do_not_honor",
        ],
    )
    def test_any_other_reason_is_left_out_and_the_email_still_goes(
        self, post, person, stripe, decline_code
    ):
        invoice = open_invoice()
        stripe_has(stripe, invoice, payments=declined(decline_code))

        post(failed_invoice(invoice))

        message, html = sent_receipt()
        assert message.body.split("\n", 1)[0] == THE_PLAIN_FIRST_LINE
        for text in (message.body, html):
            assert decline_code not in text
            assert "Your card" not in text

    def test_with_no_failed_attempt_stated_no_reason_is_given(
        self, post, person, stripe
    ):
        invoice = open_invoice()
        stripe_has(stripe, invoice)

        post(failed_invoice(invoice))

        message, _ = sent_receipt()
        assert message.body.split("\n", 1)[0] == THE_PLAIN_FIRST_LINE


class TestTheUncollectibleInvoice(FailedPaymentCase):
    def test_it_is_emailed_as_the_last_attempt_with_the_invoice_first(
        self, post, person, stripe
    ):
        invoice = open_invoice(status="uncollectible", next_payment_attempt=None)
        stripe_has(stripe, invoice)

        post(failed_invoice(invoice))

        message, html = sent_receipt()
        assert "won't try again" in message.body
        for text in (message.body, html):
            first, second = the_two_links(text)
            assert "https://invoice.stripe.com/i/in_1" in first
            assert subscriptions_address() in second


class TestWhenNoFailedPaymentEmailIsSent(FailedPaymentCase):
    @pytest.mark.parametrize(
        "changes",
        [
            {"status": "paid"},
            {"status": "void"},
            {"status": "draft"},
            {"subscription": None},
        ],
        ids=["paid", "void", "draft", "billing no subscription"],
    )
    def test_nothing_is_sent(self, post, person, stripe, caplog, changes):
        invoice = open_invoice(**changes)
        stripe_has(stripe, invoice)

        response = post(failed_invoice(invoice))

        assert response.status_code == 200
        assert mail.outbox == []
        assert emails_log_errors(caplog) == []

    def test_the_same_event_twice_sends_one_email(self, post, person, stripe):
        invoice = open_invoice()
        stripe_has(stripe, invoice)

        post(failed_invoice(invoice))
        post(failed_invoice(invoice))

        assert len(mail.outbox) == 1

    def test_nothing_is_sent_while_the_setting_is_off(
        self, post, person, stripe, settings
    ):
        settings.MVP_PAYMENTS = {
            **settings.MVP_PAYMENTS,
            "STRIPE_EMAIL_PAYMENT_FAILED": False,
        }
        invoice = open_invoice()
        stripe_has(stripe, invoice)

        post(failed_invoice(invoice))

        assert mail.outbox == []


# 18:00 UTC on 22 September 2026, which is already the 23rd in Tokyo.
TRIAL_END = 1_790_100_000


class TrialCase:
    """Tests of the real trial-ending email, which replace the throwaway email."""

    @pytest.fixture(autouse=True)
    def probe_email(self, settings):
        settings.MVP_PAYMENTS = {
            **settings.MVP_PAYMENTS,
            "STRIPE_EMAIL_TRIAL_ENDING": True,
        }

    @pytest.fixture
    def written(self, monkeypatch):
        """The context of every trial email rendered."""
        contexts = []
        render = emails.TrialEndingEmail.render

        def spy(self, context):
            contexts.append(context)
            return render(self, context)

        monkeypatch.setattr(emails.TrialEndingEmail, "render", spy)
        return contexts


def trialing(**changes):
    return subscription_payload(
        "sub_1",
        "cus_1",
        **{
            "status": "trialing",
            "trial_end": TRIAL_END,
            "default_payment_method": "pm_1",
            **changes,
        },
    )


def trial_will_end(subscription, stripe_id="evt_1"):
    return event_payload(
        "customer.subscription.trial_will_end", subscription, stripe_id=stripe_id
    )


def stripe_holds(stripe, subscription, *, amount_due=2500, currency="usd", **customer):
    """Let the fake answer for the webhook's sync, the email's fetch and the preview."""
    stripe.respond("GET", "/v1/customers/cus_1", customer_payload("cus_1", **customer))
    stripe.respond_with_list("/v1/subscriptions", [subscription])
    stripe.respond("GET", f"/v1/subscriptions/{subscription['id']}", subscription)
    stripe.respond(
        "POST",
        "/v1/invoices/create_preview",
        {
            "id": "upcoming_in_1",
            "object": "invoice",
            "amount_due": amount_due,
            "currency": currency,
        },
    )


def previews(stripe):
    return [
        params
        for method, path, params in stripe.requests
        if path.endswith("/create_preview")
    ]


class TestTheTrialEndingEmail(TrialCase):
    def test_with_a_card_on_file_it_states_the_date_the_plan_and_the_first_payment(
        self, post, person, stripe, written
    ):
        StripeSubscriptionFactory(
            customer=person.stripe_customer,
            stripe_id="sub_1",
            product_name="Team plan",
        )
        stripe_holds(stripe, trialing())

        response = post(trial_will_end(trialing()))

        assert response.status_code == 200
        message, html = sent_receipt()
        assert message.to == [ADDRESS]
        (context,) = written
        assert context["plan"] == "Team"
        assert context["has_payment_method"] is True
        assert context["cancelling"] is False
        assert context["first_payment"] == Money(2500, "usd")
        assert context["frequency"] == "every month"
        assert context["next_plan"] is None
        for text in (message.subject, message.body, html):
            assert "2026" in text
        for text in (message.body, html):
            assert str(Money(2500, "usd")) in text
            assert "every month" in text
        assert previews(stripe) == [{"subscription": ["sub_1"]}]

    def test_the_date_is_the_day_it_is_in_the_persons_time_zone(
        self, post, person, stripe
    ):
        registry.get_preferences(person).change("locale", timezone="Asia/Tokyo")
        person.save()
        stripe_holds(stripe, trialing())

        post(trial_will_end(trialing()))

        message, html = sent_receipt()
        for text in (message.subject, message.body, html):
            assert "23, 2026" in text
            assert "22, 2026" not in text

    @pytest.mark.parametrize(
        ("zone", "date", "time"),
        [
            ("Asia/Tokyo", "23, 2026", "3 a.m."),
            ("America/Los_Angeles", "22, 2026", "11 a.m."),
        ],
    )
    def test_the_time_of_day_is_the_one_in_the_persons_time_zone(
        self, post, person, stripe, written, zone, date, time
    ):
        registry.get_preferences(person).change("locale", timezone=zone)
        person.save()
        stripe_holds(stripe, trialing())

        post(trial_will_end(trialing()))

        assert date in written[0]["trial_date"]
        assert written[0]["trial_time"] == time

    def test_a_time_ending_in_a_full_stop_does_not_double_the_sentence_stop(
        self, post, person, stripe, written
    ):
        registry.get_preferences(person).change("locale", timezone="Asia/Tokyo")
        person.save()
        stripe_holds(stripe, trialing())

        post(trial_will_end(trialing()))

        message, html = sent_receipt()
        assert written[0]["trial_time"].endswith("a.m.")
        for body in (message.body, html):
            assert ".." not in body
            assert written[0]["trial_time"] in body
            assert written[0]["trial_date"] in body

    def test_the_plan_is_the_name_the_site_holds_once_the_event_has_synced_it(
        self, post, person, stripe, written
    ):
        StripeSubscriptionFactory(
            customer=person.stripe_customer,
            stripe_id="sub_1",
            product_name="Old name",
        )
        stripe.respond("GET", "/v1/products/prod_1", product_payload("prod_1", "Team"))
        stripe_holds(stripe, trialing())

        post(trial_will_end(trialing()))

        assert written[0]["plan"] == "Team"

    def test_a_card_on_the_customer_counts_as_a_payment_method(
        self, post, person, stripe, written
    ):
        subscription = trialing(default_payment_method=None)
        stripe_holds(
            stripe,
            subscription,
            invoice_settings={"default_payment_method": "pm_9"},
        )

        post(trial_will_end(subscription))

        assert written[0]["has_payment_method"] is True

    def test_a_schedule_moving_the_plan_names_the_new_plan_and_its_frequency(
        self, post, person, stripe, written
    ):
        subscription = trialing(schedule="sched_1")
        stripe_holds(stripe, subscription, amount_due=24000)
        stripe.respond(
            "GET",
            "/v1/subscription_schedules/sched_1",
            {
                "id": "sched_1",
                "object": "subscription_schedule",
                "phases": [
                    {
                        "start_date": TRIAL_END - 1000,
                        "end_date": TRIAL_END,
                        "items": [{"price": "price_1", "quantity": 1}],
                    },
                    {
                        "start_date": TRIAL_END,
                        "end_date": None,
                        "items": [{"price": "price_2", "quantity": 1}],
                    },
                ],
            },
        )
        stripe.respond(
            "GET",
            "/v1/prices/price_2",
            price_payload(
                "price_2",
                product_payload("prod_2", "Business"),
                unit_amount=24000,
                interval="year",
            ),
        )
        stripe.respond(
            "GET", "/v1/products/prod_2", product_payload("prod_2", "Business")
        )

        post(trial_will_end(subscription))

        message, html = sent_receipt()
        (context,) = written
        assert context["plan"] == "Team"
        assert context["next_plan"] == "Business"
        assert context["frequency"] == "every year"
        assert context["first_payment"] == Money(24000, "usd")
        for text in (message.body, html):
            assert "Business" in text
            assert str(Money(24000, "usd")) in text
        assert previews(stripe) == [{"schedule": ["sched_1"]}]

    @pytest.mark.parametrize(
        ("behaviour", "expected"),
        [
            ("cancel", "cancel"),
            ("pause", "pause"),
            ("create_invoice", "create_invoice"),
        ],
    )
    def test_without_a_payment_method_it_asks_for_one_and_says_what_stripe_does(
        self, post, person, stripe, written, behaviour, expected
    ):
        subscription = trialing(
            default_payment_method=None,
            trial_settings={"end_behavior": {"missing_payment_method": behaviour}},
        )
        stripe_holds(
            stripe, subscription, invoice_settings={"default_payment_method": None}
        )

        post(trial_will_end(subscription))

        message, html = sent_receipt()
        (context,) = written
        assert context["has_payment_method"] is False
        assert context["without_payment_method"] == expected
        for text in (message.body, html):
            assert subscriptions_address() in text
        assert context["first_payment"] == Money(2500, "usd")

    def test_the_three_behaviours_are_worded_differently(self, post, person, stripe):
        bodies = set()
        for number, behaviour in enumerate(["cancel", "pause", "create_invoice"]):
            subscription = trialing(
                default_payment_method=None,
                trial_settings={"end_behavior": {"missing_payment_method": behaviour}},
            )
            stripe_holds(
                stripe, subscription, invoice_settings={"default_payment_method": None}
            )
            post(trial_will_end(subscription, f"evt_{number}"))
            bodies.add(mail.outbox[-1].body)

        assert len(bodies) == 3

    def test_no_stated_behaviour_is_treated_as_an_invoice_being_sent(
        self, post, person, stripe, written
    ):
        subscription = trialing(default_payment_method=None)
        subscription["trial_settings"] = {}
        stripe_holds(
            stripe, subscription, invoice_settings={"default_payment_method": None}
        )

        post(trial_will_end(subscription))

        assert written[0]["without_payment_method"] == "create_invoice"

    @pytest.mark.parametrize(
        "changes",
        [{"cancel_at_period_end": True}, {"cancel_at": TRIAL_END - 10}],
        ids=["at period end", "at or before the trial's end"],
    )
    def test_a_cancelling_subscription_says_it_ends_with_no_payment_and_asks_no_preview(
        self, post, person, stripe, written, changes
    ):
        subscription = trialing(**changes)
        stripe_holds(stripe, subscription)

        post(trial_will_end(subscription))

        message, html = sent_receipt()
        (context,) = written
        assert context["cancelling"] is True
        assert context["first_payment"] is None
        assert previews(stripe) == []
        for text in (message.body, html):
            assert str(Money(2500, "usd")) not in text
            assert subscriptions_address() in text

    def test_a_cancellation_after_the_trial_ends_is_not_the_trial_ending_it(
        self, post, person, stripe, written
    ):
        subscription = trialing(cancel_at=TRIAL_END + 86400)
        stripe_holds(stripe, subscription)

        post(trial_will_end(subscription))

        (context,) = written
        assert context["cancelling"] is False
        assert context["first_payment"] == Money(2500, "usd")

    def test_a_zero_decimal_currency_is_stated_as_stripe_states_it(
        self, post, person, stripe
    ):
        subscription = trialing(currency="jpy", amount=2000)
        stripe_holds(stripe, subscription, amount_due=2000, currency="jpy")

        post(trial_will_end(subscription))

        message, html = sent_receipt()
        for text in (message.body, html):
            assert str(Money(2000, "jpy")) in text

    def test_without_a_first_name_there_is_no_greeting(self, post, person, stripe):
        person.first_name = ""
        person.save()
        stripe_holds(stripe, trialing())

        post(trial_will_end(trialing()))

        message, _ = sent_receipt()
        assert "Hi " not in message.body


class TestWhenNoTrialEndingEmailIsSent(TrialCase):
    @pytest.mark.parametrize(
        "status", ["active", "canceled", "past_due", "paused", "incomplete"]
    )
    def test_a_subscription_no_longer_trialing_sends_nothing(
        self, post, person, stripe, caplog, status
    ):
        stripe_holds(stripe, trialing(status=status))

        response = post(trial_will_end(trialing()))

        assert response.status_code == 200
        assert mail.outbox == []
        assert previews(stripe) == []
        assert emails_log_errors(caplog) == []

    def test_the_same_event_twice_sends_one_email(self, post, person, stripe):
        stripe_holds(stripe, trialing())

        post(trial_will_end(trialing()))
        post(trial_will_end(trialing()))

        assert len(mail.outbox) == 1

    def test_nothing_is_sent_while_the_setting_is_off(
        self, post, person, stripe, settings
    ):
        settings.MVP_PAYMENTS = {
            **settings.MVP_PAYMENTS,
            "STRIPE_EMAIL_TRIAL_ENDING": False,
        }
        stripe_holds(stripe, trialing())

        post(trial_will_end(trialing()))

        assert mail.outbox == []


EMAIL_TEMPLATES = "mvp_payments/stripe/email"
EMAIL_COMPONENTS = "cotton/stripe/email"
EMAIL_KINDS = ["receipt", "payment_failed", "trial_ending"]
TEMPLATE_NAMES = [
    f"{kind}_{part}"
    for kind in EMAIL_KINDS
    for part in ("subject.txt", "message.txt", "message.html")
]


class OverrideCase:
    """Tests of a project's own templates, which replace the throwaway email."""

    @pytest.fixture(autouse=True)
    def probe_email(self, settings):
        settings.MVP_PAYMENTS = {
            **settings.MVP_PAYMENTS,
            "STRIPE_EMAIL_RECEIPT": True,
            "STRIPE_EMAIL_PAYMENT_FAILED": True,
            "STRIPE_EMAIL_TRIAL_ENDING": True,
        }

    @pytest.fixture
    def project_templates(self, settings, tmp_path):
        """Put a directory the project owns ahead of every app's templates."""
        templates = [dict(settings.TEMPLATES[0])]
        templates[0]["DIRS"] = [str(tmp_path), *templates[0]["DIRS"]]
        settings.TEMPLATES = templates
        return tmp_path

    @pytest.fixture
    def send(self, post, person, stripe):
        """Deliver the named email's event through the webhook, and return the mail."""
        StripeSubscriptionFactory(
            customer=person.stripe_customer, stripe_id="sub_1", product_name="Team plan"
        )

        def send_email(kind):
            if kind == "receipt":
                invoice = invoice_payload("in_1", "cus_1", number="INV-0042")
                event = paid_invoice(invoice)
                stripe_has(stripe, invoice)
            elif kind == "payment_failed":
                invoice = open_invoice(number="INV-0042")
                event = failed_invoice(invoice)
                stripe_has(stripe, invoice)
            else:
                event = trial_will_end(trialing())
                stripe_holds(stripe, trialing())
            assert post(event).status_code == 200
            (message,) = mail.outbox
            return message

        return send_email


def write_template(root, relative, text):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class TestAProjectsOwnEmailTemplate(OverrideCase):
    @pytest.mark.parametrize("name", TEMPLATE_NAMES)
    def test_the_projects_copy_is_the_one_sent(self, name, project_templates, send):
        kind = next(kind for kind in EMAIL_KINDS if name.startswith(kind))
        marker = f"the projects own {name}"
        write_template(project_templates, f"{EMAIL_TEMPLATES}/{name}", marker)

        message = send(kind)

        if name.endswith("_subject.txt"):
            assert message.subject == marker
        elif name.endswith("_message.txt"):
            assert message.body == marker
        else:
            assert message.alternatives[0][0] == marker

    @pytest.mark.parametrize("kind", EMAIL_KINDS)
    def test_a_template_the_project_leaves_alone_is_still_the_packages(
        self, kind, project_templates, send
    ):
        write_template(
            project_templates, f"{EMAIL_TEMPLATES}/{kind}_subject.txt", "Own subject"
        )

        message = send(kind)

        assert message.subject == "Own subject"
        assert "the projects own" not in message.body
        assert "Team" in message.body


class TestAProjectsOwnRowComponent(OverrideCase):
    def test_its_summary_is_the_one_in_the_receipt(self, project_templates, send):
        write_template(
            project_templates,
            f"{EMAIL_COMPONENTS}/summary.html",
            '<table data-testid="the-projects-own-summary">{{ slot }}</table>',
        )

        html = send("receipt").alternatives[0][0]

        assert 'data-testid="the-projects-own-summary"' in html
        assert '<table role="presentation"' not in html.split("<body")[1]
        assert "INV-0042" in html

    def test_its_row_is_the_one_in_the_failed_payment_email(
        self, project_templates, send
    ):
        write_template(
            project_templates,
            f"{EMAIL_COMPONENTS}/summary_row.html",
            '<c-vars label value="" detail="" total=False />'
            '<tr data-testid="the-projects-own-row">'
            "<td>{{ label }}</td><td>{{ value }}</td></tr>",
        )

        html = send("payment_failed").alternatives[0][0]

        assert 'data-testid="the-projects-own-row"' in html
        assert 'class="mvp-email-rule"' not in html
        assert "Amount due" in html


SITE_NAME = "Harbour Rowing Club"


@pytest.fixture
def named_site():
    Site.objects.filter(pk=Site.objects.get_current().pk).update(name=SITE_NAME)
    Site.objects.clear_cache()
    yield
    Site.objects.clear_cache()


def footer_of(html):
    """The part of the HTML below the email's card."""
    return html.split("mvp-email-footer-card", 1)[1]


class TestTheReasonForTheReceipt(ReceiptCase):
    def test_both_bodies_name_the_site_the_subscription_is_on(
        self, post, person, stripe, named_site
    ):
        invoice = invoice_payload("in_1", "cus_1")
        stripe_has(stripe, invoice)

        post(paid_invoice(invoice))

        message, html = sent_receipt()
        assert SITE_NAME in message.body
        assert SITE_NAME in footer_of(html)


class TestTheReasonForTheFailedPaymentEmail(FailedPaymentCase):
    def test_both_bodies_name_the_site_the_subscription_is_on(
        self, post, person, stripe, named_site
    ):
        invoice = open_invoice()
        stripe_has(stripe, invoice)

        post(failed_invoice(invoice))

        message, html = sent_receipt()
        assert SITE_NAME in message.body
        assert SITE_NAME in footer_of(html)


class TestTheReasonForTheTrialEndingEmail(TrialCase):
    def test_both_bodies_name_the_site_the_subscription_is_on(
        self, post, person, stripe, named_site
    ):
        stripe_holds(stripe, trialing())

        post(trial_will_end(trialing()))

        message, html = sent_receipt()
        assert SITE_NAME in message.body
        assert SITE_NAME in footer_of(html)


class ActionRequiredCase:
    """Tests of the real payment-confirmation email, replacing the throwaway one."""

    @pytest.fixture(autouse=True)
    def probe_email(self, settings):
        settings.MVP_PAYMENTS = {
            **settings.MVP_PAYMENTS,
            "STRIPE_EMAIL_PAYMENT_ACTION_REQUIRED": True,
        }


def action_required(invoice, stripe_id="evt_1"):
    return event_payload(
        "invoice.payment_action_required", invoice, stripe_id=stripe_id
    )


class TestThePaymentConfirmationEmail(ActionRequiredCase):
    def test_it_names_the_plan_and_the_amount_and_links_to_the_invoice_first(
        self, post, person, stripe
    ):
        StripeSubscriptionFactory(
            customer=person.stripe_customer, stripe_id="sub_1", product_name="Team plan"
        )
        invoice = open_invoice(number="INV-0042")
        stripe_has(stripe, invoice)

        response = post(action_required(invoice))

        assert response.status_code == 200
        message, html = sent_receipt()
        assert message.to == [ADDRESS]
        for text in (message.subject, message.body, html):
            assert "Team plan" in text
        for text in (message.body, html):
            assert str(Money(2000, "usd")) in text
            assert "INV-0042" in text
            first, second = the_two_links(text)
            assert "https://invoice.stripe.com/i/in_1" in first
            assert subscriptions_address() in second
        assert "Pat" in message.body

    def test_the_plan_falls_back_to_the_product_stripe_names(
        self, post, person, stripe
    ):
        invoice = open_invoice()
        stripe_has(stripe, invoice)

        post(action_required(invoice))

        message, html = sent_receipt()
        assert "Team" in message.subject

    def test_without_a_first_name_there_is_no_greeting(self, post, person, stripe):
        person.first_name = ""
        person.save()
        invoice = open_invoice()
        stripe_has(stripe, invoice)

        post(action_required(invoice))

        message, _ = sent_receipt()
        assert "Hi " not in message.body

    def test_both_bodies_name_the_site_the_subscription_is_on(
        self, post, person, stripe, named_site
    ):
        invoice = open_invoice()
        stripe_has(stripe, invoice)

        post(action_required(invoice))

        message, html = sent_receipt()
        assert SITE_NAME in message.body
        assert SITE_NAME in footer_of(html)


class TestWhenNoPaymentConfirmationEmailIsSent(ActionRequiredCase):
    @pytest.mark.parametrize(
        "changes",
        [
            {"status": "paid"},
            {"status": "void"},
            {"status": "uncollectible"},
            {"subscription": None},
        ],
        ids=["paid", "void", "uncollectible", "billing no subscription"],
    )
    def test_nothing_is_sent(self, post, person, stripe, caplog, changes):
        invoice = open_invoice(**changes)
        stripe_has(stripe, invoice)

        response = post(action_required(invoice))

        assert response.status_code == 200
        assert mail.outbox == []
        assert emails_log_errors(caplog) == []

    def test_the_same_event_twice_sends_one_email(self, post, person, stripe):
        invoice = open_invoice()
        stripe_has(stripe, invoice)

        post(action_required(invoice))
        post(action_required(invoice))

        assert len(mail.outbox) == 1

    def test_nothing_is_sent_while_the_setting_is_off(
        self, post, person, stripe, settings
    ):
        settings.MVP_PAYMENTS = {
            **settings.MVP_PAYMENTS,
            "STRIPE_EMAIL_PAYMENT_ACTION_REQUIRED": False,
        }
        invoice = open_invoice()
        stripe_has(stripe, invoice)

        post(action_required(invoice))

        assert mail.outbox == []
