"""A project's own copy of a billing email's template, or of a row component, is the one used.

Each email is sent through the real webhook with Stripe answered by a fake, and the project's
templates sit first in the template search path, as a host project's would.
"""

from pathlib import Path

import pytest
from django.core import mail

from tests.factories import (
    StripeCustomerFactory,
    StripeSubscriptionFactory,
    UserFactory,
)
from tests.stripe_fake import (
    customer_payload,
    event_payload,
    invoice_payload,
    product_payload,
    subscription_payload,
)

pytestmark = pytest.mark.django_db

EMAIL = "mvp_payments/stripe/email"
COMPONENTS = "cotton/stripe/email"
NAMES = [
    f"{kind}_{part}"
    for kind in ("receipt", "payment_failed", "trial_ending")
    for part in ("subject.txt", "message.txt", "message.html")
]
SETTINGS = {
    "receipt": "STRIPE_EMAIL_RECEIPT",
    "payment_failed": "STRIPE_EMAIL_PAYMENT_FAILED",
    "trial_ending": "STRIPE_EMAIL_TRIAL_ENDING",
}
TRIAL_END = 1_790_006_400


@pytest.fixture
def project_templates(settings, tmp_path):
    """Put a directory the project owns ahead of every app's templates."""
    templates = [dict(settings.TEMPLATES[0])]
    templates[0]["DIRS"] = [str(tmp_path), *templates[0]["DIRS"]]
    settings.TEMPLATES = templates
    return tmp_path


@pytest.fixture(autouse=True)
def turned_on(settings):
    settings.MVP_PAYMENTS = {
        **settings.MVP_PAYMENTS,
        **dict.fromkeys(SETTINGS.values(), True),
    }


@pytest.fixture
def person():
    user = UserFactory(email="pat@example.com", first_name="Pat")
    StripeCustomerFactory(user=user, stripe_id="cus_1")
    StripeSubscriptionFactory(
        customer=user.stripe_customer, stripe_id="sub_1", product_name="Team plan"
    )
    return user


@pytest.fixture
def send(deliver, django_capture_on_commit_callbacks, stripe_fake, person):
    """Deliver the event of the named email through the webhook, and return what was sent."""
    stripe_fake.respond("GET", "/v1/products/prod_1", product_payload("prod_1", "Team"))

    def send_email(kind):
        if kind == "receipt":
            invoice = invoice_payload("in_1", "cus_1", number="INV-0042")
            event = event_payload("invoice.paid", invoice, stripe_id="evt_1")
            stripe_fake.respond("GET", "/v1/invoices/in_1", invoice)
            stripe_fake.respond_with_pages(
                "/v1/invoices/in_1/lines", [invoice["lines"]["data"]]
            )
        elif kind == "payment_failed":
            invoice = invoice_payload(
                "in_1",
                "cus_1",
                status="open",
                amount_paid=0,
                amount_due=2000,
                paid_at=None,
            )
            event = event_payload("invoice.payment_failed", invoice, stripe_id="evt_1")
            stripe_fake.respond("GET", "/v1/invoices/in_1", invoice)
            stripe_fake.respond_with_pages(
                "/v1/invoices/in_1/lines", [invoice["lines"]["data"]]
            )
        else:
            subscription = subscription_payload(
                "sub_1",
                "cus_1",
                status="trialing",
                trial_end=TRIAL_END,
                default_payment_method="pm_1",
            )
            event = event_payload(
                "customer.subscription.trial_will_end", subscription, stripe_id="evt_1"
            )
            stripe_fake.respond("GET", "/v1/customers/cus_1", customer_payload("cus_1"))
            stripe_fake.respond_with_list("/v1/subscriptions", [subscription])
            stripe_fake.respond("GET", "/v1/subscriptions/sub_1", subscription)
            stripe_fake.respond(
                "POST",
                "/v1/invoices/create_preview",
                {
                    "id": "upcoming_in_1",
                    "object": "invoice",
                    "amount_due": 2500,
                    "currency": "usd",
                },
            )
        with django_capture_on_commit_callbacks(execute=True):
            response = deliver(event)
        assert response.status_code == 200
        (message,) = mail.outbox
        return message

    return send_email


def write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class TestAProjectsOwnEmailTemplate:
    @pytest.mark.parametrize("name", NAMES)
    def test_the_projects_copy_is_the_one_sent(self, name, project_templates, send):
        kind = next(kind for kind in SETTINGS if name.startswith(kind))
        marker = f"the projects own {name}"
        write(project_templates, f"{EMAIL}/{name}", marker)

        message = send(kind)

        if name.endswith("_subject.txt"):
            assert message.subject == marker
        elif name.endswith("_message.txt"):
            assert message.body == marker
        else:
            assert message.alternatives[0][0] == marker

    @pytest.mark.parametrize("kind", SETTINGS)
    def test_a_template_the_project_leaves_alone_is_still_the_packages(
        self, kind, project_templates, send
    ):
        write(
            project_templates, f"{EMAIL}/{kind}_subject.txt", "the projects own subject"
        )

        message = send(kind)

        assert message.subject == "the projects own subject"
        assert "the projects own" not in message.body
        assert "Team" in message.body


class TestAProjectsOwnRowComponent:
    def test_its_summary_is_the_one_in_the_receipt(self, project_templates, send):
        write(
            project_templates,
            f"{COMPONENTS}/summary.html",
            '<table data-testid="the-projects-own-summary">{{ slot }}</table>',
        )

        html = send("receipt").alternatives[0][0]

        assert 'data-testid="the-projects-own-summary"' in html
        assert '<table role="presentation"' not in html.split("<body")[1]
        assert "INV-0042" in html

    def test_its_row_is_the_one_in_the_failed_payment_email(
        self, project_templates, send
    ):
        write(
            project_templates,
            f"{COMPONENTS}/summary_row.html",
            '<c-vars label value="" detail="" total=False />'
            '<tr data-testid="the-projects-own-row"><td>{{ label }}</td><td>{{ value }}</td></tr>',
        )

        html = send("payment_failed").alternatives[0][0]

        assert html.count('data-testid="the-projects-own-row"') >= 1
        assert 'class="mvp-email-rule"' not in html
        assert "Amount due" in html
