"""The emails the site sends from what Stripe reports.

They are receipts, failed payments and trials that are ending.

One :class:`BillingEmail` subclass describes each email: the Stripe event that sends
it, the ``MVP_PAYMENTS`` setting that turns it on and the prefix of its templates.
:func:`send_for_event` receives every verified event and sends the email the event's
type calls for, at most once for each event.

Nothing here changes a record, and every figure in an email is one Stripe states.
"""

from __future__ import annotations

import logging
from typing import Any

import stripe
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext as _
from mvp.preferences import registry

from mvp_payments.contributions import APP_NAMESPACE
from mvp_payments.money import Money

from . import conf
from .catalogue import Catalogue
from .client import client
from .models import Customer, EmailedEvent, Subscription, from_epoch

logger = logging.getLogger(__name__)

TEMPLATE_DIR = "mvp_payments/stripe/email"


class BillingEmail:
    """One email the site sends about an event Stripe reported.

    A subclass sets ``event_type``, ``setting`` and ``prefix``, and overrides
    :meth:`fetch` to ask Stripe for what the email states and :meth:`context` to turn
    that into what its templates read.

    Args:
        event: The verified event.
        customer: The customer the event is about.

    Attributes:
        event_type: The Stripe event type that sends the email.
        setting: The ``MVP_PAYMENTS`` key that turns the email on.
        prefix: The start of the template names: ``<prefix>_subject.txt``,
            ``<prefix>_message.txt`` and ``<prefix>_message.html``, in
            ``mvp_payments/stripe/email/``.
        event: The verified event.
        customer: The customer the event is about.
    """

    event_type = ""
    setting = ""
    prefix = ""
    event: stripe.Event
    customer: Customer

    def __init__(self, event: stripe.Event, customer: Customer) -> None:
        self.event = event
        self.customer = customer

    def recipient(self) -> Any | None:
        """Find the person the email is for.

        Returns:
            The customer's account, or ``None`` when it is inactive or holds no address.
        """
        user = self.customer.user
        if not user.is_active or not getattr(user, "email", ""):
            return None
        return user

    def fetch(self) -> Any | None:
        """Ask Stripe for what the email states.

        Returns:
            What :meth:`context` reads, or ``None`` when Stripe says there is nothing to
            send. The event's own object unless a subclass asks for more.
        """
        return self.event.data.object

    def context(self, user: Any, data: Any) -> dict[str, Any]:
        """Build what the templates read.

        Args:
            user: The person the email is for.
            data: What :meth:`fetch` returned.

        Returns:
            The person's first name, empty when none is on record, and the path of the
            page where the control that opens Stripe's billing portal is.
        """
        return {
            "name": user.get_short_name(),
            "subscriptions_path": reverse(f"{APP_NAMESPACE}:stripe-subscription"),
        }

    @staticmethod
    def product_of(line: Any) -> str | None:
        """Find the product a line is for.

        Args:
            line: One line of an invoice.

        Returns:
            The product's identifier, or ``None`` for a line that names none.
        """
        details = (line.get("pricing") or {}).get("price_details") or {}
        return details.get("product")

    @staticmethod
    def subscription_of(invoice: Any) -> str | None:
        """Find the subscription an invoice bills.

        Args:
            invoice: The invoice as Stripe states it.

        Returns:
            The subscription's identifier, or ``None`` for an invoice that bills none.
        """
        return ((invoice.get("parent") or {}).get("subscription_details") or {}).get(
            "subscription"
        )

    def plan_name(
        self, subscription_id: str, lines: list[Any], products: dict[str, str]
    ) -> str:
        """Name the plan an invoice bills.

        Args:
            subscription_id: The subscription the invoice bills.
            lines: The invoice's lines.
            products: The name of each product on them.

        Returns:
            The name the site's record of the subscription holds, otherwise the name
            Stripe gives the first line's product, empty when it gives none.
        """
        recorded = Subscription.objects.filter(stripe_id=subscription_id).first()
        if recorded:
            return recorded.product_name
        if not lines:
            return ""
        return products.get(self.product_of(lines[0]) or "", "")

    def render(self, context: dict[str, Any]) -> tuple[str, str, str]:
        """Render the subject, the plain text and the HTML.

        The subject is rendered first and handed to both bodies as ``subject``, so
        neither repeats its wording.

        Args:
            context: What :meth:`context` built.

        Returns:
            The subject, always one line, the plain text and the HTML.
        """
        subject = " ".join(
            render_to_string(
                f"{TEMPLATE_DIR}/{self.prefix}_subject.txt", context
            ).split()
        )
        context = {**context, "subject": subject}
        text = render_to_string(f"{TEMPLATE_DIR}/{self.prefix}_message.txt", context)
        html = render_to_string(f"{TEMPLATE_DIR}/{self.prefix}_message.html", context)
        return subject, text, html

    def send(self, user: Any) -> bool:
        """Write the email in the person's language and time zone, and send it.

        Args:
            user: The person the email is for.

        Returns:
            ``True`` when an email was sent, ``False`` when :meth:`fetch` found nothing
            to send.
        """
        data = self.fetch()
        if data is None:
            return False
        locale = registry.get_preferences(user)["locale"]
        language = locale.get("language") or settings.LANGUAGE_CODE
        with translation.override(language), timezone.override(locale["timezone"]):
            subject, text, html = self.render(self.context(user, data))
        message = EmailMultiAlternatives(subject, text, to=[user.email])
        message.attach_alternative(html, "text/html")
        message.send()
        return True


