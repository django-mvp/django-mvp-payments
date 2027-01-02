"""What the plans components need to draw the plans for one reader.

The prices come from the Stripe app's catalogue, reached through the app registry because
the interface never imports a provider app (Article XI).
"""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from django.apps import apps
from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.http import HttpRequest
from django.shortcuts import resolve_url
from django.urls import reverse
from django.utils.translation import gettext

from mvp_payments.contributions import APP_NAMESPACE
from mvp_payments.money import frequency_words, interval_key


class PlanChoices:
    """The prices on offer, and how this reader can buy each one.

    Attributes:
        ID_PREFIX: The start of every id the plans components write when no prefix is
            given, which the sign-in return anchors a card by.
    """

    ID_PREFIX = "mvp-payments"

    @staticmethod
    def interval_key(price: dict[str, Any]) -> str:
        """Name a price's billing frequency with one string.

        Args:
            price: A price as the catalogue returns it.

        Returns:
            The unit and the count, such as ``month_1``.
        """
        recurring = price["recurring"]
        return interval_key(recurring["interval"], recurring["interval_count"])

    @classmethod
    def sign_in_url(cls, return_to: str, price_id: str) -> str:
        """Build the address that signs someone in and returns them to their plan.

        The sign-in address is the project's ``LOGIN_URL``, which may carry a query of
        its own, with ``next`` merged into it.

        Args:
            return_to: The plans page the person chose on, as a path or an address on
                this site. A query it already has is kept.
            price_id: The price they picked, which the page selects when they return.

        Returns:
            The sign-in address, whose ``next`` is ``return_to`` with ``plan`` set to
            the price and the price's card as the anchor.
        """
        parts = urlsplit(return_to)
        query = [(k, v) for k, v in parse_qsl(parts.query) if k != "plan"]
        if price_id:
            query.append(("plan", price_id))
        target = urlunsplit(
            parts._replace(
                query=urlencode(query),
                fragment=f"{cls.ID_PREFIX}-{price_id}" if price_id else parts.fragment,
            )
        )
        return redirect_to_login(target, settings.LOGIN_URL).url

    @staticmethod
    def interval_label(price: dict[str, Any]) -> str:
        """Name a price's billing frequency as a switch label.

        Args:
            price: A price as the catalogue returns it.

        Returns:
            Monthly, Yearly or similar for a count of one, the frequency in words
            otherwise, and the raw interval where it is not recognised.
        """
        recurring = price["recurring"]
        if recurring["interval_count"] == 1:
            labels = {
                "day": gettext("Daily"),
                "week": gettext("Weekly"),
                "month": gettext("Monthly"),
                "year": gettext("Yearly"),
            }
            return str(labels.get(recurring["interval"], recurring["interval"]))
        return frequency_words(
            recurring["interval"], recurring["interval_count"]
        ).capitalize()

    @classmethod
    def intervals(
        cls, prices: list[dict[str, Any]], billing_days: dict[str, int]
    ) -> list[dict[str, str]]:
        """List the distinct billing frequencies on offer, shortest first.

        Args:
            prices: The prices on offer.
            billing_days: How long one interval of each unit bills for, which is the
                catalogue's own table so the switch and the cards agree on order.

        Returns:
            One ``key`` and ``label`` for each frequency.
        """
        shortest_first = sorted(
            prices,
            key=lambda price: (
                billing_days.get(price["recurring"]["interval"], 0)
                * price["recurring"]["interval_count"]
            ),
        )
        distinct = {cls.interval_key(price): price for price in shortest_first}
        return [
            {"key": key, "label": cls.interval_label(price)}
            for key, price in distinct.items()
        ]

    @classmethod
    def for_request(cls, request: HttpRequest) -> dict[str, Any]:
        """Gather everything the plans components read, for the person making this request.

        Args:
            request: The request the plans are drawn for.

        Returns:
            ``prices`` (``None`` when the catalogue cannot be read, including when the
            Stripe app is not installed; each price carries ``sign_in_url``, where
            someone not signed in is sent to choose it), ``intervals`` and
            ``first_interval`` for the frequency switch, ``held`` (the price ids the
            signed-in person currently subscribes to), ``ready`` (the price picked
            before signing in), ``signed_in`` and the addresses ``login_url``,
            ``checkout_url`` and ``subscriptions_url``, with ``return_to``, the page
            the plans are on, and ``id_prefix``, the start of the ids the components
            write when given no prefix of their own.
        """
        stripe_app: Any = (
            apps.get_app_config("mvp_payments_stripe")
            if apps.is_installed("mvp_payments.stripe")
            else None
        )
        prices = stripe_app.catalogue.prices() if stripe_app else None
        intervals = cls.intervals(
            prices or [], stripe_app.catalogue.BILLING_DAYS if stripe_app else {}
        )
        ready = request.GET.get("plan", "")
        first_interval = intervals[0]["key"] if intervals else ""
        for price in prices or []:
            if price["id"] == ready:
                first_interval = cls.interval_key(price)
        held: list[str] = []
        user = request.user
        if stripe_app and user.is_authenticated:
            subscription_model = apps.get_model("mvp_payments_stripe", "Subscription")
            held = list(
                subscription_model.objects.for_user(user)
                .current()
                .values_list("price_id", flat=True)
            )
        return {
            "prices": prices
            and [
                {**price, "sign_in_url": cls.sign_in_url(request.path, price["id"])}
                for price in prices
            ],
            "intervals": intervals,
            "first_interval": first_interval,
            "held": held,
            "ready": ready,
            "signed_in": user.is_authenticated,
            "login_url": resolve_url(settings.LOGIN_URL),
            "checkout_url": (
                reverse(f"{APP_NAMESPACE}:stripe-checkout") if stripe_app else ""
            ),
            "subscriptions_url": (
                reverse(f"{APP_NAMESPACE}:stripe-subscription") if stripe_app else ""
            ),
            "return_to": request.path,
            "id_prefix": cls.ID_PREFIX,
        }
