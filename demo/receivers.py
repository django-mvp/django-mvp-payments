"""What the demo does when Stripe reports an event, as an example of a receiver."""

import logging
from typing import Any

from mvp_payments.stripe.models import Customer

logger = logging.getLogger(__name__)


def log_failed_payment(
    sender: type, event: Any, customer: Customer | None, **kwargs: Any
) -> None:
    """Log that a payment failed, once for each event Stripe sends.

    Stripe may send an event more than once, so a project that acts on it, by
    emailing the customer for example, first checks it has not already handled
    ``event.id``. The log names the customer's primary key and nothing of the
    event's body.

    Args:
        sender: ``stripe.Event``.
        event: The verified event.
        customer: The customer the invoice belongs to, or ``None`` when the site
            keeps none.
        **kwargs: The rest of the signal's arguments.
    """
    if event.type != "invoice.payment_failed":
        return
    logger.warning(
        "Payment failed for customer %s (event %s).",
        customer.pk if customer else None,
        event.id,
    )
