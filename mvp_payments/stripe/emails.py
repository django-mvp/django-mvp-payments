"""The emails the site sends from what Stripe reports.

They are receipts, failed payments, payments waiting for the cardholder to confirm them
and trials that are ending.

One :class:`BillingEmail` subclass describes each email: the Stripe event that sends
it, the ``MVP_PAYMENTS`` setting that turns it on and the prefix of its templates.
:func:`send_for_event` receives every verified event and sends the email the event's
type calls for, at most once for each event.

Nothing here changes a record, and every figure in an email is one Stripe states.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any, ClassVar, cast

import stripe
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import formats, timezone, translation
from django.utils.translation import gettext as _
from mvp.preferences import registry

from mvp_payments.contributions import APP_NAMESPACE
from mvp_payments.money import Money, frequency_words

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

    @staticmethod
    def payments_of(
        stripe_client: stripe.StripeClient, invoice_id: str, expand: list[str]
    ) -> list[dict[str, Any]]:
        """List the payments made or tried against an invoice, newest first.

        What is read from them is a detail an email can go without, so a failure to
        ask Stripe, such as a restricted key that may not read invoice payments, is
        logged as the exception's class and answered with no payments.

        Args:
            stripe_client: The client to ask Stripe with.
            invoice_id: The invoice.
            expand: What to expand on each payment.

        Returns:
            Each payment's ``payment`` as Stripe states it: its type and the payment
            intent or charge behind it. Empty when Stripe could not be asked.
        """
        try:
            payments = stripe_client.v1.invoice_payments.list(
                params={"invoice": invoice_id, "expand": expand}
            )
        except stripe.StripeError as error:
            logger.warning(
                "Could not read the payments of invoice %s: %s.",
                invoice_id,
                type(error).__name__,
            )
            return []
        return [payment.to_dict()["payment"] for payment in payments.data]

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
    beside it when a credit balance made the two differ, and the brand and last four
    digits of the card charged. Nothing is summed or converted.
    """

    event_type = "invoice.paid"
    setting = "STRIPE_EMAIL_RECEIPT"
    prefix = "receipt"

    #: How each card brand Stripe reports is written. A brand missing here is left out
    #: and the card is named by its digits alone.
    CARD_BRANDS: ClassVar[dict[str, str]] = {
        "amex": "American Express",
        "cartes_bancaires": "Cartes Bancaires",
        "diners": "Diners Club",
        "discover": "Discover",
        "eftpos_au": "eftpos",
        "interac": "Interac",
        "jcb": "JCB",
        "mastercard": "Mastercard",
        "unionpay": "UnionPay",
        "visa": "Visa",
    }

    def fetch(self) -> dict[str, Any] | None:
        """Retrieve the invoice with every one of its lines.

        Returns:
            The invoice, its lines, the name of each product on them, the name of
            each tax rate on it and the card charged, or ``None`` when the invoice bills
            no subscription or nothing was paid.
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
            "card": self.card_charged(stripe_client, invoice["id"]),
        }

    def card_charged(
        self, stripe_client: stripe.StripeClient, invoice_id: str
    ) -> dict[str, str] | None:
        """Find the card the invoice's payment was taken from.

        Args:
            stripe_client: The client to ask Stripe with.
            invoice_id: The paid invoice.

        Returns:
            The card's ``brand`` and ``last4`` from the charge of the invoice's first
            payment made by card, or ``None`` when no card paid it, such as a bank
            debit or a credit balance.
        """
        for payment in self.payments_of(
            stripe_client,
            invoice_id,
            ["data.payment.payment_intent.latest_charge", "data.payment.charge"],
        ):
            charge = payment.get("charge") or (payment.get("payment_intent") or {}).get(
                "latest_charge"
            )
            if not isinstance(charge, dict) or charge.get("status") != "succeeded":
                continue
            details = charge.get("payment_method_details") or {}
            card = details.get("card") or {}
            if details.get("type") == "card" and card.get("last4"):
                return {"brand": card.get("brand") or "", "last4": card["last4"]}
        return None

    def card_words(self, card: dict[str, str] | None) -> str | None:
        """Name the card charged as a reader knows it.

        Args:
            card: What :meth:`card_charged` found.

        Returns:
            "Visa ending 4242", or "Card ending 4242" for a brand not in
            :attr:`CARD_BRANDS`, or ``None`` without a card.
        """
        if card is None:
            return None
        brand = self.CARD_BRANDS.get(card["brand"])
        if brand is None:
            return _("Card ending %(last4)s") % {"last4": card["last4"]}
        return _("%(brand)s ending %(last4)s") % {
            "brand": brand,
            "last4": card["last4"],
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

    @staticmethod
    def tax_label(tax: Any, tax_rates: dict[str, str]) -> str:
        """Say what one of the invoice's taxes is.

        Args:
            tax: One entry of the invoice's ``total_taxes``.
            tax_rates: The display name of each tax rate on the invoice.

        Returns:
            The rate's display name, or "Tax" when Stripe names none. A tax Stripe
            states as inclusive reads "Includes" and then that name, because the
            subtotal already holds it.
        """
        name = tax_rates.get(
            (tax.get("tax_rate_details") or {}).get("tax_rate") or "", _("Tax")
        )
        if tax.get("tax_behavior") == "inclusive":
            return _("Includes %(tax)s") % {"tax": name}
        return name

    def context(self, user: Any, data: dict[str, Any]) -> dict[str, Any]:
        """Build what the receipt's templates read.

        Args:
            user: The person the email is for.
            data: What :meth:`fetch` returned.

        Returns:
            The base context with the plan, the invoice's number, the date it was paid,
            its lines, discounts and taxes, the subtotal, what was paid, Stripe's total
            when it differs from that, the card charged (``None`` when no card paid)
            and the links to the invoice and its PDF.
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
                "label": self.tax_label(tax, data["tax_rates"]),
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
            "card": self.card_words(data["card"]),
            "invoice_url": invoice["hosted_invoice_url"],
            "pdf_url": invoice.get("invoice_pdf"),
        }


