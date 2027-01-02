"""The local copy of a user's Stripe customer and their subscriptions.

Rows are written only from what Stripe reports (Article XI), never by hand.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import stripe
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractBaseUser, AbstractUser, AnonymousUser
from django.db import IntegrityError, models, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.translation import gettext_lazy as _
from django.views.decorators.debug import sensitive_variables
from stripe.params import CustomerCreateParams
from stripe.params.billing_portal import (
    SessionCreateParams,
    SessionCreateParamsFlowData,
)
from stripe.params.checkout import SessionCreateParams as CheckoutSessionCreateParams

from .catalogue import Catalogue
from .client import client, is_missing

logger = logging.getLogger(__name__)

#: Keys the HMAC of a checkout reference to this app, so a signature made for another purpose
#: from the same SECRET_KEY can never pass as one.
REFERENCE_SALT = "mvp_payments.stripe.client_reference"


class Customer(models.Model):
    """The Stripe customer tied to one user.

    Attributes:
        user: The user the customer belongs to.
        stripe_id: Stripe's identifier for the customer.
        created: When the customer was first recorded here.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="stripe_customer",
        verbose_name=_("user"),
        help_text=_("The user this Stripe customer belongs to."),
    )
    stripe_id = models.CharField(
        _("Stripe ID"),
        max_length=255,
        unique=True,
        help_text=_("Stripe's identifier for the customer, such as cus_123."),
    )
    created = models.DateTimeField(
        _("created"),
        auto_now_add=True,
        help_text=_("When the customer was first recorded here."),
    )

    class Meta:
        verbose_name = _("Stripe customer")
        verbose_name_plural = _("Stripe customers")

    def __str__(self) -> str:
        """Name the customer by Stripe's identifier for it."""
        return self.stripe_id

    @classmethod
    def for_user(cls, user: AbstractBaseUser | AnonymousUser) -> Customer | None:
        """Find the customer tied to a user.

        Args:
            user: The user, who may be anonymous or not yet saved.

        Returns:
            The user's customer, or ``None`` when they have none or are not signed in.
        """
        if not user.is_authenticated or user.pk is None:
            return None
        return cls.objects.filter(user=user).first()

    @classmethod
    def client_reference(cls, user: AbstractUser) -> str:
        """Build the reference a page hands to Stripe's checkout for a signed-in user.

        Stripe carries it through checkout and returns it on the completed session, which is
        how a purchase is tied to a user. It is signed, so that a session created with
        someone else's primary key ties nothing to them.

        Args:
            user: The signed-in user.

        Returns:
            The user's primary key and an HMAC of it, joined by ``_``. It holds only letters,
            digits and underscores, which is all Stripe accepts.
        """
        return f"{user.pk}_{cls.signature(user.pk)}"

    @staticmethod
    def signature(pk: int | str, secret: str | bytes | None = None) -> str:
        """Sign a user's primary key for a checkout reference.

        Args:
            pk: The user's primary key.
            secret: The key to sign with, the project's ``SECRET_KEY`` when ``None``.

        Returns:
            An HMAC-SHA256 of the primary key under the secret and this app's salt, in hex.
        """
        return salted_hmac(
            REFERENCE_SALT, str(pk), secret=secret, algorithm="sha256"
        ).hexdigest()

    @classmethod
    def verifies(cls, pk: int | str, presented: str) -> bool:
        """Say whether a reference's signature was made for this primary key.

        A checkout can stay open for a day, so a signature made before ``SECRET_KEY`` was
        rotated still verifies while the old key is in ``SECRET_KEY_FALLBACKS``.

        Args:
            pk: The primary key the reference names.
            presented: The signature the reference carries.

        Returns:
            Whether the signature matches under ``SECRET_KEY`` or any of its fallbacks.
        """
        return any(
            constant_time_compare(presented, cls.signature(pk, secret))
            for secret in [settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS]
        )

    @classmethod
    def from_checkout(cls, session_id: str) -> Customer | None:
        """Tie the customer of a completed checkout to the user who started it.

        Args:
            session_id: Stripe's identifier for the Checkout Session.

        Returns:
            The customer to sync: the one this user already has when it is the same, or a new
            one. ``None`` when the session is not a subscription checkout, carries no
            customer, carries no reference that verifies, names no existing user, or would give
            the user a second customer, or take over one that belongs to another user.

        Raises:
            stripe.StripeError: When Stripe could not be asked, or refused.
        """  # noqa: DOC502
        session = client().v1.checkout.sessions.retrieve(session_id)
        if session.mode != "subscription" or not session.client_reference_id:
            return None
        stripe_id = session.customer
        if not stripe_id:
            return None
        parts = session.client_reference_id.rpartition("_")
        pk, presented = parts[0], parts[2]
        if not cls.verifies(pk, presented):
            return None
        user = get_user_model().objects.filter(pk=pk).first()
        if user is None:
            return None
        existing = cls.objects.filter(user=user).first()
        if existing is not None:
            if existing.stripe_id == stripe_id:
                return existing
            logger.error(
                "Checkout %s names Stripe customer %s for user %s, who already has %s.",
                session_id,
                stripe_id,
                user.pk,
                existing.stripe_id,
            )
            return None
        if cls.objects.filter(stripe_id=stripe_id).exists():
            logger.error(
                "Checkout %s names Stripe customer %s for user %s, but it belongs to another user.",
                session_id,
                stripe_id,
                user.pk,
            )
            return None
        try:
            with transaction.atomic():
                return cls.objects.create(user=user, stripe_id=stripe_id)
        except IntegrityError:
            # The webhook and the return view both tie a first purchase, and the other won.
            return cls.objects.filter(user=user, stripe_id=stripe_id).first()

    @classmethod
    def start_checkout(
        cls, user: AbstractUser, price_id: str, success_url: str, cancel_url: str
    ) -> str:
        """Ask Stripe for a subscription Checkout Session for a signed-in user.

        The session carries the user's signed reference (ADR 0011), so the purchase can be
        tied back to them. It is always for the user's own customer, made first when they have
        none (ADR 0015), so a second checkout can never make a second customer that holds a
        subscription the site does not know about. A customer Stripe no longer has is synced
        away, and the session asked for again for a new one.

        Args:
            user: The signed-in user.
            price_id: Stripe's identifier for the price to subscribe to.
            success_url: Where Stripe sends the reader after paying. Stripe replaces
                ``{CHECKOUT_SESSION_ID}`` in it.
            cancel_url: Where Stripe sends the reader if they leave.

        Returns:
            The address of Stripe's hosted checkout page, which the reader is sent to.

        Raises:
            stripe.StripeError: When Stripe could not be asked, or refused.
        """  # noqa: DOC503
        customer = cls.for_user(user) or cls.make_for(user)
        params: CheckoutSessionCreateParams = {
            "mode": "subscription",
            "line_items": [{"price": price_id, "quantity": 1}],
            "client_reference_id": cls.client_reference(user),
            "customer": customer.stripe_id,
            "allow_promotion_codes": True,
            "success_url": success_url,
            "cancel_url": cancel_url,
        }
        try:
            return cls.checkout_url(params)
        except stripe.InvalidRequestError as error:
            gone = is_missing(error) and error.param in (None, "customer")
            if not gone:
                raise
            customer.sync()
            if cls.objects.filter(pk=customer.pk).exists():
                raise
        params["customer"] = cls.make_for(user).stripe_id
        return cls.checkout_url(params)

    @classmethod
    def make_for(cls, user: AbstractUser) -> Customer:
        """Ask Stripe to make a customer for a user who has none, and record it.

        Two checkouts started at once can both make one. The first recorded is the
        user's, and the other is deleted at Stripe. When Stripe will not delete it, it
        stays there with nothing bought on it, and the failure is logged by its type
        alone.

        Stripe is also given the user's primary key as the customer's `user_pk`
        metadata, so a customer can be traced back to its user from Stripe's side.
        Email is never used to match a customer to a user (ADR 0011).

        Args:
            user: The signed-in user. Their email address, if they have one, is given to Stripe.

        Returns:
            The user's customer.

        Raises:
            stripe.StripeError: When Stripe could not be asked, or refused. Nothing is recorded.
        """  # noqa: DOC502
        params: CustomerCreateParams = {"metadata": {"user_pk": str(user.pk)}}
        if user.email:
            params["email"] = user.email
        stripe_client = client()
        made = stripe_client.v1.customers.create(params=params)
        customer, _ = cls.objects.get_or_create(
            user=user, defaults={"stripe_id": made.id}
        )
        if customer.stripe_id != made.id:
            try:
                stripe_client.v1.customers.delete(made.id)
            except stripe.StripeError as error:
                logger.warning(
                    "Customer %s, made by a lost race for user %s, not deleted: %s.",
                    made.id,
                    user.pk,
                    type(error).__name__,
                )
        return customer

    @staticmethod
    def checkout_url(params: CheckoutSessionCreateParams) -> str:
        """Create a Checkout Session and give the address of its hosted page.

        Args:
            params: What to ask Stripe for.

        Returns:
            The address of Stripe's checkout page.

        Raises:
            stripe.StripeError: When Stripe could not be asked, refused, or sent no address.
        """  # noqa: DOC503
        url = client().v1.checkout.sessions.create(params=params).url
        if url is None:
            raise stripe.APIError("Stripe sent no checkout address.")
        return url

    def portal_url(
        self, return_url: str, flow_data: SessionCreateParamsFlowData | None = None
    ) -> str:
        """Ask Stripe for a billing-portal session for this customer.

        Args:
            return_url: Where Stripe sends the reader when they leave the portal.
            flow_data: A Stripe portal flow to open on, or ``None`` for the portal's home.

        Returns:
            The address of the portal session, which the reader is sent to.

        Raises:
            stripe.StripeError: When Stripe could not be asked, or refused.
        """  # noqa: DOC502
        params: SessionCreateParams = {
            "customer": self.stripe_id,
            "return_url": return_url,
        }
        if flow_data is not None:
            params["flow_data"] = flow_data
        return client().v1.billing_portal.sessions.create(params=params).url

    def plan_change_flow(self, return_url: str) -> SessionCreateParamsFlowData | None:
        """Describe the portal flow that changes this customer's one subscription.

        Args:
            return_url: Where Stripe sends the reader once the change is done.

        Returns:
            The flow for the customer's subscription, or ``None`` unless their one
            current subscription is subscribed. The subscriptions page lists every
            current subscription, so with several the portal's home lets them pick,
            even when only one of them could be changed; with none subscribed there is
            nothing to change.
        """
        current = list(self.subscriptions.current()[:2])
        subscribed = list(self.subscriptions.subscribed()[:2])
        if len(current) != 1 or subscribed != current:
            return None
        return {
            "type": "subscription_update",
            "subscription_update": {"subscription": subscribed[0].stripe_id},
            "after_completion": {
                "type": "redirect",
                "redirect": {"return_url": return_url},
            },
        }

    def erase(self) -> None:
        """Delete this customer at Stripe, then here.

        Stripe cancels a deleted customer's subscriptions at once, so nothing more is billed.
        The row and its subscriptions are deleted only once Stripe has reported the customer
        deleted, or that it no longer has it.

        Raises:
            stripe.StripeError: When Stripe could not be asked, or refused. Nothing changes.
                It names the kind of error and never carries Stripe's message, which can
                repeat part of a key, because whoever deletes an account may log it.
        """
        try:
            client().v1.customers.delete(self.stripe_id)
        except stripe.StripeError as error:
            if not is_missing(error):
                raise stripe.StripeError(
                    f"Stripe did not delete customer {self.stripe_id}: "
                    f"{type(error).__name__}."
                ) from None
        self.delete()

    @sensitive_variables("remote", "remote_subscriptions", "listed")
    def sync(self, *, forget_missing: bool = True) -> bool:
        """Bring this customer's subscriptions into step with what Stripe holds now.

        The only place subscription rows are written (Article XI). Stripe is asked
        first, with no lock and no transaction held: the customer, the subscriptions,
        and the name of each product the catalogue does not already hold. Then the
        customer's row is locked, the subscriptions are listed once more and written, so
        two webhooks for one customer cannot write an older state over a newer one and
        the lock is never held across a slow call. When Stripe no longer has the
        customer, the row and its subscriptions are deleted, unless the caller asked
        otherwise. Rows Stripe did not return are deleted.

        Each subscription's price and billing period are read from its first item.
        Stripe's checkout creates subscriptions with exactly one item, and a project
        that builds subscriptions with several has outgrown this app (ADR 0010). A
        subscription that lacks a field the app reads is logged and left as it was, and
        the others are still written.

        Stripe answers that it has no such customer both when it deleted the customer
        and when the secret key belongs to another account or mode, and the two cannot
        be told apart from one answer. A caller that syncs many customers passes
        `forget_missing=False`, so that nothing is deleted until it has seen every
        answer.

        A product's name is read when its subscription is synced, so a rename at Stripe
        reaches an existing subscription the next time its customer is synced.

        Args:
            forget_missing: Whether to delete the customer and its subscriptions when
                Stripe answers that it has no such customer. When `False`, that answer
                changes nothing. A customer Stripe reports as deleted is always
                forgotten.

        Returns:
            `False` when `forget_missing` is `False` and Stripe answered that it has
            no such customer. `True` otherwise.

        Raises:
            stripe.StripeError: When Stripe could not be asked, or refused. Nothing changes.
        """  # noqa: DOC503
        if not Customer.objects.filter(pk=self.pk).exists():
            return True
        stripe_client = client()
        try:
            remote = stripe_client.v1.customers.retrieve(self.stripe_id)
        except stripe.InvalidRequestError as error:
            if not is_missing(error):
                raise
            if not forget_missing:
                return False
            Customer.objects.filter(pk=self.pk).delete()
            return True
        if getattr(remote, "deleted", False):
            Customer.objects.filter(pk=self.pk).delete()
            return True
        product_names = self.product_names(stripe_client)

        with transaction.atomic():
            try:
                customer = Customer.objects.select_for_update().get(pk=self.pk)
            except Customer.DoesNotExist:
                return True
            listed = stripe_client.v1.subscriptions.list(
                params={"customer": customer.stripe_id, "status": "all", "limit": 100}
            )
            remote_subscriptions = list(listed.auto_paging_iter())
            for subscription in remote_subscriptions:
                try:
                    defaults = customer.subscription_fields(
                        subscription, product_names, stripe_client
                    )
                except (KeyError, IndexError, TypeError) as error:
                    logger.error(  # noqa: TRY400
                        "Could not read Stripe subscription %s: %s: %s.",
                        subscription["id"],
                        type(error).__name__,
                        error,
                    )
                    continue
                Subscription.objects.update_or_create(
                    stripe_id=subscription["id"], defaults=defaults
                )
            customer.subscriptions.exclude(
                stripe_id__in=[
                    subscription["id"] for subscription in remote_subscriptions
                ]
            ).delete()
        return True

    @sensitive_variables()
    def product_names(self, stripe_client: stripe.StripeClient) -> dict[str, str]:
        """Name every product this customer's subscriptions are for, unlocked.

        The names come from the catalogue when the cache holds it, which has every
        active product. Only a product it lacks, such as an archived one a cancelled
        subscription was bought on, is asked of Stripe.

        Args:
            stripe_client: The client to ask Stripe with.

        Returns:
            Each product's identifier and name.
        """
        listed = stripe_client.v1.subscriptions.list(
            params={"customer": self.stripe_id, "status": "all", "limit": 100}
        )
        needed = set()
        for subscription in listed.auto_paging_iter():
            try:
                needed.add(subscription["items"]["data"][0]["price"]["product"])
            except (KeyError, IndexError, TypeError):
                continue
        return Catalogue.product_names(stripe_client, needed)

    @sensitive_variables()
    def subscription_fields(
        self,
        subscription: stripe.Subscription,
        product_names: dict[str, str],
        stripe_client: stripe.StripeClient,
    ) -> dict[str, Any]:
        """Read the fields of one subscription's row from what Stripe reported.

        Args:
            subscription: The subscription as Stripe returned it.
            product_names: Each known product's identifier and name.
            stripe_client: The client to ask for a product that is not named yet.

        Returns:
            The values of the subscription's row.

        Raises:
            KeyError: If the subscription lacks a field the row needs.
            IndexError: If it has no items.
            TypeError: If a field has a different shape than the app reads.
        """  # noqa: DOC502
        item = subscription["items"]["data"][0]
        price = item["price"]
        product_id = price["product"]
        if product_id not in product_names:
            product_names[product_id] = stripe_client.v1.products.retrieve(
                product_id
            ).name
        return {
            "customer": self,
            "status": subscription["status"],
            "price_id": price["id"],
            "product_name": product_names[product_id],
            "amount": price["unit_amount"],
            "currency": price["currency"],
            "interval": price["recurring"]["interval"],
            "interval_count": price["recurring"]["interval_count"],
            "current_period_start": from_epoch(item["current_period_start"]),
            "current_period_end": from_epoch(item["current_period_end"]),
            "cancel_at_period_end": subscription["cancel_at_period_end"],
            "ended_at": from_epoch(subscription["ended_at"]),
        }


