"""The site's own billing emails: a receipt, a failed payment and a trial ending.

Each is sent from one Stripe event, only when the project turns it on in
``MVP_PAYMENTS``, and only once for each event however often Stripe delivers it.
Every amount is one Stripe stated on the invoice or the preview of the next one;
nothing here adds, multiplies or converts a figure.

Prototype note: the Stripe objects arrive already holding what the real build
would ask Stripe for (the next invoice's preview, the plan a schedule moves to,
whether a payment method is on file), under keys starting ``proto_``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.translation import gettext as _

from mvp_payments.contributions import APP_NAMESPACE
from mvp_payments.money import Money, frequency_words

from . import conf
from .models import Customer, Subscription

logger = logging.getLogger(__name__)

#: How long an event is remembered as emailed. Stripe stops redelivering after three days.
REMEMBER_SECONDS = 7 * 24 * 3600


@dataclass(frozen=True)
class Kind:
    """One of the emails: the event that sends it, its setting and its templates."""

    event_type: str
    setting: str
    prefix: str


KINDS = {
    kind.event_type: kind
    for kind in (
        Kind("invoice.paid", "STRIPE_EMAIL_RECEIPT", "receipt"),
        Kind("invoice.payment_failed", "STRIPE_EMAIL_PAYMENT_FAILED", "payment_failed"),
        Kind(
            "customer.subscription.trial_will_end",
            "STRIPE_EMAIL_TRIAL_ENDING",
            "trial_ending",
        ),
    )
}

TEMPLATE_DIR = "mvp_payments/stripe/email"


def send_for_event(event: Any, tags: list[str] | None = None) -> str:
    """Send the email a verified event calls for, if the project turned it on.

    Args:
        event: The verified Stripe event.
        tags: Extra ``X-Tags`` for the message, which a mail catcher filters on.

    Returns:
        What happened: ``"sent"``, ``"off"``, ``"already sent"``, ``"no recipient"``
        or ``"not an email event"``.
    """
    kind = KINDS.get(event["type"])
    if kind is None:
        return "not an email event"
    if not conf.get(kind.setting):
        return "off"
    obj = event["data"]["object"]
    obj = obj.to_dict() if hasattr(obj, "to_dict") else obj
    user = recipient(obj)
    if user is None or not user.email:
        return "no recipient"
    if not cache.add(f"mvp_payments_stripe:emailed:{event['id']}", 1, REMEMBER_SECONDS):
        return "already sent"
    context = CONTEXT_BUILDERS[kind.prefix](obj, user)
    subject, text, html = render_email(kind.prefix, context)
    message = EmailMultiAlternatives(
        subject,
        text,
        settings.DEFAULT_FROM_EMAIL,
        [user.email],
        headers={"X-Tags": ",".join(["site-emails", *(tags or [])])},
    )
    message.attach_alternative(html, "text/html")
    message.send()
    return "sent"


def render_email(prefix: str, context: dict[str, Any]) -> tuple[str, str, str]:
    """Render one email's subject, plain text and HTML. Sends nothing.

    The subject is rendered first and handed to the bodies, so the HTML's title is
    the subject without a second copy of its wording.

    Args:
        prefix: ``receipt``, ``payment_failed`` or ``trial_ending``.
        context: What the email's templates read.

    Returns:
        ``(subject, text, html)``; the subject is always one line.
    """
    subject = " ".join(
        render_to_string(f"{TEMPLATE_DIR}/{prefix}_subject.txt", context).split()
    )
    context = {**context, "subject": subject}
    text = render_to_string(f"{TEMPLATE_DIR}/{prefix}_message.txt", context)
    html = render_to_string(f"{TEMPLATE_DIR}/{prefix}_message.html", context)
    return subject, text, html


def recipient(obj: Any) -> Any | None:
    """Find the site account an invoice or subscription is for.

    Args:
        obj: A Stripe invoice or subscription.

    Returns:
        The user its customer is tied to, or ``None`` for a customer the site does not keep.
    """
    customer = Customer.objects.filter(stripe_id=obj["customer"]).first()
    if customer is None:
        return None
    return get_user_model().objects.filter(pk=customer.user_id).first()


def when(seconds: int | None) -> datetime | None:
    """Convert a Stripe timestamp to an aware datetime, or ``None``."""
    return None if seconds is None else datetime.fromtimestamp(seconds, tz=UTC)


def base_context(user: Any) -> dict[str, Any]:
    """What every one of the emails reads.

    Returns:
        The person's first name, empty when none is on record, and the path of the user
        subscriptions page, where the control that opens Stripe's billing portal is.
    """
    return {
        "name": user.get_short_name(),
        "subscriptions_path": reverse(f"{APP_NAMESPACE}:stripe-subscription"),
    }


def plan_of(subscription_id: str | None, fallback: str) -> str:
    """Name the plan a subscription is on, as the site last recorded it."""
    row = Subscription.objects.filter(stripe_id=subscription_id).first()
    return row.product_name if row else fallback


def invoice_subscription(invoice: Any) -> str | None:
    """The subscription an invoice bills, from its parent."""
    parent = invoice.get("parent") or {}
    return (parent.get("subscription_details") or {}).get("subscription")


def line_label(line: Any) -> str:
    """Say what one invoice line is for, in the site's language.

    Stripe's own ``description`` is English only, so the label is built from the
    product name and whether the line is a proration.
    """
    product = line["proto_product_name"]
    quantity = line.get("quantity") or 1
    proration = ((line.get("parent") or {}).get("subscription_item_details") or {}).get(
        "proration"
    )
    if proration and line["amount"] < 0:
        return _("Unused time on %(plan)s") % {"plan": product}
    if proration:
        return _("Remaining time on %(plan)s") % {"plan": product}
    if quantity > 1:
        return _("%(plan)s × %(quantity)s") % {"plan": product, "quantity": quantity}
    return product


def receipt_context(invoice: Any, user: Any) -> dict[str, Any]:
    """What the receipt reads, all of it as the paid invoice states it."""
    currency = invoice["currency"]
    lines = [
        {
            "label": line_label(line),
            "start": when(line["period"]["start"]),
            "end": when(line["period"]["end"]),
            "amount": Money(line["amount"], currency),
        }
        for line in invoice["lines"]["data"]
    ]
    adjustments = [
        {"label": _("Discount"), "amount": Money(-item["amount"], currency)}
        for item in invoice.get("total_discount_amounts") or []
    ] + [
        {"label": item["proto_label"], "amount": Money(item["amount"], currency)}
        for item in invoice.get("total_taxes") or []
    ]
    return {
        **base_context(user),
        "plan": plan_of(invoice_subscription(invoice), lines[0]["label"]),
        "number": invoice.get("number"),
        "paid_at": when(invoice["status_transitions"]["paid_at"]),
        "lines": lines,
        "adjustments": adjustments,
        "subtotal": Money(invoice["subtotal"], currency),
        "total": Money(invoice["amount_paid"], currency),
        "invoice_url": invoice["hosted_invoice_url"],
        "pdf_url": invoice.get("invoice_pdf"),
    }


def payment_failed_context(invoice: Any, user: Any) -> dict[str, Any]:
    """What the failed-payment email reads."""
    return {
        **base_context(user),
        "plan": plan_of(invoice_subscription(invoice), ""),
        "number": invoice.get("number"),
        "amount": Money(invoice["amount_due"], invoice["currency"]),
        "next_attempt": when(invoice.get("next_payment_attempt")),
        "invoice_url": invoice["hosted_invoice_url"],
    }


def trial_ending_context(subscription: Any, user: Any) -> dict[str, Any]:
    """What the trial-ending email reads.

    The first payment is the amount Stripe's preview of the next invoice states, so a
    quantity, a discount or tax is already in it.
    """
    preview = subscription["proto_upcoming_invoice"]
    next_price = subscription["proto_next_price"]
    plan = subscription["proto_product_name"]
    next_plan = subscription.get("proto_next_product_name") or plan
    settings_ = (subscription.get("trial_settings") or {}).get("end_behavior") or {}
    return {
        **base_context(user),
        "plan": plan,
        "next_plan": next_plan if next_plan != plan else "",
        "trial_end": when(subscription["trial_end"]),
        "first_payment": Money(preview["amount_due"], preview["currency"]),
        "frequency": frequency_words(
            next_price["recurring"]["interval"],
            next_price["recurring"]["interval_count"],
        ),
        "has_payment_method": bool(subscription.get("default_payment_method"))
        or subscription.get("proto_customer_has_payment_method", False),
        "without_payment_method": settings_.get(
            "missing_payment_method", "create_invoice"
        ),
        "cancelling": bool(
            subscription.get("cancel_at_period_end") or subscription.get("cancel_at")
        ),
    }


CONTEXT_BUILDERS = {
    "receipt": receipt_context,
    "payment_failed": payment_failed_context,
    "trial_ending": trial_ending_context,
}
