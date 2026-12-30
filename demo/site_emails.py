"""Every state of the site's billing emails, as the Stripe events that send them.

Prototype only. Each state is a Stripe event built here rather than received from
Stripe, holding what the real build would ask Stripe for under ``proto_`` keys. The
emails go to the project's email backend, which the demo points at Mailpit.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import quote
from urllib.request import Request, urlopen

import stripe
from django.core.cache import cache
from django.utils import timezone

from mvp_payments.stripe.emails import send_for_event

#: Mailpit's API, as this machine reaches it, and its inbox as a reader opens it.
MAILPIT_API = "http://localhost:8025/api/v1"
MAILPIT_INBOX = "http://devserver:8025"

#: The two seeded customers: one with a name on record, one without.
ALEX = "cus_proto_alex"
NONAME = "cus_proto_noname"


def stamp(days: float) -> int:
    """A Stripe timestamp ``days`` from now."""
    return int((timezone.now() + timedelta(days=days)).timestamp())


def invoice(**fields: Any) -> dict[str, Any]:
    """A paid or failed subscription invoice, as Stripe sends it in an event."""
    base = {
        "object": "invoice",
        "id": "in_proto",
        "customer": ALEX,
        "currency": "eur",
        "number": "4F2A91C0-0007",
        "hosted_invoice_url": "https://invoice.stripe.com/i/acct_demo/test_proto",
        "invoice_pdf": "https://pay.stripe.com/invoice/acct_demo/test_proto/pdf",
        "parent": {"subscription_details": {"subscription": "sub_proto_alex_pro"}},
        "status_transitions": {"paid_at": stamp(0)},
        "total_discount_amounts": [],
        "total_taxes": [],
        "next_payment_attempt": None,
    }
    return base | fields


def line(product: str, amount: int, start: float, end: float, **extra: Any) -> dict:
    """One invoice line for a subscription item, its period ``start``..``end`` days out."""
    proration = extra.pop("proration", False)
    return {
        "amount": amount,
        "quantity": extra.pop("quantity", 1),
        "period": {"start": stamp(start), "end": stamp(end)},
        "parent": {"subscription_item_details": {"proration": proration}},
        "proto_product_name": product,
    }


def trial(**fields: Any) -> dict[str, Any]:
    """A trialing subscription three days from its end, as Stripe sends it."""
    base = {
        "object": "subscription",
        "id": "sub_proto_alex_team",
        "customer": ALEX,
        "status": "trialing",
        "trial_end": stamp(3),
        "cancel_at_period_end": False,
        "cancel_at": None,
        "default_payment_method": "pm_card_visa",
        "trial_settings": {"end_behavior": {"missing_payment_method": "create_invoice"}},
        "proto_product_name": "Team workspace for growing organisations",
        "proto_next_price": {"recurring": {"interval": "month", "interval_count": 1}},
        "proto_upcoming_invoice": {"amount_due": 4900, "currency": "eur"},
    }
    return base | fields


@dataclass(frozen=True)
class State:
    """One email in one state, and the event that sends it."""

    key: str
    email: str
    title: str
    shows: str
    event_type: str
    obj: dict[str, Any]


STATES = [
    State(
        "receipt-renewal",
        "Receipt",
        "A monthly renewal",
        "Named customer, one line, invoice number, links to the invoice and its PDF.",
        "invoice.paid",
        invoice(
            amount_paid=1200,
            subtotal=1200,
            lines={"data": [line("Pro", 1200, 0, 31)]},
        ),
    ),
    State(
        "receipt-no-pdf",
        "Receipt",
        "No PDF from Stripe",
        "The invoice has no PDF address, so only the hosted invoice is linked.",
        "invoice.paid",
        invoice(
            amount_paid=1200,
            subtotal=1200,
            invoice_pdf=None,
            lines={"data": [line("Pro", 1200, 0, 31)]},
        ),
    ),
    State(
        "receipt-plan-switch",
        "Receipt",
        "A switch mid-period, with seats, a discount and VAT",
        "Many lines: credit for unused time, remaining time on five seats of a long "
        "plan name, the next period; subtotal, discount, tax and the total paid.",
        "invoice.paid",
        invoice(
            number="4F2A91C0-0008",
            amount_paid=31929,
            subtotal=28830,
            parent={"subscription_details": {"subscription": "sub_proto_alex_team"}},
            lines={
                "data": [
                    line("Pro", -620, -15, 16, proration=True),
                    line(
                        "Team workspace for growing organisations",
                        3950,
                        -15,
                        16,
                        proration=True,
                    ),
                    line(
                        "Team workspace for growing organisations",
                        25500,
                        16,
                        47,
                        quantity=5,
                    ),
                ]
            },
            total_discount_amounts=[{"amount": 1999}],
            total_taxes=[{"amount": 5098, "proto_label": "VAT (19%)"}],
        ),
    ),
    State(
        "receipt-no-name",
        "Receipt",
        "No name on record, in yen",
        "The customer has no name, so there is no greeting; a zero-decimal currency.",
        "invoice.paid",
        invoice(
            customer=NONAME,
            currency="jpy",
            number="9C1D33E7-0001",
            amount_paid=1200,
            subtotal=1200,
            parent={"subscription_details": {"subscription": "sub_proto_noname"}},
            lines={"data": [line("Starter", 1200, 0, 31)]},
        ),
    ),
    State(
        "failed-will-retry",
        "Payment failed",
        "Stripe will try again",
        "The next attempt's date; the button updates payment details, the note pays now.",
        "invoice.payment_failed",
        invoice(amount_due=1200, next_payment_attempt=stamp(3)),
    ),
    State(
        "failed-final",
        "Payment failed",
        "The last attempt",
        "No further attempts, so the button pays the invoice and the note updates "
        "payment details.",
        "invoice.payment_failed",
        invoice(amount_due=1200, next_payment_attempt=None),
    ),
    State(
        "failed-no-name",
        "Payment failed",
        "No name on record",
        "The will-try-again email without a greeting, in yen.",
        "invoice.payment_failed",
        invoice(
            customer=NONAME,
            currency="jpy",
            number="9C1D33E7-0002",
            amount_due=1200,
            next_payment_attempt=stamp(5),
            parent={"subscription_details": {"subscription": "sub_proto_noname"}},
        ),
    ),
    State(
        "trial-card-on-file",
        "Trial ending",
        "Same plan continues, card on file",
        "The end date, the first payment as Stripe's preview states it, and how often "
        "it bills after that.",
        "customer.subscription.trial_will_end",
        trial(),
    ),
    State(
        "trial-plan-change",
        "Trial ending",
        "Moves to another plan at a new price",
        "A schedule moves the subscription from the trialled plan to another, billed "
        "yearly.",
        "customer.subscription.trial_will_end",
        trial(
            proto_product_name="Pro",
            proto_next_product_name="Team workspace for growing organisations",
            proto_next_price={"recurring": {"interval": "year", "interval_count": 1}},
            proto_upcoming_invoice={"amount_due": 49000, "currency": "eur"},
        ),
    ),
    State(
        "trial-no-payment-method",
        "Trial ending",
        "No payment method, no name",
        "Asks for a payment method and says what Stripe does without one (cancels).",
        "customer.subscription.trial_will_end",
        trial(
            id="sub_proto_noname_pro",
            customer=NONAME,
            default_payment_method=None,
            trial_settings={"end_behavior": {"missing_payment_method": "cancel"}},
            proto_product_name="Pro",
            proto_upcoming_invoice={"amount_due": 1800, "currency": "jpy"},
        ),
    ),
    State(
        "trial-cancelling",
        "Trial ending",
        "Set to cancel",
        "The subscription ends with the trial: nothing will be charged.",
        "customer.subscription.trial_will_end",
        trial(cancel_at_period_end=True),
    ),
]

BY_KEY = {state.key: state for state in STATES}


def event_id(state: State, fresh: bool) -> str:
    """The id of the state's event: a new one, or the last one sent again."""
    counter = f"proto_site_emails:counter:{state.key}"
    if fresh or cache.get(counter) is None:
        cache.set(counter, (cache.get(counter) or 0) + 1, None)
    return f"evt_proto_{state.key}_{cache.get(counter)}"