def from_epoch(seconds: int | None) -> datetime | None:
    """Convert a Stripe timestamp to an aware datetime.

    Args:
        seconds: Seconds since the epoch, or ``None``.

    Returns:
        The moment in UTC, or ``None`` when Stripe reported none.
    """
    return None if seconds is None else datetime.fromtimestamp(seconds, tz=UTC)


class SubscriptionQuerySet(models.QuerySet["Subscription"]):
    """Queries over subscriptions."""

    def for_user(self, user: AbstractBaseUser | AnonymousUser) -> SubscriptionQuerySet:
        """Limit to one user's subscriptions.

        Args:
            user: The user, who may be anonymous or not yet saved.

        Returns:
            The user's subscriptions, or none at all for someone not signed in or not saved.
        """
        if not user.is_authenticated or user.pk is None:
            return self.none()
        return self.filter(customer__user=user)

    def subscribed(self) -> SubscriptionQuerySet:
        """Limit to the subscriptions that count as being subscribed.

        Stripe's active and trialing statuses count, including a subscription set to cancel
        at the end of its period. Every other status, and any status the app does not know,
        does not.

        Returns:
            The active and trialing subscriptions.
        """
        return self.filter(status__in=("active", "trialing"))

    def current(self) -> SubscriptionQuerySet:
        """Limit to the subscriptions that have not ended.

        Every status but Stripe's two terminal ones, cancelled and incomplete-expired, so a
        subscription that is past due, unpaid, incomplete or paused is still one a person has
        and needs to see. A status the app does not know is kept and shown as itself.

        Returns:
            The subscriptions that have not ended.
        """
        return self.exclude(status__in=("canceled", "incomplete_expired"))


