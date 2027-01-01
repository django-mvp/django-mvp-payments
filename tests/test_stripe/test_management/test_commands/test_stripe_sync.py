"""The stripe_sync command: catch the records up after webhooks were missed."""

from io import StringIO

import pytest
from django.core.cache import cache
from django.core.management import CommandError, call_command

from mvp_payments.stripe.catalogue import Catalogue
from mvp_payments.stripe.models import Customer, Subscription
from tests.factories import (
    StripeCustomerFactory,
    StripeSubscriptionFactory,
    UserFactory,
)
from tests.stripe_fake import customer_payload, product_payload, subscription_payload


def stripe_holds(fake, customer_id, *subscriptions):
    fake.respond("GET", f"/v1/customers/{customer_id}", customer_payload(customer_id))
    fake.respond_with_list("/v1/subscriptions", list(subscriptions))
    fake.respond("GET", "/v1/products/prod_1", product_payload("prod_1", "Pro"))


def run(*args):
    out = StringIO()
    call_command("stripe_sync", *args, stdout=out)
    return out.getvalue()


def rows():
    return sorted(
        Subscription.objects.values(
            "stripe_id", "customer__stripe_id", "status", "amount", "current_period_end"
        ),
        key=lambda row: row["stripe_id"],
    )


@pytest.mark.django_db
class TestStripeSyncCommand:
    def test_every_recorded_customer_is_brought_into_step_with_stripe(
        self, stripe_fake
    ):
        # The fake answers by path, so the two customers differ in whether Stripe has them.
        kept = StripeCustomerFactory(stripe_id="cus_1")
        gone = StripeCustomerFactory(stripe_id="cus_2")
        StripeSubscriptionFactory(customer=kept, stripe_id="sub_1", status="active")
        StripeSubscriptionFactory(customer=gone, stripe_id="sub_2", status="active")
        stripe_holds(
            stripe_fake,
            "cus_1",
            subscription_payload("sub_1", "cus_1", status="canceled"),
        )
        stripe_fake.respond_with_error("GET", "/v1/customers/cus_2", "resource_missing")

        run()

        assert dict(Subscription.objects.values_list("stripe_id", "status")) == {
            "sub_1": "canceled"
        }
        assert list(Customer.objects.values_list("stripe_id", flat=True)) == ["cus_1"]

    def test_a_customer_stripe_no_longer_has_is_left_with_no_subscription(
        self, stripe_fake
    ):
        customer = StripeCustomerFactory(stripe_id="cus_gone")
        StripeSubscriptionFactory(customer=customer)
        stripe_fake.respond_with_error(
            "GET", "/v1/customers/cus_gone", "resource_missing"
        )

        run("--prune")

        assert not Customer.objects.filter(pk=customer.pk).exists()
        assert not Subscription.objects.exists()

    def test_a_second_run_changes_nothing(self, stripe_fake):
        StripeCustomerFactory(stripe_id="cus_1")
        stripe_holds(stripe_fake, "cus_1", subscription_payload("sub_1", "cus_1"))
        run()
        after_first = rows()

        run()

        assert rows() == after_first
        assert Subscription.objects.count() == 1

    def test_naming_a_user_syncs_only_that_users_customer(self, stripe_fake):
        named = StripeCustomerFactory(
            stripe_id="cus_named", user=UserFactory(username="ada")
        )
        StripeCustomerFactory(stripe_id="cus_other")
        stripe_holds(
            stripe_fake, "cus_named", subscription_payload("sub_n", "cus_named")
        )

        run("--user", "ada")

        assert stripe_fake.paths("GET").count("/v1/customers/cus_named") == 1
        assert "/v1/customers/cus_other" not in stripe_fake.paths()
        assert list(Subscription.objects.values_list("customer", flat=True)) == [
            named.pk
        ]

    def test_an_unknown_username_is_an_error_and_asks_stripe_nothing(self, stripe_fake):
        StripeCustomerFactory()

        with pytest.raises(CommandError, match="nobody"):
            run("--user", "nobody")

        assert stripe_fake.requests == []

    def test_a_user_with_no_customer_is_an_error(self, stripe_fake):
        UserFactory(username="grace")

        with pytest.raises(CommandError, match="grace"):
            run("--user", "grace")

    def test_it_says_how_many_customers_it_synced(self, stripe_fake):
        StripeCustomerFactory(stripe_id="cus_1")
        StripeCustomerFactory(stripe_id="cus_2")
        stripe_holds(stripe_fake, "cus_1")
        stripe_holds(stripe_fake, "cus_2")

        assert "2" in run()

    def test_with_no_customers_it_finishes_without_asking_stripe(self, stripe_fake):
        run()

        assert stripe_fake.requests == []

    def test_stripe_going_away_part_way_keeps_what_was_synced_and_says_how_many(
        self, stripe_fake
    ):
        StripeCustomerFactory(stripe_id="cus_1")
        StripeCustomerFactory(stripe_id="cus_2")
        StripeCustomerFactory(stripe_id="cus_3")
        stripe_holds(stripe_fake, "cus_1", subscription_payload("sub_1", "cus_1"))
        stripe_fake.become_unreachable("GET", "/v1/customers/cus_2")
        stripe_fake.respond_with_error("GET", "/v1/customers/cus_3", "resource_missing")

        with pytest.raises(CommandError, match="1 customer"):
            run()

        assert Subscription.objects.filter(stripe_id="sub_1").exists()
        assert Customer.objects.filter(stripe_id="cus_3").exists()

        # Stripe comes back: running it again finishes the rest.
        stripe_fake.respond_with_error("GET", "/v1/customers/cus_2", "resource_missing")
        run("--prune")
        assert list(Customer.objects.values_list("stripe_id", flat=True)) == ["cus_1"]
        assert Subscription.objects.filter(stripe_id="sub_1").exists()