class ReceiptEmail(BillingEmail):
    """The receipt for a subscription invoice Stripe reports paid.

    It states what the paid invoice states: each line with the period it covers, the
    subtotal, the discounts and taxes, and the amount paid, with Stripe's own total
    beside it when a credit balance made the two differ. Nothing is summed or converted.
    """

    event_type = "invoice.paid"
    setting = "STRIPE_EMAIL_RECEIPT"
    prefix = "receipt"

    def fetch(self) -> dict[str, Any] | None:
        """Retrieve the invoice with every one of its lines.

        Returns:
            The invoice, its lines, the name of each product on them and the name of
            each tax rate on it, or ``None`` when the invoice bills no subscription or
            nothing was paid.
        """
        stripe_client = client()
        invoice = stripe_client.v1.invoices.retrieve(
            self.event.data.object["id"]
        ).to_dict()
        subscription_id = self.subscription_of(invoice)
        if not subscription_id or invoice["amount_paid"] <= 0:
            return None
        lines = [
            line.to_dict()
            for line in stripe_client.v1.invoices.line_items.list(
                invoice["id"], params={"limit": 100}
            ).auto_paging_iter()
        ]
        product_ids = {
            product for line in lines if (product := self.product_of(line)) is not None
        }
        tax_rate_ids = {
            rate
            for tax in invoice.get("total_taxes") or []
            if (rate := (tax.get("tax_rate_details") or {}).get("tax_rate"))
        }
        return {
            "invoice": invoice,
            "subscription_id": subscription_id,
            "lines": lines,
            "products": Catalogue.product_names(stripe_client, product_ids),
            "tax_rates": {
                rate: stripe_client.v1.tax_rates.retrieve(rate).display_name
                for rate in tax_rate_ids
            },
        }

    def label(self, line: Any, products: dict[str, str]) -> str:
        """Say what one line is for, from the product's name.

        Stripe's own description of a line is English only.

        Args:
            line: One line of the invoice.
            products: The name of each product on the invoice.

        Returns:
            The product's name, or words for a credit, remaining time or several seats.
        """
        name = (
            products.get(self.product_of(line) or "") or line.get("description") or ""
        )
        details = (line.get("parent") or {}).get("subscription_item_details") or {}
        if details.get("proration") and line["amount"] < 0:
            return _("Unused time on %(plan)s") % {"plan": name}
        if details.get("proration"):
            return _("Remaining time on %(plan)s") % {"plan": name}
        quantity = line.get("quantity") or 1
        if quantity > 1:
            return _("%(plan)s \u00d7 %(quantity)s") % {
                "plan": name,
                "quantity": quantity,
            }
        return name

    def context(self, user: Any, data: dict[str, Any]) -> dict[str, Any]:
        """Build what the receipt's templates read.

        Args:
            user: The person the email is for.
            data: What :meth:`fetch` returned.

        Returns:
            The base context with the plan, the invoice's number, the date it was paid,
            its lines, discounts and taxes, the subtotal, what was paid, Stripe's total
            when it differs from that, and the links to the invoice and its PDF.
        """
        invoice = data["invoice"]
        currency = invoice["currency"]
        lines = [
            {
                "label": self.label(line, data["products"]),
                "start": from_epoch(line["period"]["start"]),
                "end": from_epoch(line["period"]["end"]),
                "amount": Money(line["amount"], currency),
            }
            for line in data["lines"]
        ]
        adjustments = [
            {"label": _("Discount"), "amount": Money(-item["amount"], currency)}
            for item in invoice.get("total_discount_amounts") or []
        ] + [
            {
                "label": data["tax_rates"].get(
                    (tax.get("tax_rate_details") or {}).get("tax_rate"), _("Tax")
                ),
                "amount": Money(tax["amount"], currency),
            }
            for tax in invoice.get("total_taxes") or []
        ]
        return {
            **super().context(user, data),
            "plan": self.plan_name(
                data["subscription_id"], data["lines"], data["products"]
            ),
            "number": invoice.get("number"),
            "paid_at": from_epoch(invoice["status_transitions"]["paid_at"]),
            "lines": lines,
            "adjustments": adjustments,
            "subtotal": Money(invoice["subtotal"], currency),
            "invoice_total": Money(invoice["total"], currency)
            if invoice["total"] != invoice["amount_paid"]
            else None,
            "total": Money(invoice["amount_paid"], currency),
            "invoice_url": invoice["hosted_invoice_url"],
            "pdf_url": invoice.get("invoice_pdf"),
        }


