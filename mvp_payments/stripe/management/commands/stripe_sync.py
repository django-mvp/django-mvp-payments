"""Bring the recorded customers' subscriptions into step with Stripe."""

from __future__ import annotations

from typing import Any

import stripe
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from mvp_payments.stripe.catalogue import Catalogue
from mvp_payments.stripe.models import Customer

STOPS_THE_RUN = (
    stripe.AuthenticationError,
    stripe.APIConnectionError,
    stripe.RateLimitError,
)


class Command(BaseCommand):
    """Re-sync every recorded customer from Stripe, for when webhooks were missed.

    Also forgets the cached catalogue, so the plans page reads Stripe again.

    A customer Stripe says it does not have is deleted only once every customer has
    been asked about, and only when Stripe lacks at most half of them. A key for
    another Stripe account, or for another mode, gets that answer for every customer,
    and the row is the only link between a user and their customer.
    """

    help = "Bring every recorded Stripe customer's subscriptions into step with Stripe."

    def add_arguments(self, parser: CommandParser) -> None:
        """Add the option that limits the run to one user, and the one that prunes.

        Args:
            parser: The parser to add the options to.
        """
        user_model = get_user_model()
        parser.add_argument(
            "--user",
            help=f"Sync only this user's customer, named by their {user_model.USERNAME_FIELD}.",
        )
        parser.add_argument(
            "--prune",
            action="store_true",
            help=(
                "Delete every customer Stripe says it does not have, "
                "however many there are."
            ),
        )

    def report_failure(self, customer: Customer, error: stripe.StripeError) -> None:
        """Say on standard error which customer could not be synced, and why.

        Args:
            customer: The customer that could not be synced.
            error: What Stripe raised. Only its type is written: its message can
                echo part of the secret key.
        """
        self.stderr.write(
            _("Could not sync customer %(id)s: %(error)s.")
            % {"id": customer.stripe_id, "error": type(error).__name__}
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Sync each customer in turn, then delete the ones Stripe does not have.

        Args:
            *args: Ignored.
            **options: The parsed options.

        Raises:
            CommandError: When the named user does not exist or has no customer; when
                Stripe could not be asked anything at all (a refused key, no
                connection, a rate limit), which leaves every customer not yet reached
                as it was; when Stripe lacks most of the customers, so none is deleted;
                or when some customer could not be synced. Customers already synced
                stay synced.
        """
        Catalogue.clear()
        customers = Customer.objects.order_by("pk")
        username = options["user"]
        if username is not None:
            user_model = get_user_model()
            user = user_model._default_manager.filter(
                **{user_model.USERNAME_FIELD: username}
            ).first()
            if user is None:
                raise CommandError(_("No user %(name)s.") % {"name": username})
            customers = customers.filter(user=user)
            if not customers.exists():
                raise CommandError(
                    _("User %(name)s has no Stripe customer.") % {"name": username}
                )

        synced = 0
        missing = []
        failed = 0
        for customer in customers:
            try:
                if customer.sync(forget_missing=False):
                    synced += 1
                else:
                    missing.append(customer)
            except STOPS_THE_RUN as error:
                # Only the type: Stripe's message can echo part of the secret key.
                raise CommandError(
                    ngettext(
                        "Stripe could not be asked (%(error)s) after syncing %(count)d customer. "
                        "Run the command again to finish the rest.",
                        "Stripe could not be asked (%(error)s) after syncing %(count)d customers. "
                        "Run the command again to finish the rest.",
                        synced,
                    )
                    % {"error": type(error).__name__, "count": synced}
                ) from error
            except stripe.StripeError as error:
                failed += 1
                self.report_failure(customer, error)

        answered = synced + len(missing)
        if missing and not options["prune"] and len(missing) * 2 > answered:
            raise CommandError(
                _(
                    "Stripe says it has no record of %(missing)d of %(answered)d "
                    "customers, so none was deleted. The secret key "
                    "(STRIPE_SECRET_KEY) is probably for another Stripe account, or "
                    "for test mode on a live site. Correct it and run the command "
                    "again, or run it with --prune if Stripe really no longer has "
                    "them."
                )
                % {"missing": len(missing), "answered": answered}
            )

        removed = 0
        for customer in missing:
            try:
                customer.sync()
            except stripe.StripeError as error:
                failed += 1
                self.report_failure(customer, error)
            else:
                removed += 1

        synced += removed
        self.stdout.write(
            ngettext(
                "Synced %(count)d customer.",
                "Synced %(count)d customers.",
                synced,
            )
            % {"count": synced}
        )
        if removed:
            self.stdout.write(
                ngettext(
                    "Removed %(count)d customer Stripe no longer has.",
                    "Removed %(count)d customers Stripe no longer has.",
                    removed,
                )
                % {"count": removed}
            )
        if failed:
            raise CommandError(
                _("%(synced)d synced, %(failed)d failed.")
                % {"synced": synced, "failed": failed}
            )