def deliver(state: State, fresh: bool = True) -> str:
    """Hand the state's event to the emails, as the webhook will.

    Args:
        state: The state to send.
        fresh: A new event when true; otherwise Stripe delivering the last one again.

    Returns:
        What the emails did with it.
    """
    event = stripe.Event.construct_from(
        {
            "id": event_id(state, fresh),
            "object": "event",
            "type": state.event_type,
            "data": {"object": state.obj},
        },
        None,
    )
    return send_for_event(event, tags=[state.key])


def mailpit(path: str, method: str = "GET") -> Any:
    """Ask Mailpit's API, or ``None`` when it does not answer."""
    try:
        with urlopen(Request(f"{MAILPIT_API}{path}", method=method), timeout=3) as r:
            body = r.read()
    except OSError:
        return None
    try:
        return json.loads(body)
    except ValueError:
        return {}


def inbox_link(state: State) -> str | None:
    """The newest message for a state in Mailpit's inbox, or ``None`` when there is none."""
    found = mailpit(f"/search?query={quote('tag:' + state.key)}&limit=1")
    messages = (found or {}).get("messages") or []
    return f"{MAILPIT_INBOX}/view/{messages[0]['ID']}" if messages else None


def clear_inbox() -> None:
    """Delete every message these states sent from Mailpit, and nothing else."""
    mailpit(f"/search?query={quote('tag:site-emails')}", method="DELETE")