class PaymentFailedEmail(BillingEmail):
    """The email for a subscription invoice whose payment Stripe reports failed.

    It states what the open invoice states: the plan, the amount due and, when Stripe
    will try again, when. With a next attempt the person is first offered the page
    where they update their payment details and second the hosted invoice. With none
    the hosted invoice comes first, because Stripe will not try again.
    """

    event_type = "invoice.payment_failed"
    setting = "STRIPE_EMAIL_PAYMENT_FAILED"
    prefix = "payment_failed"

    def fetch(self) -> dict[str, Any] | None:
        """Retrieve the invoice.

        Returns:
            The invoice, the subscription it bills and the name of the product on its
            first line, or ``None`` unless the invoice is open and bills a
            subscription: a paid, void or uncollectible invoice is not emailed.
        """
        stripe_client = client()
        invoice = stripe_client.v1.invoices.retrieve(
            self.event.data.object["id"]
        ).to_dict()
        subscription_id = self.subscription_of(invoice)
        if not subscription_id or invoice["status"] != "open":
            return None
        lines = (invoice.get("lines") or {}).get("data") or []
        product_ids = {
            product for line in lines[:1] if (product := self.product_of(line))
        }
        return {
            "invoice": invoice,
            "subscription_id": subscription_id,
            "lines": lines,
            "products": Catalogue.product_names(stripe_client, product_ids),
        }

    def context(self, user: Any, data: dict[str, Any]) -> dict[str, Any]:
        """Build what the failed payment's templates read.

        Args:
            user: The person the email is for.
            data: What :meth:`fetch` returned.

        Returns:
            The base context with the plan, the invoice's number, the amount due, when
            Stripe tries again (``None`` when it will not) and the link to the invoice.
        """
        invoice = data["invoice"]
        attempt = invoice.get("next_payment_attempt")
        return {
            **super().context(user, data),
            "plan": self.plan_name(
                data["subscription_id"], data["lines"], data["products"]
            ),
            "number": invoice.get("number"),
            "amount": Money(invoice["amount_due"], invoice["currency"]),
            "next_attempt": from_epoch(attempt) if attempt else None,
            "invoice_url": invoice["hosted_invoice_url"],
        }


#: The email each event type sends. Each email adds itself here.
EMAILS: dict[str, type[BillingEmail]] = {
    email.event_type: email for email in (ReceiptEmail, PaymentFailedEmail)
}


def send_for_event(
    sender: Any, event: stripe.Event, customer: Customer | None, **kwargs: Any
) -> None:
    """Send the email a verified event calls for, if the project turned it on.

    Connected to ``stripe_event_received``. The event is claimed before the email is
    written, so Stripe delivering it twice, or twice at once, sends one. A failure
    releases the claim, so the next delivery tries again, and is logged as the event's
    identifier, its type and the exception's class: never its message, which can hold an
    address, and never the traceback.

    Args:
        sender: The signal's sender, ``stripe.Event``.
        event: The verified event.
        customer: The customer the event is about, or ``None`` when the site keeps none.
        **kwargs: The rest of the signal's arguments.
    """
    email_class = EMAILS.get(event.type)
    if email_class is None or customer is None or not conf.get(email_class.setting):
        return
    email = email_class(event, customer)
    user = email.recipient()
    if user is None or not EmailedEvent.objects.claim(event.id):
        return
    try:
        sent = email.send(user)
    except Exception as error:
        logger.error(  # noqa: TRY400
            "The email for Stripe event %s (%s) failed with %s.",
            event.id,
            event.type,
            type(error).__name__,
        )
        sent = False
    if not sent:
        EmailedEvent.objects.release(event.id)