class PaymentFailedEmail(BillingEmail):
    """The email for a subscription invoice whose payment Stripe reports failed.

    It states what the invoice states: the plan, the amount due, why the card was
    declined when Stripe's reason is one a cardholder may be told, and, when Stripe
    will try again, when. With a next attempt the person is first offered the page
    where they update their payment details and second the hosted invoice. With none
    the hosted invoice comes first, because Stripe will not try again. An invoice the
    last attempt marked uncollectible can still be paid on its hosted page, so it is
    emailed as one with no next attempt.
    """

    event_type = "invoice.payment_failed"
    setting = "STRIPE_EMAIL_PAYMENT_FAILED"
    prefix = "payment_failed"

    #: The decline reasons a cardholder may be told, by Stripe's code. Any other reason
    #: is left out, above all the ones Stripe asks never to reveal, such as a card
    #: reported lost or stolen or a payment it suspects is fraudulent, which read as no
    #: reason at all.
    DECLINE_REASONS: ClassVar[dict[str, Callable[[], str]]] = {
        "expired_card": lambda: _("Your card has expired."),
        "insufficient_funds": lambda: _("Your card didn't have enough funds."),
        "card_velocity_exceeded": lambda: _(
            "The payment would have gone over your card's limit."
        ),
        "withdrawal_count_limit_exceeded": lambda: _(
            "The payment would have gone over your card's limit."
        ),
        "card_not_supported": lambda: _(
            "Your card doesn't support this kind of payment."
        ),
        "currency_not_supported": lambda: _(
            "Your card doesn't support payments in this currency."
        ),
        "authentication_required": lambda: _(
            "Your bank needs you to confirm the payment."
        ),
        "processing_error": lambda: _("There was an error while processing your card."),
    }

    #: The invoice statuses a failed payment is emailed for: both can still be paid.
    PAYABLE = ("open", "uncollectible")

    def fetch(self) -> dict[str, Any] | None:
        """Retrieve the invoice.

        Returns:
            The invoice, the subscription it bills, the name of the product on its
            first line and Stripe's code for the latest decline, or ``None`` unless the
            invoice is open or uncollectible and bills a subscription: a paid or void
            invoice is not emailed.
        """
        stripe_client = client()
        invoice = stripe_client.v1.invoices.retrieve(
            self.event.data.object["id"]
        ).to_dict()
        subscription_id = self.subscription_of(invoice)
        if not subscription_id or invoice["status"] not in self.PAYABLE:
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
            "decline_code": self.decline_code(stripe_client, invoice["id"]),
        }

    def decline_code(
        self, stripe_client: stripe.StripeClient, invoice_id: str
    ) -> str | None:
        """Find Stripe's code for why the invoice's latest payment attempt failed.

        Args:
            stripe_client: The client to ask Stripe with.
            invoice_id: The invoice.

        Returns:
            The decline code of the newest failed attempt, otherwise its error code,
            or ``None`` when Stripe states neither.
        """
        for payment in self.payments_of(
            stripe_client, invoice_id, ["data.payment.payment_intent"]
        ):
            intent = payment.get("payment_intent")
            error = (
                intent.get("last_payment_error") if isinstance(intent, dict) else None
            ) or {}
            code = error.get("decline_code") or error.get("code")
            if code:
                return str(code)
        return None

    def context(self, user: Any, data: dict[str, Any]) -> dict[str, Any]:
        """Build what the failed payment's templates read.

        Args:
            user: The person the email is for.
            data: What :meth:`fetch` returned.

        Returns:
            The base context with the plan, the invoice's number, the amount due, why
            the card was declined (``None`` unless :attr:`DECLINE_REASONS` holds the
            reason), when Stripe tries again (``None`` when it will not) and the link to
            the invoice.
        """
        invoice = data["invoice"]
        attempt = invoice.get("next_payment_attempt")
        reason = self.DECLINE_REASONS.get(data["decline_code"] or "")
        return {
            **super().context(user, data),
            "plan": self.plan_name(
                data["subscription_id"], data["lines"], data["products"]
            ),
            "number": invoice.get("number"),
            "amount": Money(invoice["amount_due"], invoice["currency"]),
            "decline_reason": reason() if reason else None,
            "next_attempt": from_epoch(attempt) if attempt else None,
            "invoice_url": invoice["hosted_invoice_url"],
        }


