"""The receipt the site sends when Stripe reports an invoice paid.

Every event is delivered through the real webhook, and Stripe is answered by a fake that
holds the invoice, its lines, its products and its tax rates.
"""

import logging

import pytest
from django.core import mail

from mvp_payments.money import Money
from tests.factories import (
    StripeCustomerFactory,
    StripeSubscriptionFactory,
    UserFactory,
)
from tests.stripe_fake import (
    event_payload,
    invoice_line_payload,
    invoice_payload,
    product_payload,
)

pytestmark = pytest.mark.django_db

LOGGER = "mvp_payments.stripe.emails"
ADDRESS = "pat.private@example.com"


@pytest.fixture(autouse=True)
def receipts_on(settings):
    settings.MVP_PAYMENTS = {**settings.MVP_PAYMENTS, "STRIPE_EMAIL_RECEIPT": True}


@pytest.fixture
def person():
    user = UserFactory(email=ADDRESS, first_name="Pat")
    StripeCustomerFactory(user=user, stripe_id="cus_1")
    return user


@pytest.fixture
def stripe(stripe_fake):
    stripe_fake.respond("GET", "/v1/products/prod_1", product_payload("prod_1", "Team"))
    return stripe_fake


@pytest.fixture
def post(deliver, django_capture_on_commit_callbacks):
    def deliver_and_commit(payload):
        with django_capture_on_commit_callbacks(execute=True):
            return deliver(payload)

    return deliver_and_commit


def stripe_has(stripe, invoice, pages=None):
    """Let the fake answer for an invoice and the pages of its lines."""
    stripe.respond("GET", f"/v1/invoices/{invoice['id']}", invoice)
    stripe.respond_with_pages(
        f"/v1/invoices/{invoice['id']}/lines",
        pages if pages is not None else [invoice["lines"]["data"]],
    )


def paid(invoice, stripe_id="evt_1"):
    return event_payload("invoice.paid", invoice, stripe_id=stripe_id)


def errors(caplog):
    return [
        record
        for record in caplog.records
        if record.name == LOGGER and record.levelno >= logging.ERROR
    ]


def sent():
    (message,) = mail.outbox
    return message, message.alternatives[0][0]


class TestTheReceipt:
    def test_it_goes_to_the_account_and_states_what_stripe_states(
        self, post, person, stripe
    ):
        StripeSubscriptionFactory(
            customer=person.stripe_customer, stripe_id="sub_1", product_name="Team plan"
        )
        invoice = invoice_payload("in_1", "cus_1", number="INV-0042")
        stripe_has(stripe, invoice)

        response = post(paid(invoice))

        assert response.status_code == 200
        message, html = sent()
        assert message.to == [ADDRESS]
        for text in (message.subject, message.body, html):
            assert "Team plan" in text
        for text in (message.body, html):
            assert "INV-0042" in text
            assert str(Money(2000, "usd")) in text
            assert "https://invoice.stripe.com/i/in_1" in text
            assert "https://pay.stripe.com/invoice/in_1/pdf" in text
        assert "Pat" in message.body

    def test_the_plan_falls_back_to_the_product_stripe_names(
        self, post, person, stripe
    ):
        invoice = invoice_payload("in_1", "cus_1")
        stripe_has(stripe, invoice)

        post(paid(invoice))

        message, _ = sent()
        assert "Team" in message.subject

    def test_without_a_pdf_there_is_no_pdf_link(self, post, person, stripe):
        invoice = {**invoice_payload("in_1", "cus_1"), "invoice_pdf": None}
        stripe_has(stripe, invoice)

        post(paid(invoice))

        message, html = sent()
        assert "/pdf" not in message.body
        assert "/pdf" not in html
        assert "https://invoice.stripe.com/i/in_1" in message.body

    def test_without_a_first_name_there_is_no_greeting(self, post, person, stripe):
        person.first_name = ""
        person.save()
        invoice = invoice_payload("in_1", "cus_1")
        stripe_has(stripe, invoice)

        post(paid(invoice))

        message, _ = sent()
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

        post(paid(invoice))

        message, _ = sent()
        assert str(Money(2000, "jpy")) in message.body
        assert str(Money(2000, "usd")) not in message.body


class TestTheLines:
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

        post(paid(invoice))

        message, html = sent()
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

        post(paid(invoice))

        message, _ = sent()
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

        post(paid(invoice))

        message, _ = sent()
        body = message.body
        assert str(Money(2400, "usd")) in body
        assert str(Money(-400, "usd")) in body
        assert "VAT" in body
        assert str(Money(160, "usd")) in body
        assert str(Money(2160, "usd")) in body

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

        post(paid(invoice))

        message, html = sent()
        for text in (message.body, html):
            assert str(Money(1200, "usd")) in text
            assert str(Money(2000, "usd")) in text


class TestWhenNothingIsSent:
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

        response = post(paid(invoice))

        assert response.status_code == 200
        assert mail.outbox == []
        assert errors(caplog) == []

    def test_the_same_event_twice_sends_one_receipt(self, post, person, stripe):
        invoice = invoice_payload("in_1", "cus_1")
        stripe_has(stripe, invoice)

        post(paid(invoice))
        post(paid(invoice))

        assert len(mail.outbox) == 1

    def test_a_stripe_error_sends_nothing_and_a_repeat_delivery_sends_it(
        self, post, person, stripe, caplog
    ):
        invoice = invoice_payload("in_1", "cus_1")
        stripe.become_unreachable("GET", "/v1/invoices/in_1")

        response = post(paid(invoice))

        assert response.status_code == 200
        assert mail.outbox == []
        assert len(errors(caplog)) == 1
        stripe_has(stripe, invoice)

        post(paid(invoice))

        assert len(mail.outbox) == 1