def recorded_with_subscriptions(*stripe_ids):
    for stripe_id in stripe_ids:
        customer = StripeCustomerFactory(stripe_id=stripe_id)
        StripeSubscriptionFactory(customer=customer, status="active")


def every_customer_missing(fake, *stripe_ids):
    for stripe_id in stripe_ids:
        fake.respond_with_error("GET", f"/v1/customers/{stripe_id}", "resource_missing")


@pytest.mark.django_db
class TestStripeSyncWithAKeyForAnotherAccount:
    def test_it_deletes_nothing_when_stripe_has_none_of_the_customers(
        self, stripe_fake
    ):
        recorded_with_subscriptions("cus_1", "cus_2", "cus_3")
        every_customer_missing(stripe_fake, "cus_1", "cus_2", "cus_3")

        with pytest.raises(CommandError, match="STRIPE_SECRET_KEY"):
            run()

        assert Customer.objects.count() == 3
        assert Subscription.objects.count() == 3

    def test_it_deletes_nothing_when_stripe_lacks_more_than_half_of_them(
        self, stripe_fake
    ):
        recorded_with_subscriptions("cus_1", "cus_2", "cus_3")
        stripe_holds(stripe_fake, "cus_1")
        every_customer_missing(stripe_fake, "cus_2", "cus_3")

        with pytest.raises(CommandError):
            run()

        assert Customer.objects.count() == 3

    def test_it_still_syncs_the_customers_stripe_does_hold_when_it_refuses(
        self, stripe_fake
    ):
        recorded_with_subscriptions("cus_1", "cus_2", "cus_3")
        stripe_holds(
            stripe_fake, "cus_1", subscription_payload("sub_1", "cus_1", status="canceled")
        )
        every_customer_missing(stripe_fake, "cus_2", "cus_3")

        with pytest.raises(CommandError):
            run()

        assert (
            Subscription.objects.get(customer__stripe_id="cus_1").status == "canceled"
        )

    def test_prune_deletes_them_all_with_their_subscriptions(self, stripe_fake):
        recorded_with_subscriptions("cus_1", "cus_2", "cus_3")
        every_customer_missing(stripe_fake, "cus_1", "cus_2", "cus_3")

        out = run("--prune")

        assert Customer.objects.count() == 0
        assert Subscription.objects.count() == 0
        assert "3" in out

    def test_it_deletes_the_few_stripe_lacks_and_says_how_many_it_removed(
        self, stripe_fake
    ):
        recorded_with_subscriptions("cus_1", "cus_2", "cus_3")
        stripe_holds(stripe_fake, "cus_1")
        stripe_holds(stripe_fake, "cus_2")
        every_customer_missing(stripe_fake, "cus_3")

        out = run()

        assert list(
            Customer.objects.order_by("pk").values_list("stripe_id", flat=True)
        ) == ["cus_1", "cus_2"]
        assert "Removed 1 customer" in out

    def test_a_customer_stripe_reports_deleted_is_removed_without_prune(
        self, stripe_fake
    ):
        recorded_with_subscriptions("cus_1")
        stripe_fake.respond(
            "GET", "/v1/customers/cus_1", customer_payload("cus_1", deleted=True)
        )

        run()

        assert Customer.objects.count() == 0