class PaymentActionRequiredEmail(BillingEmail):
    """The email for a subscription invoice whose payment the cardholder must confirm.

    Stripe reports it when the card's bank asks for the payment to be confirmed, such as
    with 3D Secure. It states the plan and the amount due, and offers first the hosted
    invoice, where the cardholder confirms the payment, and second the page where they
    update their payment details.
    """

    event_type = "invoice.payment_action_required"
    setting = "STRIPE_EMAIL_PAYMENT_ACTION_REQUIRED"
    prefix = "payment_action_required"

    def fetch(self) -> dict[str, Any] | None:
        """Retrieve the invoice.

        Returns:
            The invoice, the subscription it bills and the name of the product on its
            first line, or ``None`` unless the invoice is open and bills a
            subscription: a payment that was confirmed, or an invoice that was voided,
            since the event was sent is not emailed.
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
        """Build what the payment-confirmation templates read.

        Args:
            user: The person the email is for.
            data: What :meth:`fetch` returned.

        Returns:
            The base context with the plan, the invoice's number, the amount due and the
            link to the invoice, where the payment is confirmed.
        """
        invoice = data["invoice"]
        return {
            **super().context(user, data),
            "plan": self.plan_name(
                data["subscription_id"], data["lines"], data["products"]
            ),
            "number": invoice.get("number"),
            "amount": Money(invoice["amount_due"], invoice["currency"]),
            "invoice_url": invoice["hosted_invoice_url"],
        }


class TrialEndingEmail(BillingEmail):
    """The email for a subscription whose trial Stripe reports is about to end.

    It states when the trial ends, the plan the person then pays for, the first payment
    as Stripe's preview of the next invoice states it, and how often they are billed. A
    schedule that moves the plan at the trial's end names the plan it moves to. With no
    payment method it asks for one and says what Stripe does at the trial's end. A
    subscription that is set to end with the trial gets no first payment and no preview.
    """

    event_type = "customer.subscription.trial_will_end"
    setting = "STRIPE_EMAIL_TRIAL_ENDING"
    prefix = "trial_ending"

    #: What Stripe does at the trial's end with no payment method, for each setting.
    WITHOUT_PAYMENT_METHOD: ClassVar[dict[str, Callable[[], str]]] = {
        "cancel": lambda: _(
            "Without one, your subscription is cancelled when the trial ends."
        ),
        "pause": lambda: _(
            "Without one, your subscription is paused when the trial ends, "
            "until you add one."
        ),
        "create_invoice": lambda: _(
            "Without one, we'll send you the first invoice to pay."
        ),
    }

    def fetch(self) -> dict[str, Any] | None:
        """Retrieve the subscription, and what follows the trial.

        Returns:
            The subscription, whether it is cancelling, whether a payment method is on
            file, the name of each product on it and the plan after the trial, the
            preview of the first invoice and the schedule's next plan, or ``None``
            unless the subscription is still trialing.
        """
        stripe_client = client()
        subscription = stripe_client.v1.subscriptions.retrieve(
            self.event.data.object["id"]
        ).to_dict()
        if subscription["status"] != "trialing":
            return None
        trial_end = subscription["trial_end"]
        cancel_at = subscription.get("cancel_at")
        cancelling = bool(
            subscription.get("cancel_at_period_end")
            or (cancel_at is not None and cancel_at <= trial_end)
        )
        price = subscription["items"]["data"][0]["price"]
        product_ids = {price["product"]}
        next_price = price
        preview = None
        if not cancelling:
            schedule_id = subscription.get("schedule")
            if schedule_id:
                next_price = self.price_after(
                    stripe_client, schedule_id, trial_end, price
                )
                product_ids.add(self.product_id(next_price))
                params: dict[str, Any] = {"schedule": schedule_id}
            else:
                params = {"subscription": subscription["id"]}
            preview = stripe_client.v1.invoices.create_preview(
                params=cast("stripe.params.InvoiceCreatePreviewParams", params)
            ).to_dict()
        return {
            "subscription": subscription,
            "cancelling": cancelling,
            "has_payment_method": self.has_payment_method(stripe_client, subscription),
            "price": price,
            "next_price": next_price,
            "preview": preview,
            "products": Catalogue.product_names(stripe_client, product_ids),
        }

    @staticmethod
    def product_id(price: Any) -> str:
        """Find the product a price is for, whether or not Stripe expanded it.

        Args:
            price: A price as Stripe states it.

        Returns:
            The product's identifier.
        """
        product = price["product"]
        return product if isinstance(product, str) else product["id"]

    def price_after(
        self,
        stripe_client: stripe.StripeClient,
        schedule_id: str,
        trial_end: int,
        current: Any,
    ) -> Any:
        """Find the price the schedule moves the subscription to when the trial ends.

        Args:
            stripe_client: The client to ask Stripe with.
            schedule_id: The schedule that manages the subscription.
            trial_end: When the trial ends, in epoch seconds.
            current: The subscription's current price.

        Returns:
            The price of the first item of the phase that runs at the trial's end, or
            the current price when the schedule has no such phase.
        """
        schedule = stripe_client.v1.subscription_schedules.retrieve(schedule_id)
        for phase in schedule.to_dict().get("phases") or []:
            end = phase.get("end_date")
            if end is None or end > trial_end:
                item = phase["items"][0]["price"]
                if not isinstance(item, str):
                    return item
                return stripe_client.v1.prices.retrieve(item).to_dict()
        return current

    @staticmethod
    def has_payment_method(
        stripe_client: stripe.StripeClient, subscription: dict[str, Any]
    ) -> bool:
        """Say whether something is on file to take the first payment from.

        The customer is asked for only when the subscription names none.

        Args:
            stripe_client: The client to ask Stripe with.
            subscription: The subscription as Stripe states it.

        Returns:
            ``True`` when the subscription or its customer names a payment method or a
            source.
        """
        if subscription.get("default_payment_method") or subscription.get(
            "default_source"
        ):
            return True
        customer = stripe_client.v1.customers.retrieve(
            subscription["customer"]
        ).to_dict()
        settings_ = customer.get("invoice_settings") or {}
        return bool(
            settings_.get("default_payment_method") or customer.get("default_source")
        )

    def context(self, user: Any, data: dict[str, Any]) -> dict[str, Any]:
        """Build what the trial email's templates read.

        Args:
            user: The person the email is for.
            data: What :meth:`fetch` returned.

        Returns:
            The base context with the date and the time of day the trial ends in the
            person's time zone, the plan, the plan it moves to (``None`` when it stays),
            whether it is cancelling, whether a payment method is on file, what Stripe
            does without one, the first payment (``None`` when cancelling) and how often
            the person is billed.
        """
        subscription = data["subscription"]
        trial_end = cast("datetime", from_epoch(subscription["trial_end"]))
        plan = self.plan_name(
            subscription["id"],
            [self.line_for(data["price"])],
            data["products"],
        )
        next_plan = data["products"].get(self.product_id(data["next_price"]), "")
        recurring = data["next_price"].get("recurring") or {}
        preview = data["preview"]
        end_behavior = (subscription.get("trial_settings") or {}).get("end_behavior")
        behaviour = (end_behavior or {}).get(
            "missing_payment_method"
        ) or "create_invoice"
        if behaviour not in self.WITHOUT_PAYMENT_METHOD:
            behaviour = "create_invoice"
        return {
            **super().context(user, data),
            "trial_end": trial_end,
            "trial_date": formats.date_format(
                timezone.localtime(trial_end), "DATE_FORMAT"
            ),
            "trial_time": formats.time_format(
                timezone.localtime(trial_end), "TIME_FORMAT"
            ),
            "plan": plan,
            "next_plan": next_plan if next_plan and next_plan != plan else None,
            "kept_plan": next_plan or plan,
            "cancelling": data["cancelling"],
            "has_payment_method": data["has_payment_method"],
            "without_payment_method": behaviour,
            "without_payment_method_words": self.WITHOUT_PAYMENT_METHOD[behaviour](),
            "first_payment": Money(preview["amount_due"], preview["currency"])
            if preview
            else None,
            "frequency": frequency_words(
                recurring.get("interval", ""), recurring.get("interval_count", 1)
            ),
        }

    @classmethod
    def line_for(cls, price: Any) -> dict[str, Any]:
        """Shape a price like the invoice line :meth:`plan_name` reads.

        Args:
            price: A price as Stripe states it.

        Returns:
            A line that names the price's product.
        """
        return {"pricing": {"price_details": {"product": cls.product_id(price)}}}


#: The email each event type sends. Each email adds itself here.
EMAILS: dict[str, type[BillingEmail]] = {
    email.event_type: email
    for email in (
        ReceiptEmail,
        PaymentFailedEmail,
        PaymentActionRequiredEmail,
        TrialEndingEmail,
    )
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
