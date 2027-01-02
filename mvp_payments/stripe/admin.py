"""Read-only admin for the records the app keeps (Article XI).

Nothing here can be added, changed or deleted by hand: a record changes only when Stripe
reports a change. Staff may ask for customers to be synced, which writes only what
Stripe reports, and open each customer and subscription in Stripe's dashboard.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import stripe
from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.core.exceptions import FieldDoesNotExist
from django.db import models
from django.http import HttpRequest
from django.utils.html import format_html
from django.utils.safestring import SafeString
from django.utils.translation import gettext, ngettext
from django.utils.translation import gettext_lazy as _

from mvp_payments.money import Money

from . import conf
from .limits import RateLimit
from .models import Customer, Subscription

#: Stripe's dashboard. The records a test-mode key reaches are under ``test/``.
DASHBOARD = "https://dashboard.stripe.com/"

#: How many customers one staff user may sync from the admin in a minute. Each sync
#: asks Stripe several times, and the account's rate limit is shared by everyone.
SYNC_LIMIT = RateLimit("admin-sync", limit=20, seconds=60)


def user_search_fields(user_model: Any) -> tuple[str, ...]:
    """Name the user fields a record is searched by.

    Args:
        user_model: The project's user model.

    Returns:
        The lookups for the username and the email address, leaving out the email
        address when the model has no field of that name.
    """
    names = dict.fromkeys(
        (user_model.USERNAME_FIELD, user_model.get_email_field_name())
    )
    lookups = []
    for name in names:
        try:
            user_model._meta.get_field(name)
        except FieldDoesNotExist:
            continue
        lookups.append(f"user__{name}")
    return tuple(lookups)


user_model = get_user_model()
USER_SEARCH_FIELDS = user_search_fields(user_model)


def dashboard_url(kind: str, stripe_id: str) -> str:
    """Give the address of a record in Stripe's dashboard.

    Args:
        kind: The dashboard's name for the kind of record, such as ``"customers"``.
        stripe_id: Stripe's identifier for the record.

    Returns:
        The address in the test-mode dashboard when the secret key is a test key,
        otherwise in the live one.
    """
    mode = "test/" if "_test_" in conf.get("STRIPE_SECRET_KEY") else ""
    return f"{DASHBOARD}{mode}{kind}/{stripe_id}"


def dashboard_link(kind: str, stripe_id: str) -> SafeString:
    """Show a Stripe identifier as a link to its record in Stripe's dashboard.

    Args:
        kind: The dashboard's name for the kind of record, such as ``"customers"``.
        stripe_id: Stripe's identifier for the record.

    Returns:
        The link, which opens in a new tab.
    """
    return format_html(
        '<a href="{}" target="_blank" rel="noopener noreferrer">{}</a>',
        dashboard_url(kind, stripe_id),
        stripe_id,
    )


def sync_customers(
    model_admin: admin.ModelAdmin, request: HttpRequest, customers: Iterable[Customer]
) -> None:
    """Sync each customer from Stripe, within the staff user's rate limit.

    A customer Stripe has no record of is kept, because a key for another account
    gets the same answer, and is named so staff can look into it. A failure to ask
    Stripe changes nothing and names the customer and the kind of failure, never
    Stripe's message, which can repeat part of a key.

    Args:
        model_admin: The admin the action was run from, which shows the messages.
        request: The request being served.
        customers: The customers to sync.
    """
    synced = 0
    for customer in customers:
        if not SYNC_LIMIT.allows(request.user):
            model_admin.message_user(
                request,
                gettext(
                    "Customer %(id)s was not synced: too many syncs in the last "
                    "minute. Try again shortly."
                )
                % {"id": customer.stripe_id},
                messages.WARNING,
            )
            continue
        try:
            held = customer.sync(forget_missing=False)
        except stripe.StripeError as error:
            model_admin.message_user(
                request,
                gettext("Could not sync customer %(id)s: %(error)s.")
                % {"id": customer.stripe_id, "error": type(error).__name__},
                messages.ERROR,
            )
            continue
        if not held:
            model_admin.message_user(
                request,
                gettext(
                    "Stripe has no record of customer %(id)s, so it was kept. Check "
                    "that the secret key is for this site's Stripe account."
                )
                % {"id": customer.stripe_id},
                messages.WARNING,
            )
            continue
        synced += 1
    if synced:
        model_admin.message_user(
            request,
            ngettext(
                "Synced %(count)d customer from Stripe.",
                "Synced %(count)d customers from Stripe.",
                synced,
            )
            % {"count": synced},
            messages.SUCCESS,
        )


class ReadOnlyAdmin(admin.ModelAdmin):
    """Shows a record and offers no way to alter it."""

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Refuse adding, to everyone.

        Args:
            request: The request being served.

        Returns:
            Always ``False``.
        """
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: models.Model | None = None
    ) -> bool:
        """Refuse changing, to everyone.

        Args:
            request: The request being served.
            obj: The record, if one is open.

        Returns:
            Always ``False``.
        """
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: models.Model | None = None
    ) -> bool:
        """Refuse deleting from this app's own pages, and defer to Django elsewhere.

        Django drops the bulk delete action from a list on which this returns ``False``.

        Django asks every registered model's admin whether it may delete a record that a
        deletion cascades to, so refusing everywhere would also stop a user with a Stripe
        customer from being deleted in the user admin.

        Args:
            request: The request being served.
            obj: The record, if one is open.

        Returns:
            ``False`` on this app's own pages, otherwise Django's answer.
        """
        match = request.resolver_match
        url_name = match.url_name if match is not None else None
        if url_name and url_name.startswith(f"{self.opts.app_label}_"):
            return False
        return super().has_delete_permission(request, obj)


