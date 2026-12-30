"""Seed the site-emails prototype and send every email in every state to Mailpit.

Prototype only. Creates ``regular.user`` (Alex Morgan, with a name) and
``regular.user2`` (no name on record), each tied to a Stripe customer with the
subscriptions the emails name, points the ``Site`` at the prototype's address so the
emails' links open it, then sends each state once.
"""

from datetime import timedelta
from typing import Any

from django.contrib.auth import get_user_model
from django.contrib.sites.models import Site
from django.core.management.base import BaseCommand
from django.utils import timezone

from demo.site_emails import ALEX, NONAME, STATES, clear_inbox, deliver
from mvp_payments.stripe.models import Customer, Subscription

PASSWORD = "password"

SUBSCRIPTIONS = [
    (ALEX, "sub_proto_alex_pro", "active", "Pro", 1200, "eur", "month", 0),
    (ALEX, "sub_proto_alex_team", "trialing", "Team workspace for growing organisations", 4900, "eur", "month", 0),
    (NONAME, "sub_proto_noname", "active", "Starter", 1200, "jpy", "month", 0),
    (NONAME, "sub_proto_noname_pro", "trialing", "Pro", 1800, "jpy", "month", 0),
]


class Command(BaseCommand):
    """Seed the two prototype accounts and send every email state."""

    help = "Seed the site-emails prototype and send each email state to Mailpit."

    def add_arguments(self, parser: Any) -> None:
        """Take the address the prototype is served at."""
        parser.add_argument("--domain", default="devserver:8160")

    def handle(self, *args: Any, **options: Any) -> None:
        """Create the accounts and records, then send each state once."""
        Site.objects.update_or_create(
            pk=1, defaults={"domain": options["domain"], "name": "Payments demo"}
        )
        users = get_user_model().objects
        alex, _ = users.get_or_create(username="regular.user")
        alex.email, alex.first_name, alex.last_name = (
            "regular.user@example.com",
            "Alex",
            "Morgan",
        )
        noname, _ = users.get_or_create(username="regular.user2")
        noname.email, noname.first_name, noname.last_name = (
            "regular.user2@example.com",
            "",
            "",
        )
        for user in (alex, noname):
            user.set_password(PASSWORD)
            user.save()
        customers = {
            ALEX: Customer.objects.update_or_create(
                user=alex, defaults={"stripe_id": ALEX}
            )[0],
            NONAME: Customer.objects.update_or_create(
                user=noname, defaults={"stripe_id": NONAME}
            )[0],
        }
        now = timezone.now()
        for customer, sub_id, status, product, amount, currency, interval, _ in (
            SUBSCRIPTIONS
        ):
            Subscription.objects.update_or_create(
                stripe_id=sub_id,
                defaults={
                    "customer": customers[customer],
                    "status": status,
                    "price_id": f"price_proto_{product.lower()}_{currency}",
                    "product_name": product,
                    "amount": amount,
                    "currency": currency,
                    "interval": interval,
                    "interval_count": 1,
                    "current_period_start": now - timedelta(days=11),
                    "current_period_end": now + timedelta(days=3 if status == "trialing" else 20),
                    "cancel_at_period_end": False,
                },
            )
        clear_inbox()
        for state in STATES:
            result = deliver(state)
            self.stdout.write(f"{state.key}: {result}")