class Subscription(models.Model):
    """One Stripe subscription, as Stripe last reported it.

    Attributes:
        customer: The customer the subscription belongs to.
        stripe_id: Stripe's identifier for the subscription.
        status: The status Stripe reported, stored as reported.
        price_id: Stripe's identifier for the price.
        product_name: The name of the product the price belongs to.
        amount: The price in the currency's minor unit, as Stripe reports it.
        currency: The lower-case ISO currency code, as Stripe reports it.
        interval: The billing interval unit: day, week, month or year.
        interval_count: How many intervals pass between bills.
        current_period_start: When the current billing period began.
        current_period_end: When the current billing period ends.
        cancel_at_period_end: Whether the subscription ends when the period does.
        ended_at: When the subscription ended, if it has.
        updated: When the row was last written.
        objects: The queryset methods that find a user's subscriptions and those that
            count.
    """

    class Status(models.TextChoices):
        """The statuses Stripe documents. Any other value is still stored."""

        INCOMPLETE = "incomplete", _("Incomplete")
        INCOMPLETE_EXPIRED = "incomplete_expired", _("Incomplete, expired")
        TRIALING = "trialing", _("Trialing")
        ACTIVE = "active", _("Active")
        PAST_DUE = "past_due", _("Past due")
        CANCELED = "canceled", _("Canceled")
        UNPAID = "unpaid", _("Unpaid")
        PAUSED = "paused", _("Paused")

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="subscriptions",
        verbose_name=_("customer"),
        help_text=_("The Stripe customer this subscription belongs to."),
    )
    stripe_id = models.CharField(
        _("Stripe ID"),
        max_length=255,
        unique=True,
        help_text=_("Stripe's identifier for the subscription, such as sub_123."),
    )
    status = models.CharField(
        _("status"),
        max_length=32,
        choices=Status,
        db_index=True,
        help_text=_("The status Stripe reported, kept exactly as reported."),
    )
    price_id = models.CharField(
        _("price ID"),
        max_length=255,
        help_text=_("Stripe's identifier for the price, such as price_123."),
    )
    product_name = models.CharField(
        _("product name"),
        max_length=255,
        blank=True,
        help_text=_("The name of the product the price belongs to."),
    )
    amount = models.BigIntegerField(
        _("amount"),
        null=True,
        help_text=_(
            "The price in the currency's minor unit, as Stripe reports it. "
            "Empty when the price has no fixed amount."
        ),
    )
    currency = models.CharField(
        _("currency"),
        max_length=3,
        help_text=_("The lower-case ISO currency code, as Stripe reports it."),
    )
    interval = models.CharField(
        _("billing interval"),
        max_length=16,
        help_text=_("The unit the price is billed in: day, week, month or year."),
    )
    interval_count = models.PositiveIntegerField(
        _("billing interval count"),
        default=1,
        help_text=_("How many billing intervals pass between bills."),
    )
    current_period_start = models.DateTimeField(
        _("current period start"),
        null=True,
        help_text=_("When the current billing period began."),
    )
    current_period_end = models.DateTimeField(
        _("current period end"),
        null=True,
        help_text=_("When the current billing period ends."),
    )
    cancel_at_period_end = models.BooleanField(
        _("cancels at period end"),
        default=False,
        help_text=_("Whether the subscription ends when the current period does."),
    )
    ended_at = models.DateTimeField(
        _("ended at"),
        null=True,
        help_text=_("When the subscription ended. Empty while it has not."),
    )
    updated = models.DateTimeField(
        _("updated"),
        auto_now=True,
        help_text=_("When the row was last written from Stripe."),
    )

    objects = SubscriptionQuerySet.as_manager()

    class Meta:
        ordering = ["-current_period_end"]
        verbose_name = _("Stripe subscription")
        verbose_name_plural = _("Stripe subscriptions")

    def __str__(self) -> str:
        """Name the subscription by Stripe's identifier for it."""
        return self.stripe_id