class SubscriptionDisplay:
    """How a subscription's status and price are shown, wherever it is listed."""

    @admin.display(description=_("status"), ordering="status")
    def status_label(self, obj: Subscription) -> str:
        """Show the status, as stored when the app does not know it.

        A choices field would show a placeholder for a status Stripe adds later.

        Args:
            obj: The subscription.

        Returns:
            The status's label, or the status itself when it has none.
        """
        return obj.get_status_display()

    @admin.display(description=_("price"))
    def price(self, obj: Subscription) -> str:
        """Show the amount in its own currency, or nothing when Stripe reported no amount.

        Args:
            obj: The subscription.

        Returns:
            The formatted amount with its currency code, or an empty string.
        """
        if obj.amount is None:
            return ""
        return str(Money(obj.amount, obj.currency))


class SubscriptionInline(SubscriptionDisplay, admin.TabularInline):
    """A customer's subscriptions, listed on the customer's page to read only."""

    model = Subscription
    fields = (
        "stripe_id",
        "status_label",
        "product_name",
        "price",
        "current_period_end",
        "cancel_at_period_end",
    )
    readonly_fields = fields
    extra = 0
    can_delete = False
    show_change_link = True

    def has_add_permission(
        self, request: HttpRequest, obj: models.Model | None = None
    ) -> bool:
        """Refuse adding, to everyone.

        Args:
            request: The request being served.
            obj: The customer whose page is open.

        Returns:
            Always ``False``.
        """
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: models.Model | None = None
    ) -> bool:
        """Refuse changing, to everyone.

        Args:
            request: The request being served.
            obj: The customer whose page is open.

        Returns:
            Always ``False``.
        """
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: models.Model | None = None
    ) -> bool:
        """Refuse deleting, to everyone.

        Args:
            request: The request being served.
            obj: The customer whose page is open.

        Returns:
            Always ``False``.
        """
        return False


@admin.register(Customer)
class CustomerAdmin(ReadOnlyAdmin):
    """Who each user's Stripe customer is, with the customer's subscriptions."""

    list_display = ("user", "stripe_id", "created")
    list_select_related = ("user",)
    search_fields = (*USER_SEARCH_FIELDS, "stripe_id")
    fields = ("user", "stripe_link", "created")
    readonly_fields = ("stripe_link",)
    inlines = (SubscriptionInline,)
    actions = ("sync_from_stripe",)

    @admin.display(description=_("Stripe ID"))
    def stripe_link(self, obj: Customer) -> SafeString:
        """Show the customer's Stripe ID as a link to it in Stripe's dashboard.

        Args:
            obj: The customer.

        Returns:
            The link.
        """
        return dashboard_link("customers", obj.stripe_id)

    @admin.action(description=_("Sync from Stripe"), permissions=["view"])
    def sync_from_stripe(
        self, request: HttpRequest, queryset: models.QuerySet[Customer]
    ) -> None:
        """Bring the selected customers' subscriptions into step with Stripe.

        Args:
            request: The request being served.
            queryset: The selected customers.
        """
        sync_customers(self, request, queryset.order_by("pk"))


@admin.register(Subscription)
class SubscriptionAdmin(SubscriptionDisplay, ReadOnlyAdmin):
    """Each subscription with its status, price and period."""

    list_display = (
        "stripe_id",
        "user",
        "status_label",
        "product_name",
        "current_period_end",
    )
    list_filter = ("status", "cancel_at_period_end")
    list_select_related = ("customer__user",)
    search_fields = (
        *(f"customer__{field}" for field in USER_SEARCH_FIELDS),
        "stripe_id",
        "customer__stripe_id",
    )
    fields = (
        "user",
        "customer",
        "customer_stripe_link",
        "stripe_link",
        "status_label",
        "product_name",
        "price_id",
        "price",
        "interval",
        "interval_count",
        "current_period_start",
        "current_period_end",
        "cancel_at_period_end",
        "ended_at",
        "updated",
    )
    readonly_fields = (
        "user",
        "customer_stripe_link",
        "stripe_link",
        "status_label",
        "price",
    )
    actions = ("sync_from_stripe",)

    @admin.display(
        description=_("user"), ordering=f"customer__user__{user_model.USERNAME_FIELD}"
    )
    def user(self, obj: Subscription):
        """Show the user the subscription's customer belongs to.

        Args:
            obj: The subscription.

        Returns:
            The user.
        """
        return obj.customer.user

    @admin.display(description=_("Stripe ID"))
    def stripe_link(self, obj: Subscription) -> SafeString:
        """Show the subscription's Stripe ID as a link to it in Stripe's dashboard.

        Args:
            obj: The subscription.

        Returns:
            The link.
        """
        return dashboard_link("subscriptions", obj.stripe_id)

    @admin.display(description=_("customer's Stripe ID"))
    def customer_stripe_link(self, obj: Subscription) -> SafeString:
        """Show the customer's Stripe ID as a link to it in Stripe's dashboard.

        Args:
            obj: The subscription.

        Returns:
            The link.
        """
        return dashboard_link("customers", obj.customer.stripe_id)

    @admin.action(description=_("Sync from Stripe"), permissions=["view"])
    def sync_from_stripe(
        self, request: HttpRequest, queryset: models.QuerySet[Subscription]
    ) -> None:
        """Bring the customers of the selected subscriptions into step with Stripe.

        Args:
            request: The request being served.
            queryset: The selected subscriptions.
        """
        customers = Customer.objects.filter(
            pk__in=queryset.values("customer")
        ).order_by("pk")
        sync_customers(self, request, customers)
