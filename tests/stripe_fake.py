"""A Stripe that answers from canned JSON, for tests that must never reach the network.

``FakeStripe`` is a ``stripe.HTTPClient``, so the SDK's own request building, error mapping and
response parsing all run. Only the bytes on the wire are replaced. The app's own code is never
mocked: the ``stripe_fake`` fixture in ``conftest.py`` installs this client where
``mvp_payments.stripe.client.client()`` builds its ``StripeClient``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Callable
from urllib.parse import parse_qs, urlsplit

import stripe

#: The signing secret the suite's settings carry.
WEBHOOK_SECRET = "whsec_not_a_real_secret"


class FakeStripe(stripe.HTTPClient):
    """Answers each ``(method, path)`` with a canned response and records every request.

    Attributes:
        requests: Every request received, as ``(method, path, params)``, where ``params``
            holds the query string for a GET and the form body for anything else.
    """

    name = "fake"

    def __init__(self) -> None:
        super().__init__()
        self._routes: dict[tuple[str, str], object] = {}
        self.requests: list[tuple[str, str, dict[str, list[str]]]] = []

    def respond(self, method: str, path: str, body: dict, status: int = 200) -> None:
        """Answer ``method`` on ``path`` with ``body``.

        Args:
            method: The HTTP method, such as ``"GET"``.
            path: The path without host or query string, such as ``"/v1/customers/cus_1"``.
            body: The JSON object to return.
            status: The HTTP status to return it with.
        """
        self._routes[(method, path)] = (json.dumps(body), status)

    def respond_by(self, method: str, path: str, build: Callable[[dict], dict]) -> None:
        """Answer ``method`` on ``path`` with a body built from the request's
        parameters.

        Args:
            method: The HTTP method, such as ``"POST"``.
            path: The path without host or query string.
            build: Called with the parsed parameters, each name mapped to its values,
                and returns the JSON object to answer with.
        """
        self._routes[(method, path)] = build

    def respond_with_list(self, path: str, objects: list[dict]) -> None:
        """Answer a GET on ``path`` with one complete page of ``objects``.

        Args:
            path: The list endpoint's path, such as ``"/v1/subscriptions"``.
            objects: The Stripe objects the list holds.
        """
        self.respond(
            "GET",
            path,
            {"object": "list", "data": objects, "has_more": False, "url": path},
        )

    def respond_with_pages(self, path: str, pages: list[list[dict]]) -> None:
        """Answer consecutive GETs on ``path`` with consecutive pages of a list.

        Every page but the last says more follow, so the SDK's auto-paging asks again. A
        request past the last page repeats it.

        Args:
            path: The list endpoint's path, such as ``"/v1/prices"``.
            pages: The Stripe objects each page holds, in order.
        """
        self._routes[("GET", path)] = [
            (
                json.dumps(
                    {
                        "object": "list",
                        "data": objects,
                        "has_more": number < len(pages) - 1,
                        "url": path,
                    }
                ),
                200,
            )
            for number, objects in enumerate(pages)
        ]

    def respond_in_turn(
        self, method: str, path: str, responses: list[tuple[dict, int]]
    ) -> None:
        """Answer consecutive requests to ``method`` on ``path`` with consecutive responses.

        A request past the last response repeats it.

        Args:
            method: The HTTP method.
            path: The path without host or query string.
            responses: The JSON object and HTTP status to return, in order.
        """
        self._routes[(method, path)] = [
            (json.dumps(body), status) for body, status in responses
        ]

    def respond_with_error(
        self, method: str, path: str, code: str, status: int = 404
    ) -> None:
        """Answer ``method`` on ``path`` with a Stripe error body.

        Args:
            method: The HTTP method.
            path: The path without host or query string.
            code: Stripe's error code, such as ``"resource_missing"``.
            status: The HTTP status to return it with.
        """
        self.respond(
            method,
            path,
            {
                "error": {
                    "type": "invalid_request_error",
                    "code": code,
                    "message": f"canned {code}",
                }
            },
            status,
        )

    def respond_with_message_echoing(self, method: str, path: str, echoed: str) -> None:
        """Answer ``method`` on ``path`` with an authentication error that quotes ``echoed``.

        Stripe's real message for a bad key repeats part of it, which is how a secret ends up
        in a log if the whole message is logged.

        Args:
            method: The HTTP method.
            path: The path without host or query string.
            echoed: The text the message quotes.
        """
        self.respond(
            method,
            path,
            {
                "error": {
                    "type": "invalid_request_error",
                    "message": f"Invalid API Key provided: {echoed}",
                }
            },
            401,
        )

    def become_unreachable(self, method: str, path: str) -> None:
        """Make ``method`` on ``path`` fail as if Stripe could not be reached.

        Args:
            method: The HTTP method.
            path: The path without host or query string.
        """
        self._routes[(method, path)] = stripe.APIConnectionError("canned outage")

    def paths(self, method: str | None = None) -> list[str]:
        """List the paths requested, in order.

        Args:
            method: Only requests with this method, or all when ``None``.

        Returns:
            The request paths.
        """
        return [path for m, path, _ in self.requests if method in (None, m)]

    def request(self, method, url, headers, post_data=None, *, _usage=None):
        """Return the canned response for the request, recording it first.

        Args:
            method: The HTTP method.
            url: The full URL the SDK built.
            headers: The request headers.
            post_data: The form body of a non-GET request.
            _usage: Unused. The SDK's telemetry hint.

        Returns:
            The body, status and headers, as the SDK expects them.

        Raises:
            AssertionError: When no response was canned for the request.
            stripe.APIConnectionError: When the route was made unreachable.
        """
        method = method.upper()
        parts = urlsplit(url)
        params = parse_qs(parts.query if method == "GET" else post_data or "")
        self.requests.append((method, parts.path, params))
        canned = self._routes.get((method, parts.path))
        if canned is None:
            raise AssertionError(f"no canned Stripe response for {method} {parts.path}")
        if isinstance(canned, Exception):
            raise canned
        if callable(canned):
            return json.dumps(canned(params)), 200, {}
        if isinstance(canned, list):
            asked = sum(
                1 for m, p, _ in self.requests if (m, p) == (method, parts.path)
            )
            canned = canned[min(asked, len(canned)) - 1]
        body, status = canned
        return body, status, {}


def sign_webhook(
    payload: str, secret: str = WEBHOOK_SECRET, timestamp: int | None = None
) -> str:
    """Sign a webhook payload exactly as Stripe documents.

    Args:
        payload: The raw request body.
        secret: The signing secret.
        timestamp: When it was signed, in epoch seconds. Defaults to now.

    Returns:
        The value for the ``Stripe-Signature`` header.
    """
    signed_at = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(
        secret.encode(), f"{signed_at}.{payload}".encode(), hashlib.sha256
    ).hexdigest()
    return f"t={signed_at},v1={digest}"


def customer_payload(stripe_id: str, **extra) -> dict:
    """Build a Stripe customer object.

    Args:
        stripe_id: The customer's identifier.
        **extra: Fields to add or override.

    Returns:
        The object as Stripe returns it.
    """
    return {"id": stripe_id, "object": "customer", "email": None, **extra}


def product_payload(stripe_id: str, name: str) -> dict:
    """Build a Stripe product object.

    Args:
        stripe_id: The product's identifier.
        name: The product's name.

    Returns:
        The object as Stripe returns it.
    """
    return {"id": stripe_id, "object": "product", "name": name}


def price_payload(
    stripe_id: str,
    product: dict,
    *,
    unit_amount: int | None = 2000,
    currency: str = "usd",
    interval: str = "month",
    interval_count: int = 1,
    billing_scheme: str = "per_unit",
    usage_type: str = "licensed",
) -> dict:
    """Build a Stripe recurring price with its product expanded.

    Args:
        stripe_id: The price's identifier.
        product: The expanded product object.
        unit_amount: The amount in the minor unit, or ``None`` for a tiered price.
        currency: The lower-case currency code.
        interval: The billing interval unit.
        interval_count: How many intervals between bills.
        billing_scheme: ``per_unit`` or ``tiered``.
        usage_type: ``licensed`` or ``metered``.

    Returns:
        The object as Stripe returns it from the price list.
    """
    return {
        "id": stripe_id,
        "object": "price",
        "active": True,
        "type": "recurring",
        "billing_scheme": billing_scheme,
        "unit_amount": unit_amount,
        "currency": currency,
        "recurring": {
            "interval": interval,
            "interval_count": interval_count,
            "usage_type": usage_type,
        },
        "product": product,
    }


def subscription_payload(
    stripe_id: str,
    customer: str,
    *,
    status: str = "active",
    price_id: str = "price_1",
    product: str = "prod_1",
    amount: int | None = 2000,
    currency: str = "usd",
    interval: str = "month",
    interval_count: int = 1,
    period_start: int = 1_790_000_000,
    period_end: int = 1_792_592_000,
    cancel_at_period_end: bool = False,
    ended_at: int | None = None,
    trial_end: int | None = None,
    cancel_at: int | None = None,
    schedule: str | None = None,
    default_payment_method: str | None = None,
    default_source: str | None = None,
    trial_settings: dict | None = None,
) -> dict:
    """Build a Stripe subscription object in the API version the app is written against.

    The billing period sits on the first item, not on the subscription.

    Args:
        stripe_id: The subscription's identifier.
        customer: The owning customer's identifier.
        status: The status Stripe reports.
        price_id: The price's identifier.
        product: The price's product identifier, unexpanded.
        amount: The price's unit amount in the minor unit, or ``None``.
        currency: The lower-case currency code.
        interval: The billing interval unit.
        interval_count: How many intervals between bills.
        period_start: The period's start, in epoch seconds.
        period_end: The period's end, in epoch seconds.
        cancel_at_period_end: Whether it ends when the period does.
        ended_at: When it ended, in epoch seconds, or ``None``.
        trial_end: When the trial ends, in epoch seconds, or ``None``.
        cancel_at: When it is set to end, in epoch seconds, or ``None``.
        schedule: The identifier of the schedule that manages it, or ``None``.
        default_payment_method: The payment method it bills, or ``None``.
        default_source: The legacy source it bills, or ``None``.
        trial_settings: What Stripe does when the trial ends without a payment
            method, or ``None`` for Stripe's own default.

    Returns:
        The object as Stripe returns it.
    """
    return {
        "id": stripe_id,
        "object": "subscription",
        "customer": customer,
        "status": status,
        "cancel_at_period_end": cancel_at_period_end,
        "ended_at": ended_at,
        "trial_end": trial_end,
        "cancel_at": cancel_at,
        "schedule": schedule,
        "default_payment_method": default_payment_method,
        "default_source": default_source,
        "trial_settings": trial_settings
        or {"end_behavior": {"missing_payment_method": "create_invoice"}},
        "items": {
            "object": "list",
            "has_more": False,
            "url": f"/v1/subscription_items?subscription={stripe_id}",
            "data": [
                {
                    "id": f"si_{stripe_id}",
                    "object": "subscription_item",
                    "current_period_start": period_start,
                    "current_period_end": period_end,
                    "price": {
                        "id": price_id,
                        "object": "price",
                        "currency": currency,
                        "unit_amount": amount,
                        "product": product,
                        "recurring": {
                            "interval": interval,
                            "interval_count": interval_count,
                        },
                    },
                }
            ],
        },
    }


def invoice_line_payload(
    stripe_id: str,
    amount: int,
    *,
    product: str = "prod_1",
    period_start: int = 1_790_000_000,
    period_end: int = 1_792_592_000,
    quantity: int = 1,
    proration: bool = False,
) -> dict:
    """Build one line of a Stripe invoice.

    Args:
        stripe_id: The line's identifier.
        amount: The line's amount in the currency's minor unit, negative for a credit.
        product: The price's product identifier, unexpanded.
        period_start: The period the line covers, from, in epoch seconds.
        period_end: The period the line covers, to, in epoch seconds.
        quantity: How many seats or units the line bills.
        proration: Whether the line is a proration.

    Returns:
        The object as Stripe returns it.
    """
    return {
        "id": stripe_id,
        "object": "line_item",
        "amount": amount,
        "quantity": quantity,
        "period": {"start": period_start, "end": period_end},
        "pricing": {"type": "price_details", "price_details": {"product": product}},
        "parent": {
            "type": "subscription_item_details",
            "subscription_item_details": {"proration": proration},
        },
    }


def invoice_payload(
    stripe_id: str,
    customer: str,
    *,
    subscription: str | None = "sub_1",
    number: str | None = "INV-0001",
    currency: str = "usd",
    status: str = "paid",
    amount_due: int = 2000,
    amount_paid: int = 2000,
    subtotal: int = 2000,
    total: int = 2000,
    starting_balance: int = 0,
    paid_at: int | None = 1_790_000_100,
    next_payment_attempt: int | None = None,
    lines: list[dict] | None = None,
    has_more_lines: bool = False,
    total_discount_amounts: list[dict] | None = None,
    total_taxes: list[dict] | None = None,
) -> dict:
    """Build a Stripe invoice in the API version the app is written against.

    The subscription an invoice bills sits under ``parent``, and a line's product
    under its ``pricing``.

    Args:
        stripe_id: The invoice's identifier.
        customer: The owning customer's identifier.
        subscription: The subscription it bills, or ``None`` for a one-off invoice.
        number: The invoice number, or ``None`` for a draft.
        currency: The lower-case currency code.
        status: The status Stripe reports.
        amount_due: What was due, in the minor unit.
        amount_paid: What was paid, in the minor unit.
        subtotal: The total before discounts and tax.
        total: The total after discounts and tax, before a credit balance.
        starting_balance: The customer's balance when the invoice was finalised.
        paid_at: When it was paid, in epoch seconds, or ``None``.
        next_payment_attempt: When Stripe tries again, in epoch seconds, or ``None``.
        lines: The lines, or one line for the amount paid when left out.
        has_more_lines: Whether Stripe holds further lines than ``lines``.
        total_discount_amounts: The discounts taken off, each with an ``amount``.
        total_taxes: The taxes, each with an ``amount`` and ``tax_rate_details``.

    Returns:
        The object as Stripe returns it.
    """
    parent = (
        {
            "type": "subscription_details",
            "subscription_details": {"subscription": subscription},
        }
        if subscription
        else None
    )
    return {
        "id": stripe_id,
        "object": "invoice",
        "customer": customer,
        "number": number,
        "currency": currency,
        "status": status,
        "amount_due": amount_due,
        "amount_paid": amount_paid,
        "subtotal": subtotal,
        "total": total,
        "starting_balance": starting_balance,
        "hosted_invoice_url": f"https://invoice.stripe.com/i/{stripe_id}",
        "invoice_pdf": f"https://pay.stripe.com/invoice/{stripe_id}/pdf",
        "status_transitions": {"paid_at": paid_at},
        "next_payment_attempt": next_payment_attempt,
        "parent": parent,
        "lines": {
            "object": "list",
            "has_more": has_more_lines,
            "url": f"/v1/invoices/{stripe_id}/lines",
            "data": lines
            if lines is not None
            else [invoice_line_payload(f"il_{stripe_id}", amount_paid)],
        },
        "total_discount_amounts": total_discount_amounts or [],
        "total_taxes": total_taxes or [],
    }


def card_charge_payload(
    stripe_id: str,
    *,
    brand: str = "visa",
    last4: str = "4242",
    status: str = "succeeded",
    method_type: str = "card",
) -> dict:
    """Build a Stripe charge taken from a card.

    Args:
        stripe_id: The charge's identifier.
        brand: The card's brand, as Stripe names it.
        last4: The card number's last four digits.
        status: The charge's status.
        method_type: The kind of payment method, ``card`` unless testing another.

    Returns:
        The object as Stripe returns it.
    """
    details: dict = {"type": method_type}
    if method_type == "card":
        details["card"] = {"brand": brand, "last4": last4}
    return {
        "id": stripe_id,
        "object": "charge",
        "status": status,
        "payment_method_details": details,
    }


def declined_intent_payload(
    stripe_id: str, *, code: str = "card_declined", decline_code: str | None = None
) -> dict:
    """Build a Stripe payment intent whose last attempt was declined.

    Args:
        stripe_id: The payment intent's identifier.
        code: The error's code.
        decline_code: The issuer's reason for a declined card, or ``None``.

    Returns:
        The object as Stripe returns it.
    """
    return {
        "id": stripe_id,
        "object": "payment_intent",
        "status": "requires_payment_method",
        "last_payment_error": {
            "type": "card_error",
            "code": code,
            "decline_code": decline_code,
        },
    }


def invoice_payment_payload(
    stripe_id: str,
    invoice: str,
    *,
    payment_intent: dict | None = None,
    charge: dict | None = None,
    status: str = "paid",
) -> dict:
    """Build one of the payments Stripe lists against an invoice, with what is behind it
    expanded.

    Args:
        stripe_id: The invoice payment's identifier.
        invoice: The invoice it is for.
        payment_intent: The payment intent behind it, expanded.
        charge: The charge behind it, for a payment with no payment intent.
        status: The invoice payment's status.

    Returns:
        The object as Stripe returns it.
    """
    return {
        "id": stripe_id,
        "object": "invoice_payment",
        "invoice": invoice,
        "status": status,
        "payment": {
            "type": "payment_intent" if payment_intent is not None else "charge",
            "payment_intent": payment_intent,
            "charge": charge,
        },
    }


def checkout_session_payload(
    stripe_id: str,
    *,
    client_reference_id: str | None,
    customer: str | None,
    mode: str = "subscription",
) -> dict:
    """Build a Stripe Checkout Session object.

    Args:
        stripe_id: The session's identifier.
        client_reference_id: The reference the page passed through checkout.
        customer: The customer the purchase created or used.
        mode: The session's mode.

    Returns:
        The object as Stripe returns it.
    """
    return {
        "id": stripe_id,
        "object": "checkout.session",
        "mode": mode,
        "client_reference_id": client_reference_id,
        "customer": customer,
    }


def event_payload(event_type: str, data_object: dict, stripe_id: str = "evt_1") -> str:
    """Build a webhook body.

    Args:
        event_type: The event's type, such as ``"customer.subscription.updated"``.
        data_object: The object the event carries.
        stripe_id: The event's identifier.

    Returns:
        The JSON text Stripe would send.
    """
    return json.dumps(
        {
            "id": stripe_id,
            "object": "event",
            "type": event_type,
            "api_version": "2026-09-30.endive",
            "data": {"object": data_object},
        }
    )