class EmailedEventManager(models.Manager["EmailedEvent"]):
    """Claim a Stripe event before emailing about it, so one event sends one email."""

    #: How long the record of an event is kept. Stripe stops redelivering an event
    #: within three days, so a month is far more than a repeat delivery needs.
    KEEP = timedelta(days=30)

    def claim(self, event_id: str) -> bool:
        """Record that an email is being sent for an event.

        The insert runs in a savepoint, so a refused claim does not break a transaction
        the caller is already in. A newly granted claim also removes the records older
        than thirty days.

        Args:
            event_id: Stripe's identifier for the event.

        Returns:
            ``True`` when this call recorded the event, ``False`` when it was already
            recorded, which means another delivery has sent or is sending the email.
        """
        try:
            with transaction.atomic():
                self.create(event_id=event_id)
        except IntegrityError:
            return False
        self.filter(created__lt=timezone.now() - self.KEEP).delete()
        return True

    def release(self, event_id: str) -> None:
        """Forget an event, so a repeat delivery may send its email again.

        Args:
            event_id: Stripe's identifier for the event.
        """
        self.filter(event_id=event_id).delete()


class EmailedEvent(models.Model):
    """A Stripe event the site has sent, or is sending, an email about.

    Attributes:
        event_id: Stripe's identifier for the event.
        created: When the event was claimed.
        objects: The manager that claims and releases an event.
    """

    event_id = models.CharField(
        _("event ID"),
        max_length=255,
        unique=True,
        help_text=_("Stripe's identifier for the event, such as evt_123."),
    )
    created = models.DateTimeField(
        _("created"),
        default=timezone.now,
        help_text=_(
            "When the event was claimed. Records older than a month are removed."
        ),
    )

    objects = EmailedEventManager()

    class Meta:
        verbose_name = _("emailed event")
        verbose_name_plural = _("emailed events")

    def __str__(self) -> str:
        """Name the record by Stripe's identifier for the event."""
        return self.event_id
