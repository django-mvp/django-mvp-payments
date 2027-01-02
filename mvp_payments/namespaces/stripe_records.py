"""The Stripe app's subscriptions, as presentation objects.

Reached through ``apps.get_model`` throughout, never imported (Article XI). What counts
as *current* is the Stripe app's own answer, ``SubscriptionQuerySet.current``, never a
status list of ours (ADR 0003).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from django.apps import apps
from django.contrib.auth.models import AbstractBaseUser

from mvp_payments.money import Money, frequency_words


@dataclass(frozen=True)
class CurrentSubscription:
    """One subscription the Stripe app counts as the person being subscribed.

    Attributes:
        status: The subscription's status, as Stripe reported it.
        name: The name of the product the subscription is for.
        amount: What the subscription costs per billing interval, or ``None`` when its price
            has no fixed amount.
        interval: The billing interval's unit, as Stripe reports it.
        interval_count: How many intervals pass between bills.
        period_start: When the current billing period began, if recorded.
        period_end: When the current billing period ends, if recorded.
    """

    status: str
    name: str
    amount: Money | None
    interval: str
    interval_count: int
    period_start: datetime | None
    period_end: datetime | None

    @property
    def frequency_display(self) -> str:
        """The billing frequency in words, or the raw value where it is not recognised."""
        return frequency_words(self.interval, self.interval_count)


class SubscriptionReader:
    """Reads one person's current subscriptions from the Stripe app."""

    @staticmethod
    def for_user(user: AbstractBaseUser) -> tuple[CurrentSubscription, ...]:
        """Read the person's current subscriptions, in whatever state Stripe reports.

        Args:
            user: The person whose subscriptions to read, who may not be signed in.

        Returns:
            Every current subscription, newest period first. Empty for a person the app
            holds no customer for.
        """
        subscription_model = apps.get_model("mvp_payments_stripe", "Subscription")
        return tuple(
            CurrentSubscription(
                status=subscription.status,
                name=subscription.product_name,
                amount=None
                if subscription.amount is None
                else Money(
                    minor_units=subscription.amount, currency=subscription.currency
                ),
                interval=subscription.interval,
                interval_count=subscription.interval_count,
                period_start=subscription.current_period_start,
                period_end=subscription.current_period_end,
            )
            for subscription in subscription_model.objects.for_user(user).current()
        )

    @staticmethod
    def has_subscribed(user: AbstractBaseUser) -> bool:
        """Say whether any of the person's subscriptions counts as being subscribed.

        The Stripe app's ``SubscriptionQuerySet.subscribed`` answers, so no status is
        named here (ADR 0003). It is narrower than current: a subscription still awaiting
        a payment, or held, is current without counting as subscribed.

        Args:
            user: The person to ask about, who may not be signed in.

        Returns:
            ``True`` when at least one of their subscriptions is subscribed.
        """
        subscription_model = apps.get_model("mvp_payments_stripe", "Subscription")
        return subscription_model.objects.for_user(user).subscribed().exists()