@pytest.mark.django_db
class TestStripeSyncPastACustomerItCannotSync:
    def test_it_carries_on_past_a_customer_that_fails_and_reports_it(
        self, stripe_fake
    ):
        recorded_with_subscriptions("cus_1", "cus_2")
        stripe_fake.respond(
            "GET",
            "/v1/customers/cus_1",
            {"error": {"type": "invalid_request_error", "message": "no permission"}},
            status=403,
        )
        stripe_holds(
            stripe_fake, "cus_2", subscription_payload("sub_2", "cus_2", status="canceled")
        )
        out, err = StringIO(), StringIO()

        with pytest.raises(CommandError, match=r"1 synced, 1 failed"):
            call_command("stripe_sync", stdout=out, stderr=err)

        assert (
            Subscription.objects.get(customer__stripe_id="cus_2").status == "canceled"
        )
        assert "cus_1" in err.getvalue()
        assert "PermissionError" in err.getvalue()
        assert "no permission" not in err.getvalue()

    def test_it_stops_at_once_on_an_error_that_will_hit_every_customer(
        self, stripe_fake
    ):
        recorded_with_subscriptions("cus_1", "cus_2")
        stripe_fake.respond_with_message_echoing("GET", "/v1/customers/cus_1", "sk_x")

        with pytest.raises(CommandError, match="AuthenticationError"):
            run()

        assert "/v1/customers/cus_2" not in stripe_fake.paths()

    def test_it_removes_nothing_when_it_stops_on_such_an_error(self, stripe_fake):
        recorded_with_subscriptions("cus_1", "cus_2", "cus_3")
        stripe_holds(stripe_fake, "cus_1")
        stripe_holds(stripe_fake, "cus_2")
        every_customer_missing(stripe_fake, "cus_1")
        stripe_fake.respond_with_message_echoing("GET", "/v1/customers/cus_3", "sk_x")

        with pytest.raises(CommandError):
            run()

        assert Customer.objects.count() == 3


@pytest.mark.django_db
class TestStripeSyncKeepsSecretsOut:
    def test_a_stripe_error_quoting_the_key_reaches_neither_the_error_nor_the_output(
        self, settings, stripe_fake
    ):
        key = settings.MVP_PAYMENTS["STRIPE_SECRET_KEY"]
        StripeCustomerFactory(stripe_id="cus_1")
        masked = f"{key[:8]}********{key[-4:]}"
        stripe_fake.respond_with_message_echoing("GET", "/v1/customers/cus_1", masked)
        out = StringIO()

        with pytest.raises(CommandError) as raised:
            call_command("stripe_sync", stdout=out)

        assert masked not in str(raised.value)
        assert masked not in out.getvalue()
        assert raised.value.__cause__ is not None


@pytest.mark.django_db
class TestStripeSyncClearsTheCatalogue:
    def test_the_next_read_of_the_catalogue_asks_stripe(self, stripe_fake):
        cache.set(Catalogue.KEY, [{"id": "price_1"}], 3600)

        run()

        assert cache.get(Catalogue.KEY) is None

    def test_it_is_cleared_even_when_no_customer_is_recorded(self, stripe_fake):
        cache.set(Catalogue.KEY, None, 60)

        run()

        assert cache.get(Catalogue.KEY, "absent") == "absent"
