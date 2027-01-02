"""The Stripe app's local copy of a customer and their subscriptions."""

import logging
import re
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
import stripe
from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.cache import cache
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from django.views.debug import ExceptionReporter

from mvp_payments.stripe.catalogue import Catalogue
from mvp_payments.stripe.models import Customer, EmailedEvent, Subscription
from tests.factories import (
    EmailedEventFactory,
    StripeCustomerFactory,
    StripeSubscriptionFactory,
    UserFactory,
)
from tests.stripe_fake import (
    checkout_session_payload,
    customer_payload,
    product_payload,
    subscription_payload,
)

#: At module level so a failing test's report, which quotes its source, lacks it.
PERSONAL_EMAIL = "pat.private@example.com"

APP_MODELS = list(apps.get_app_config("mvp_payments_stripe").get_models())
APP_FIELDS = [
    pytest.param(field, id=f"{model.__name__}.{field.name}")
    for model in APP_MODELS
    for field in model._meta.get_fields()
    if not field.auto_created and field.concrete
]


class TestModelDeclarations:
    @pytest.mark.parametrize("field", APP_FIELDS)
    def test_every_field_states_its_verbose_name_and_help_text(self, field):
        # Django fills verbose_name in from the field's name when it is not given.
        assert field._verbose_name
        assert field.help_text

    def test_every_model_states_its_verbose_names(self):
        for model in APP_MODELS:
            assert model._meta.original_attrs["verbose_name"]
            assert model._meta.original_attrs["verbose_name_plural"]

    def test_the_app_has_exactly_the_three_models_it_keeps(self):
        assert sorted(model.__name__ for model in APP_MODELS) == [
            "Customer",
            "EmailedEvent",
            "Subscription",
        ]

    def test_tables_carry_the_app_label(self):
        assert sorted(model._meta.db_table for model in APP_MODELS) == [
            "mvp_payments_stripe_customer",
            "mvp_payments_stripe_emailedevent",
            "mvp_payments_stripe_subscription",
        ]

    @pytest.mark.django_db
    def test_the_models_are_fully_migrated(self):
        # --check exits non-zero when a model has changes no migration describes.
        call_command("makemigrations", "mvp_payments_stripe", "--check", "--dry-run")


@pytest.mark.django_db
class TestCustomerAndSubscriptionRows:
    def test_deleting_a_user_removes_their_customer_and_subscriptions(self):
        subscription = StripeSubscriptionFactory()
        user = subscription.customer.user
        other = StripeSubscriptionFactory()

        user.delete()

        customer_model = type(subscription.customer)
        assert not customer_model.objects.filter(pk=subscription.customer_id).exists()
        assert not type(subscription).objects.filter(pk=subscription.pk).exists()
        assert type(subscription).objects.filter(pk=other.pk).exists()

    def test_a_user_has_one_customer(self):
        customer = StripeCustomerFactory()

        with pytest.raises(IntegrityError), transaction.atomic():
            StripeCustomerFactory(user=customer.user)

    def test_a_user_may_have_several_subscriptions_on_one_customer(self):
        customer = StripeCustomerFactory()

        StripeSubscriptionFactory.create_batch(2, customer=customer)

        assert customer.subscriptions.count() == 2

    def test_subscriptions_come_latest_period_first(self):
        customer = StripeCustomerFactory()
        older = StripeSubscriptionFactory(
            customer=customer, current_period_end="2026-01-01T00:00:00Z"
        )
        newer = StripeSubscriptionFactory(
            customer=customer, current_period_end="2026-06-01T00:00:00Z"
        )

        assert list(customer.subscriptions.all()) == [newer, older]

    def test_a_status_stripe_adds_later_is_stored_as_reported(self):
        subscription = StripeSubscriptionFactory(status="a_status_not_yet_invented")

        subscription.refresh_from_db()

        assert subscription.status == "a_status_not_yet_invented"

    def test_a_zero_decimal_amount_is_stored_in_its_own_minor_unit(self):
        subscription = StripeSubscriptionFactory(amount=1500, currency="jpy")

        subscription.refresh_from_db()

        assert (subscription.amount, subscription.currency) == (1500, "jpy")


def stripe_holds(fake, customer_id, *subscriptions, products=None):
    """Make the fake Stripe hold a customer, their subscriptions and the products."""
    fake.respond("GET", f"/v1/customers/{customer_id}", customer_payload(customer_id))
    fake.respond_with_list("/v1/subscriptions", list(subscriptions))
    for product_id, name in (products or {}).items():
        fake.respond(
            "GET", f"/v1/products/{product_id}", product_payload(product_id, name)
        )


@pytest.mark.django_db
class TestCustomerSync:
    def test_a_subscription_is_recorded_with_everything_stripe_holds(self, stripe_fake):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stripe_holds(
            stripe_fake,
            "cus_1",
            subscription_payload(
                "sub_1",
                "cus_1",
                status="trialing",
                price_id="price_pro",
                product="prod_pro",
                amount=2500,
                currency="gbp",
                interval="year",
                interval_count=2,
                period_start=1_790_000_000,
                period_end=1_792_592_000,
                cancel_at_period_end=True,
                ended_at=1_795_000_000,
            ),
            products={"prod_pro": "Pro plan"},
        )

        customer.sync()

        recorded = Subscription.objects.get()
        assert (
            recorded.customer,
            recorded.stripe_id,
            recorded.status,
            recorded.price_id,
            recorded.product_name,
            recorded.amount,
            recorded.currency,
            recorded.interval,
            recorded.interval_count,
            recorded.current_period_start,
            recorded.current_period_end,
            recorded.cancel_at_period_end,
            recorded.ended_at,
        ) == (
            customer,
            "sub_1",
            "trialing",
            "price_pro",
            "Pro plan",
            2500,
            "gbp",
            "year",
            2,
            datetime.fromtimestamp(1_790_000_000, tz=UTC),
            datetime.fromtimestamp(1_792_592_000, tz=UTC),
            True,
            datetime.fromtimestamp(1_795_000_000, tz=UTC),
        )

    def test_every_subscription_is_asked_for_whatever_its_status(self, stripe_fake):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stripe_holds(stripe_fake, "cus_1")

        customer.sync()

        _, _, params = next(
            r for r in stripe_fake.requests if r[1] == "/v1/subscriptions"
        )
        assert params["customer"] == ["cus_1"]
        assert params["status"] == ["all"]
        assert "expand[]" not in params

    def test_a_product_shared_by_two_subscriptions_is_fetched_once(self, stripe_fake):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stripe_holds(
            stripe_fake,
            "cus_1",
            subscription_payload("sub_1", "cus_1", product="prod_a"),
            subscription_payload("sub_2", "cus_1", product="prod_a"),
            products={"prod_a": "Shared"},
        )

        customer.sync()

        assert stripe_fake.paths("GET").count("/v1/products/prod_a") == 1
        assert set(Subscription.objects.values_list("product_name", flat=True)) == {
            "Shared"
        }

    def test_a_change_at_stripe_is_followed_on_the_same_row(self, stripe_fake):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        existing = StripeSubscriptionFactory(
            customer=customer, stripe_id="sub_1", status="active", price_id="price_old"
        )
        stripe_holds(
            stripe_fake,
            "cus_1",
            subscription_payload(
                "sub_1",
                "cus_1",
                status="past_due",
                price_id="price_new",
                product="prod_new",
                cancel_at_period_end=True,
            ),
            products={"prod_new": "New plan"},
        )

        customer.sync()

        existing.refresh_from_db()
        assert (
            existing.status,
            existing.price_id,
            existing.product_name,
            existing.cancel_at_period_end,
        ) == ("past_due", "price_new", "New plan", True)
        assert Subscription.objects.count() == 1

    def test_a_subscription_stripe_reports_as_ended_is_kept_with_that_status(
        self, stripe_fake
    ):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        StripeSubscriptionFactory(customer=customer, stripe_id="sub_1", status="active")
        stripe_holds(
            stripe_fake,
            "cus_1",
            subscription_payload(
                "sub_1", "cus_1", status="canceled", ended_at=1_795_000_000
            ),
            products={"prod_1": "Pro"},
        )

        customer.sync()

        kept = Subscription.objects.get(stripe_id="sub_1")
        assert kept.status == "canceled"
        assert kept.ended_at == datetime.fromtimestamp(1_795_000_000, tz=UTC)

    def test_a_row_stripe_no_longer_returns_is_deleted(self, stripe_fake):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        StripeSubscriptionFactory(customer=customer, stripe_id="sub_gone")
        stripe_holds(
            stripe_fake,
            "cus_1",
            subscription_payload("sub_kept", "cus_1"),
            products={"prod_1": "Pro"},
        )

        customer.sync()

        assert list(Subscription.objects.values_list("stripe_id", flat=True)) == [
            "sub_kept"
        ]

    def test_another_customers_rows_are_left_alone(self, stripe_fake):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        other = StripeSubscriptionFactory()
        stripe_holds(stripe_fake, "cus_1")

        customer.sync()

        assert Subscription.objects.filter(pk=other.pk).exists()

    def test_syncing_twice_leaves_the_same_rows(self, stripe_fake):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stripe_holds(
            stripe_fake,
            "cus_1",
            subscription_payload("sub_1", "cus_1"),
            products={"prod_1": "Pro"},
        )

        customer.sync()
        first = list(Subscription.objects.values())
        customer.sync()

        second = list(Subscription.objects.values())
        assert [{k: v for k, v in row.items() if k != "updated"} for row in second] == [
            {k: v for k, v in row.items() if k != "updated"} for row in first
        ]

    def test_a_zero_decimal_currency_is_recorded_as_reported(self, stripe_fake):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stripe_holds(
            stripe_fake,
            "cus_1",
            subscription_payload("sub_1", "cus_1", amount=1500, currency="jpy"),
            products={"prod_1": "Pro"},
        )

        customer.sync()

        recorded = Subscription.objects.get()
        assert (recorded.amount, recorded.currency) == (1500, "jpy")

    def test_a_price_with_no_unit_amount_is_recorded_with_none(self, stripe_fake):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stripe_holds(
            stripe_fake,
            "cus_1",
            subscription_payload("sub_1", "cus_1", amount=None),
            products={"prod_1": "Pro"},
        )

        customer.sync()

        assert Subscription.objects.get().amount is None

    def test_a_status_the_app_does_not_know_is_stored_as_reported(self, stripe_fake):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stripe_holds(
            stripe_fake,
            "cus_1",
            subscription_payload("sub_1", "cus_1", status="a_status_not_yet_invented"),
            products={"prod_1": "Pro"},
        )

        customer.sync()

        assert Subscription.objects.get().status == "a_status_not_yet_invented"

    def test_a_customer_stripe_reports_deleted_is_removed_with_its_subscriptions(
        self, stripe_fake
    ):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        StripeSubscriptionFactory(customer=customer)
        stripe_fake.respond(
            "GET",
            "/v1/customers/cus_1",
            {"id": "cus_1", "object": "customer", "deleted": True},
        )

        customer.sync()

        assert not Customer.objects.filter(pk=customer.pk).exists()
        assert Subscription.objects.count() == 0
        assert "/v1/subscriptions" not in stripe_fake.paths()

    def test_a_customer_stripe_no_longer_has_is_removed_with_its_subscriptions(
        self, stripe_fake
    ):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        StripeSubscriptionFactory(customer=customer)
        stripe_fake.respond_with_error("GET", "/v1/customers/cus_1", "resource_missing")

        customer.sync()

        assert not Customer.objects.filter(pk=customer.pk).exists()
        assert Subscription.objects.count() == 0

    def test_a_customer_stripe_does_not_have_is_kept_when_asked_not_to_forget_it(
        self, stripe_fake
    ):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        StripeSubscriptionFactory(customer=customer)
        stripe_fake.respond_with_error("GET", "/v1/customers/cus_1", "resource_missing")

        held = customer.sync(forget_missing=False)

        assert held is False
        assert Customer.objects.filter(pk=customer.pk).exists()
        assert Subscription.objects.count() == 1

    def test_a_customer_stripe_holds_is_synced_and_reported_held(self, stripe_fake):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stripe_holds(
            stripe_fake,
            "cus_1",
            subscription_payload("sub_1", "cus_1"),
            products={"prod_1": "Pro"},
        )

        held = customer.sync(forget_missing=False)

        assert held is True
        assert Subscription.objects.filter(stripe_id="sub_1").exists()

    def test_any_other_stripe_error_propagates_and_changes_nothing(self, stripe_fake):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        kept = StripeSubscriptionFactory(customer=customer, status="active")
        stripe_fake.respond("GET", "/v1/customers/cus_1", customer_payload("cus_1"))
        stripe_fake.become_unreachable("GET", "/v1/subscriptions")

        with pytest.raises(stripe.StripeError):
            customer.sync()

        kept.refresh_from_db()
        assert kept.status == "active"

    def test_an_error_other_than_a_missing_customer_does_not_delete_it(
        self, stripe_fake
    ):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stripe_fake.respond_with_error(
            "GET", "/v1/customers/cus_1", "api_key_expired", status=401
        )

        with pytest.raises(stripe.StripeError):
            customer.sync()

        assert Customer.objects.filter(pk=customer.pk).exists()

    def test_the_customer_row_is_re_read_before_stripe_is_asked_anything(
        self, stripe_fake
    ):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stripe_holds(stripe_fake, "cus_1")

        with CaptureQueriesContext(connection) as queries:
            customer.sync()

        first = next(q["sql"] for q in queries if not q["sql"].startswith("SAVEPOINT"))
        assert first.startswith("SELECT") and "mvp_payments_stripe_customer" in first

    def test_a_failure_in_a_sync_keeps_the_customers_details_out_of_its_report(
        self, stripe_fake, rf, monkeypatch
    ):
        """An error report lists each frame's locals."""
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stripe_fake.respond(
            "GET",
            "/v1/customers/cus_1",
            customer_payload("cus_1", email=PERSONAL_EMAIL),
        )

        def fail(self, stripe_client):
            raise RuntimeError

        monkeypatch.setattr(Customer, "product_names", fail)

        with pytest.raises(RuntimeError) as raised:
            customer.sync()

        report = ExceptionReporter(
            rf.post("/"), raised.type, raised.value, raised.tb
        ).get_traceback_html()
        assert "sync" in report
        assert PERSONAL_EMAIL not in report

    def test_a_customer_deleted_meanwhile_is_a_quiet_no_op(self, stripe_fake):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        Customer.objects.filter(pk=customer.pk).delete()

        customer.sync()

        assert stripe_fake.requests == []

    def test_a_subscription_with_a_missing_field_is_logged_and_the_rest_are_written(
        self, stripe_fake, caplog
    ):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        malformed = {**subscription_payload("sub_bad", "cus_1")}
        del malformed["items"]
        StripeSubscriptionFactory(customer=customer, stripe_id="sub_bad")
        stripe_holds(
            stripe_fake,
            "cus_1",
            malformed,
            subscription_payload("sub_good", "cus_1", product="prod_a"),
            products={"prod_a": "Pro"},
        )

        with caplog.at_level(logging.ERROR, logger="mvp_payments.stripe.models"):
            customer.sync()

        assert set(Subscription.objects.values_list("stripe_id", flat=True)) == {
            "sub_bad",
            "sub_good",
        }
        assert "sub_bad" in caplog.text
        assert PERSONAL_EMAIL not in caplog.text

    def test_product_names_come_from_the_cache_and_only_the_rest_are_asked_for(
        self, stripe_fake
    ):
        cache.set(
            Catalogue.KEY,
            [{"id": "price_1", "product": {"id": "prod_a", "name": "Renamed"}}],
            3600,
        )
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stripe_holds(
            stripe_fake,
            "cus_1",
            subscription_payload("sub_1", "cus_1", product="prod_a"),
            subscription_payload("sub_2", "cus_1", product="prod_archived"),
            products={"prod_archived": "Archived"},
        )

        customer.sync()

        assert stripe_fake.paths("GET").count("/v1/products/prod_a") == 0
        assert stripe_fake.paths("GET").count("/v1/products/prod_archived") == 1
        assert dict(Subscription.objects.values_list("stripe_id", "product_name")) == {
            "sub_1": "Renamed",
            "sub_2": "Archived",
        }


@pytest.mark.django_db(transaction=True)
class TestCustomerSyncHoldsNoLockWhileStripeIsSlow:
    @pytest.fixture
    def transactions_open(self, stripe_fake, monkeypatch):
        """Record, for each request to Stripe, whether a transaction was open."""
        seen: list[tuple[str, bool]] = []
        answer = stripe_fake.request

        def spy(method, url, *args, **kwargs):
            seen.append(
                (url.split("?")[0].rsplit("/v1", 1)[-1], connection.in_atomic_block)
            )
            return answer(method, url, *args, **kwargs)

        monkeypatch.setattr(stripe_fake, "request", spy)
        return seen

    def test_only_the_final_list_of_subscriptions_is_asked_inside_the_lock(
        self, stripe_fake, transactions_open
    ):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stripe_holds(
            stripe_fake,
            "cus_1",
            subscription_payload("sub_1", "cus_1", product="prod_a"),
            products={"prod_a": "Pro"},
        )

        customer.sync()

        assert transactions_open == [
            ("/customers/cus_1", False),
            ("/subscriptions", False),
            ("/products/prod_a", False),
            ("/subscriptions", True),
        ]

    def test_stripe_timing_out_leaves_the_row_unlocked_and_unchanged(
        self, stripe_fake, transactions_open
    ):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stripe_fake.become_unreachable("GET", "/v1/customers/cus_1")

        with pytest.raises(stripe.APIConnectionError):
            customer.sync()

        assert transactions_open == [("/customers/cus_1", False)]
        assert Customer.objects.filter(pk=customer.pk).exists()


@pytest.mark.django_db
class TestCustomerErase:
    def test_the_customer_is_deleted_at_stripe_and_then_here(self, stripe_fake):
        subscription = StripeSubscriptionFactory(customer__stripe_id="cus_1")
        other = StripeSubscriptionFactory()
        stripe_fake.respond(
            "DELETE",
            "/v1/customers/cus_1",
            customer_payload("cus_1", deleted=True),
        )

        subscription.customer.erase()

        assert stripe_fake.paths() == ["/v1/customers/cus_1"]
        assert list(Customer.objects.all()) == [other.customer]
        assert list(Subscription.objects.all()) == [other]

    def test_a_customer_stripe_no_longer_has_is_deleted_here(self, stripe_fake):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stripe_fake.respond_with_error(
            "DELETE", "/v1/customers/cus_1", "resource_missing"
        )

        customer.erase()

        assert not Customer.objects.exists()

    @pytest.mark.parametrize(
        "refuse",
        [
            pytest.param(
                lambda fake: fake.become_unreachable("DELETE", "/v1/customers/cus_1"),
                id="unreachable",
            ),
            pytest.param(
                lambda fake: fake.respond_with_error(
                    "DELETE", "/v1/customers/cus_1", "account_invalid", status=400
                ),
                id="refused",
            ),
        ],
    )
    def test_when_stripe_does_not_delete_the_customer_nothing_changes(
        self, stripe_fake, refuse
    ):
        subscription = StripeSubscriptionFactory(customer__stripe_id="cus_1")
        refuse(stripe_fake)

        with pytest.raises(stripe.StripeError):
            subscription.customer.erase()

        assert Subscription.objects.filter(pk=subscription.pk).exists()

    def test_the_error_raised_never_carries_stripes_message(self, stripe_fake):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stripe_fake.respond_with_message_echoing(
            "DELETE", "/v1/customers/cus_1", "sk_test_not_a_real_key"
        )

        with pytest.raises(stripe.StripeError) as raised:
            customer.erase()

        assert "sk_test" not in str(raised.value)
        assert raised.value.__cause__ is None
        assert raised.value.__suppress_context__


@pytest.mark.django_db
class TestCustomerClientReference:
    def test_the_reference_uses_only_characters_the_pricing_table_accepts(self):
        reference = Customer.client_reference(UserFactory())

        assert re.fullmatch(r"[A-Za-z0-9_-]+", reference)

    def test_the_reference_starts_with_the_users_primary_key(self):
        user = UserFactory()

        assert Customer.client_reference(user).startswith(f"{user.pk}_")

    def test_two_users_get_different_references(self):
        first, second = UserFactory(), UserFactory()

        assert Customer.client_reference(first) != Customer.client_reference(second)

    def test_the_same_user_always_gets_the_same_reference(self):
        user = UserFactory()

        assert Customer.client_reference(user) == Customer.client_reference(user)


def completed_checkout(fake, reference, customer="cus_new", mode="subscription"):
    fake.respond(
        "GET",
        "/v1/checkout/sessions/cs_1",
        checkout_session_payload(
            "cs_1", client_reference_id=reference, customer=customer, mode=mode
        ),
    )


@pytest.mark.django_db
class TestCustomerFromCheckout:
    def test_a_valid_reference_ties_a_new_customer_to_the_user(self, stripe_fake):
        user = UserFactory()
        completed_checkout(stripe_fake, Customer.client_reference(user))

        customer = Customer.from_checkout("cs_1")

        assert (customer.user, customer.stripe_id) == (user, "cus_new")
        assert Customer.objects.get().pk == customer.pk

    def test_a_user_who_subscribes_again_keeps_the_same_customer(self, stripe_fake):
        existing = StripeCustomerFactory(stripe_id="cus_new")
        completed_checkout(stripe_fake, Customer.client_reference(existing.user))

        customer = Customer.from_checkout("cs_1")

        assert customer == existing
        assert Customer.objects.count() == 1

    def test_a_second_customer_for_a_user_is_refused_and_logged_with_both_ids(
        self, stripe_fake, caplog
    ):
        existing = StripeCustomerFactory(stripe_id="cus_first")
        completed_checkout(
            stripe_fake, Customer.client_reference(existing.user), customer="cus_second"
        )

        with caplog.at_level("ERROR"):
            result = Customer.from_checkout("cs_1")

        assert result is None
        assert [c.stripe_id for c in Customer.objects.all()] == ["cus_first"]
        messages = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
        assert any("cus_first" in m and "cus_second" in m for m in messages)

    def test_a_customer_already_recorded_for_another_user_is_not_taken_over(
        self, stripe_fake
    ):
        owner = StripeCustomerFactory(stripe_id="cus_new")
        newcomer = UserFactory()
        completed_checkout(stripe_fake, Customer.client_reference(newcomer))

        result = Customer.from_checkout("cs_1")

        assert result is None
        assert Customer.objects.get().user == owner.user

    def test_a_bare_primary_key_ties_nobody(self, stripe_fake):
        user = UserFactory()
        completed_checkout(stripe_fake, str(user.pk))

        assert Customer.from_checkout("cs_1") is None
        assert Customer.objects.count() == 0

    def test_a_tampered_signature_ties_nobody(self, stripe_fake):
        user = UserFactory()
        reference = Customer.client_reference(user)
        completed_checkout(
            stripe_fake, reference[:-1] + ("0" if reference[-1] != "0" else "1")
        )

        assert Customer.from_checkout("cs_1") is None
        assert Customer.objects.count() == 0

    def test_another_users_signature_ties_nobody(self, stripe_fake):
        attacker, victim = UserFactory(), UserFactory()
        signature = Customer.client_reference(attacker).partition("_")[2]
        completed_checkout(stripe_fake, f"{victim.pk}_{signature}")

        assert Customer.from_checkout("cs_1") is None
        assert Customer.objects.count() == 0

    def test_a_reference_for_a_user_who_no_longer_exists_ties_nobody(self, stripe_fake):
        user = UserFactory()
        reference = Customer.client_reference(user)
        user.delete()
        completed_checkout(stripe_fake, reference)

        assert Customer.from_checkout("cs_1") is None
        assert Customer.objects.count() == 0

    @pytest.mark.parametrize("reference", [None, ""])
    def test_a_session_with_no_reference_ties_nobody(self, stripe_fake, reference):
        completed_checkout(stripe_fake, reference)

        assert Customer.from_checkout("cs_1") is None

    def test_a_session_with_no_customer_ties_nobody(self, stripe_fake):
        completed_checkout(
            stripe_fake, Customer.client_reference(UserFactory()), customer=None
        )

        assert Customer.from_checkout("cs_1") is None
        assert Customer.objects.count() == 0

    @pytest.mark.parametrize("mode", ["payment", "setup"])
    def test_a_session_not_in_subscription_mode_ties_nobody(self, stripe_fake, mode):
        completed_checkout(
            stripe_fake, Customer.client_reference(UserFactory()), mode=mode
        )

        assert Customer.from_checkout("cs_1") is None
        assert Customer.objects.count() == 0

    def test_stripe_being_unreachable_is_raised(self, stripe_fake):
        stripe_fake.become_unreachable("GET", "/v1/checkout/sessions/cs_1")

        with pytest.raises(stripe.APIConnectionError):
            Customer.from_checkout("cs_1")

    def test_a_customer_the_webhook_records_meanwhile_is_returned_not_an_error(
        self, stripe_fake
    ):
        """The webhook and the return view both tie a first purchase, and can collide."""
        user = UserFactory()
        completed_checkout(stripe_fake, Customer.client_reference(user))

        with recorded_first(user, "cus_new"):
            customer = Customer.from_checkout("cs_1")

        assert customer == Customer.objects.get()
        assert (customer.user, customer.stripe_id) == (user, "cus_new")

    def test_a_reference_signed_before_the_secret_key_was_rotated_still_ties_the_user(
        self, stripe_fake, settings
    ):
        user = UserFactory()
        completed_checkout(stripe_fake, Customer.client_reference(user))
        settings.SECRET_KEY_FALLBACKS = [settings.SECRET_KEY]
        settings.SECRET_KEY = "a-key-rotated-in-while-the-checkout-was-open"

        customer = Customer.from_checkout("cs_1")

        assert customer.user == user

    def test_a_reference_signed_with_a_key_since_dropped_ties_nobody(
        self, stripe_fake, settings
    ):
        user = UserFactory()
        completed_checkout(stripe_fake, Customer.client_reference(user))
        settings.SECRET_KEY = "a-key-rotated-in-while-the-checkout-was-open"
        settings.SECRET_KEY_FALLBACKS = []

        assert Customer.from_checkout("cs_1") is None
        assert Customer.objects.count() == 0


COUNTS_AS_SUBSCRIBED = {"active", "trialing"}
HAS_ENDED = {"canceled", "incomplete_expired"}


@pytest.mark.django_db
class TestSubscriptionQuerySet:
    @pytest.mark.parametrize(
        "status",
        [
            *Subscription.Status.values,
            pytest.param("a_status_not_yet_invented", id="unknown"),
        ],
    )
    def test_a_user_is_subscribed_for_exactly_the_statuses_that_count(self, status):
        subscription = StripeSubscriptionFactory(status=status)

        answer = (
            Subscription.objects.for_user(subscription.customer.user)
            .subscribed()
            .exists()
        )

        assert answer is (status in COUNTS_AS_SUBSCRIBED)

    @pytest.mark.parametrize(
        "status",
        [
            *Subscription.Status.values,
            pytest.param("a_status_not_yet_invented", id="unknown"),
        ],
    )
    def test_current_keeps_every_subscription_that_has_not_ended(self, status):
        subscription = StripeSubscriptionFactory(status=status)

        current = Subscription.objects.for_user(subscription.customer.user).current()

        assert current.exists() is (status not in HAS_ENDED)

    def test_a_subscription_set_to_cancel_at_period_end_still_counts(self):
        subscription = StripeSubscriptionFactory(
            status="active", cancel_at_period_end=True
        )

        assert Subscription.objects.for_user(subscription.customer.user).subscribed()

    def test_a_user_with_no_customer_is_not_subscribed(self):
        assert not Subscription.objects.for_user(UserFactory()).subscribed().exists()

    def test_a_user_with_a_customer_and_no_subscription_is_not_subscribed(self):
        customer = StripeCustomerFactory()

        assert not Subscription.objects.for_user(customer.user).subscribed().exists()

    def test_any_one_subscription_that_counts_is_enough(self):
        customer = StripeCustomerFactory()
        StripeSubscriptionFactory(customer=customer, status="canceled")
        StripeSubscriptionFactory(customer=customer, status="past_due")
        StripeSubscriptionFactory(customer=customer, status="trialing")

        assert Subscription.objects.for_user(customer.user).subscribed().exists()

    def test_several_subscriptions_none_of_which_count_do_not_add_up_to_one(self):
        customer = StripeCustomerFactory()
        StripeSubscriptionFactory(customer=customer, status="canceled")
        StripeSubscriptionFactory(customer=customer, status="unpaid")

        assert not Subscription.objects.for_user(customer.user).subscribed().exists()

    def test_anyone_not_signed_in_is_not_subscribed(self):
        StripeSubscriptionFactory()

        assert not Subscription.objects.for_user(AnonymousUser()).exists()

    def test_a_user_who_was_never_saved_is_not_subscribed(self):
        StripeSubscriptionFactory()

        assert not Subscription.objects.for_user(get_user_model()()).exists()

    def test_only_the_named_users_subscriptions_are_returned(self):
        mine = StripeSubscriptionFactory()
        StripeSubscriptionFactory()

        assert list(Subscription.objects.for_user(mine.customer.user)) == [mine]

    def test_the_current_subscription_is_the_one_with_the_latest_period(self):
        customer = StripeCustomerFactory()
        StripeSubscriptionFactory(
            customer=customer, current_period_end="2026-01-01T00:00:00Z"
        )
        newest = StripeSubscriptionFactory(
            customer=customer, current_period_end="2026-06-01T00:00:00Z"
        )

        current = Subscription.objects.for_user(customer.user).subscribed().first()

        assert current == newest

    def test_there_is_no_current_subscription_when_none_counts(self):
        subscription = StripeSubscriptionFactory(status="canceled")

        current = (
            Subscription.objects.for_user(subscription.customer.user)
            .subscribed()
            .first()
        )

        assert current is None


@pytest.mark.django_db
class TestCustomerPortalUrl:
    def test_asks_stripe_for_a_portal_session_for_this_customer_and_returns_its_url(
        self, stripe_fake
    ):
        stripe_fake.respond(
            "POST",
            "/v1/billing_portal/sessions",
            {"id": "bps_1", "object": "billing_portal.session", "url": "https://x/p"},
        )
        customer = StripeCustomerFactory(stripe_id="cus_9")

        url = customer.portal_url("https://site.example/back/")

        assert url == "https://x/p"
        ((_, _, params),) = stripe_fake.requests
        assert params == {
            "customer": ["cus_9"],
            "return_url": ["https://site.example/back/"],
        }

    def test_a_flow_is_passed_through_to_stripe(self, stripe_fake):
        stripe_fake.respond(
            "POST",
            "/v1/billing_portal/sessions",
            {"id": "bps_1", "object": "billing_portal.session", "url": "https://x/p"},
        )
        customer = StripeCustomerFactory()

        customer.portal_url(
            "https://site.example/back/", {"type": "payment_method_update"}
        )

        ((_, _, params),) = stripe_fake.requests
        assert params["flow_data[type]"] == ["payment_method_update"]

    def test_a_stripe_failure_is_raised(self, stripe_fake):
        stripe_fake.become_unreachable("POST", "/v1/billing_portal/sessions")

        with pytest.raises(stripe.StripeError):
            StripeCustomerFactory().portal_url("https://site.example/back/")


@pytest.mark.django_db
class TestCustomerPlanChangeFlow:
    def test_a_customer_with_one_subscription_is_led_to_changing_that_one(self):
        customer = StripeCustomerFactory()
        subscription = StripeSubscriptionFactory(customer=customer, status="active")

        flow = customer.plan_change_flow("https://site.example/back/")

        assert flow == {
            "type": "subscription_update",
            "subscription_update": {"subscription": subscription.stripe_id},
            "after_completion": {
                "type": "redirect",
                "redirect": {"return_url": "https://site.example/back/"},
            },
        }

    def test_a_subscription_that_does_not_count_is_not_led_to(self):
        customer = StripeCustomerFactory()
        StripeSubscriptionFactory(customer=customer, status="canceled")

        assert customer.plan_change_flow("https://site.example/back/") is None

    def test_several_subscriptions_leave_the_choice_to_the_portal(self):
        customer = StripeCustomerFactory()
        StripeSubscriptionFactory(customer=customer, status="active")
        StripeSubscriptionFactory(customer=customer, status="trialing")

        assert customer.plan_change_flow("https://site.example/back/") is None

    def test_one_subscribed_beside_one_past_due_leaves_the_choice_to_the_portal(self):
        """The subscriptions page lists both, so opening on one would be a guess."""
        customer = StripeCustomerFactory()
        StripeSubscriptionFactory(customer=customer, status="active")
        StripeSubscriptionFactory(customer=customer, status="past_due")

        assert customer.plan_change_flow("https://site.example/back/") is None

    def test_one_past_due_subscription_alone_is_not_led_to(self):
        customer = StripeCustomerFactory()
        StripeSubscriptionFactory(customer=customer, status="past_due")

        assert customer.plan_change_flow("https://site.example/back/") is None


@pytest.mark.django_db
class TestCustomerForUser:
    def test_finds_the_users_own_customer(self, user):
        customer = StripeCustomerFactory(user=user)
        StripeCustomerFactory()

        assert Customer.for_user(user) == customer

    def test_a_user_with_no_customer_has_none(self, user):
        StripeCustomerFactory()

        assert Customer.for_user(user) is None

    def test_someone_not_signed_in_has_none(self):
        assert Customer.for_user(AnonymousUser()) is None


SESSIONS = "/v1/checkout/sessions"
CUSTOMERS = "/v1/customers"
SUCCESS = "https://site.example/back/?session_id={CHECKOUT_SESSION_ID}"
CANCEL = "https://site.example/plans/"


@pytest.fixture
def session_created(stripe_fake):
    stripe_fake.respond("POST", CUSTOMERS, customer_payload("cus_made"))
    stripe_fake.respond(
        "DELETE", "/v1/customers/cus_made", customer_payload("cus_made", deleted=True)
    )
    stripe_fake.respond(
        "POST",
        SESSIONS,
        {
            "id": "cs_1",
            "object": "checkout.session",
            "url": "https://checkout.stripe.com/c/pay/cs_1",
        },
    )
    return stripe_fake


@pytest.fixture
def emailed(user):
    user.email = "pat@example.com"
    user.save()
    return user


@contextmanager
def recorded_first(user, stripe_id):
    """Record a customer for the user just before the code starts writing, as a racing request would."""
    done = False

    def record(execute, sql, params, many, context):
        nonlocal done
        if not done and sql.lstrip().upper().startswith(("SAVEPOINT", "INSERT")):
            done = True
            Customer.objects.bulk_create([Customer(user=user, stripe_id=stripe_id)])
        return execute(sql, params, many, context)

    with connection.execute_wrapper(record):
        yield


def posted(fake, path):
    return [
        params for method, p, params in fake.requests if (method, p) == ("POST", path)
    ]


@pytest.mark.django_db
class TestCustomerStartCheckout:
    def test_asks_stripe_for_a_subscription_session_and_returns_its_address(
        self, session_created, user
    ):
        url = Customer.start_checkout(user, "price_1", SUCCESS, CANCEL)

        assert url == "https://checkout.stripe.com/c/pay/cs_1"
        (params,) = posted(session_created, SESSIONS)
        assert params["mode"] == ["subscription"]
        assert params["line_items[0][price]"] == ["price_1"]
        assert params["line_items[0][quantity]"] == ["1"]
        assert params["client_reference_id"] == [Customer.client_reference(user)]
        assert params["allow_promotion_codes"] == ["true"]
        assert params["success_url"] == [SUCCESS]
        assert params["cancel_url"] == [CANCEL]

    def test_a_person_with_a_customer_is_checked_out_as_that_customer(
        self, session_created, user
    ):
        StripeCustomerFactory(user=user, stripe_id="cus_mine")

        Customer.start_checkout(user, "price_1", SUCCESS, CANCEL)

        (params,) = posted(session_created, SESSIONS)
        assert params["customer"] == ["cus_mine"]
        assert "customer_email" not in params
        assert posted(session_created, CUSTOMERS) == []

    def test_a_person_with_no_customer_has_one_made_first_and_checks_out_as_it(
        self, session_created, emailed
    ):
        """So a second checkout can never make a second customer the site does not know."""
        Customer.start_checkout(emailed, "price_1", SUCCESS, CANCEL)

        (made,) = posted(session_created, CUSTOMERS)
        assert made["email"] == ["pat@example.com"]
        assert Customer.objects.get(user=emailed).stripe_id == "cus_made"
        (params,) = posted(session_created, SESSIONS)
        assert params["customer"] == ["cus_made"]
        assert "customer_email" not in params

    def test_the_customer_made_carries_the_users_key_so_stripe_can_trace_it_back(
        self, session_created, user
    ):
        Customer.start_checkout(user, "price_1", SUCCESS, CANCEL)

        (made,) = posted(session_created, CUSTOMERS)
        assert made["metadata[user_pk]"] == [str(user.pk)]

    def test_an_account_with_no_email_has_a_customer_made_without_one(
        self, session_created, user
    ):
        Customer.start_checkout(user, "price_1", SUCCESS, CANCEL)

        (made,) = posted(session_created, CUSTOMERS)
        assert "email" not in made
        (params,) = posted(session_created, SESSIONS)
        assert params["customer"] == ["cus_made"]

    def test_a_customer_recorded_meanwhile_by_another_request_is_the_one_used(
        self, session_created, user
    ):
        with recorded_first(user, "cus_first"):
            Customer.start_checkout(user, "price_1", SUCCESS, CANCEL)

        assert Customer.objects.get(user=user).stripe_id == "cus_first"
        (params,) = posted(session_created, SESSIONS)
        assert params["customer"] == ["cus_first"]

    def test_the_customer_made_in_a_lost_race_is_deleted_at_stripe(
        self, session_created, user
    ):
        with recorded_first(user, "cus_first"):
            customer = Customer.make_for(user)

        assert customer.stripe_id == "cus_first"
        assert session_created.paths("DELETE") == ["/v1/customers/cus_made"]

    def test_the_customer_made_and_recorded_is_not_deleted(self, session_created, user):
        Customer.make_for(user)

        assert session_created.paths("DELETE") == []

    def test_a_lost_race_is_won_when_stripe_will_not_delete_the_extra_customer(
        self, session_created, user, caplog
    ):
        session_created.become_unreachable("DELETE", "/v1/customers/cus_made")

        with recorded_first(user, "cus_first"):
            customer = Customer.make_for(user)

        assert customer.stripe_id == "cus_first"
        assert "APIConnectionError" in caplog.text
        assert "canned outage" not in caplog.text

    def test_a_customer_stripe_could_not_make_is_raised_and_nothing_recorded(
        self, stripe_fake, user
    ):
        stripe_fake.become_unreachable("POST", CUSTOMERS)

        with pytest.raises(stripe.StripeError):
            Customer.start_checkout(user, "price_1", SUCCESS, CANCEL)

        assert not Customer.objects.exists()
        assert posted(stripe_fake, SESSIONS) == []

    def test_a_customer_stripe_no_longer_has_is_replaced_and_the_session_made_for_the_new_one(
        self, session_created, emailed
    ):
        user = emailed
        stripe_fake = session_created
        StripeCustomerFactory(user=user, stripe_id="cus_gone")
        stripe_fake.respond_with_error(
            "GET", "/v1/customers/cus_gone", "resource_missing"
        )
        stripe_fake.respond_in_turn(
            "POST",
            SESSIONS,
            [
                (
                    {
                        "error": {
                            "type": "invalid_request_error",
                            "code": "resource_missing",
                        }
                    },
                    404,
                ),
                (
                    {
                        "id": "cs_2",
                        "object": "checkout.session",
                        "url": "https://checkout.stripe.com/c/pay/cs_2",
                    },
                    200,
                ),
            ],
        )

        url = Customer.start_checkout(user, "price_1", SUCCESS, CANCEL)

        assert url == "https://checkout.stripe.com/c/pay/cs_2"
        assert Customer.objects.get(user=user).stripe_id == "cus_made"
        first, second = posted(stripe_fake, SESSIONS)
        assert first["customer"] == ["cus_gone"]
        assert second["customer"] == ["cus_made"]
        (made,) = posted(stripe_fake, CUSTOMERS)
        assert made["email"] == ["pat@example.com"]

    def test_a_refusal_that_is_not_about_the_customer_is_raised(
        self, stripe_fake, user
    ):
        customer = StripeCustomerFactory(user=user, stripe_id="cus_mine")
        stripe_fake.respond_with_error("POST", SESSIONS, "resource_missing")
        stripe_fake.respond(
            "GET", "/v1/customers/cus_mine", customer_payload("cus_mine")
        )
        stripe_fake.respond_with_list("/v1/subscriptions", [])

        with pytest.raises(stripe.InvalidRequestError):
            Customer.start_checkout(user, "price_made_up", SUCCESS, CANCEL)

        assert Customer.objects.filter(pk=customer.pk).exists()

    def test_a_missing_price_is_raised_without_asking_stripe_for_the_customer(
        self, stripe_fake, user
    ):
        customer = StripeCustomerFactory(user=user, stripe_id="cus_mine")
        stripe_fake.respond(
            "POST",
            SESSIONS,
            {
                "error": {
                    "type": "invalid_request_error",
                    "code": "resource_missing",
                    "param": "line_items[0][price]",
                }
            },
            404,
        )

        with pytest.raises(stripe.InvalidRequestError):
            Customer.start_checkout(user, "price_made_up", SUCCESS, CANCEL)

        assert Customer.objects.filter(pk=customer.pk).exists()
        assert [method for method, _, _ in stripe_fake.requests] == ["POST"]

    def test_a_stripe_failure_is_raised(self, stripe_fake, user):
        StripeCustomerFactory(user=user, stripe_id="cus_mine")
        stripe_fake.become_unreachable("POST", SESSIONS)

        with pytest.raises(stripe.StripeError):
            Customer.start_checkout(user, "price_1", SUCCESS, CANCEL)


@pytest.mark.django_db
class TestEmailedEvent:
    def test_the_first_claim_of_an_event_is_granted(self):
        assert EmailedEvent.objects.claim("evt_1") is True
        assert EmailedEvent.objects.filter(event_id="evt_1").count() == 1

    def test_a_second_claim_of_the_same_event_is_refused(self):
        EmailedEvent.objects.claim("evt_1")

        assert EmailedEvent.objects.claim("evt_1") is False
        assert EmailedEvent.objects.filter(event_id="evt_1").count() == 1

    def test_a_refused_claim_does_not_spoil_the_surrounding_transaction(self):
        with transaction.atomic():
            EmailedEvent.objects.claim("evt_1")
            EmailedEvent.objects.claim("evt_1")

            assert EmailedEvent.objects.count() == 1

    def test_a_released_event_can_be_claimed_again(self):
        EmailedEvent.objects.claim("evt_1")

        EmailedEvent.objects.release("evt_1")

        assert not EmailedEvent.objects.filter(event_id="evt_1").exists()
        assert EmailedEvent.objects.claim("evt_1") is True

    def test_releasing_an_event_never_claimed_is_harmless(self):
        EmailedEvent.objects.release("evt_never")

    def test_a_row_older_than_thirty_days_is_removed_on_a_new_claim(self):
        old = EmailedEventFactory(event_id="evt_old")
        EmailedEvent.objects.filter(pk=old.pk).update(
            created=timezone.now() - timedelta(days=31)
        )
        recent = EmailedEventFactory(event_id="evt_recent")
        EmailedEvent.objects.filter(pk=recent.pk).update(
            created=timezone.now() - timedelta(days=29)
        )

        EmailedEvent.objects.claim("evt_new")

        assert sorted(EmailedEvent.objects.values_list("event_id", flat=True)) == [
            "evt_new",
            "evt_recent",
        ]

    def test_a_refused_claim_prunes_nothing(self):
        EmailedEvent.objects.claim("evt_1")
        old = EmailedEventFactory(event_id="evt_old")
        EmailedEvent.objects.filter(pk=old.pk).update(
            created=timezone.now() - timedelta(days=31)
        )

        EmailedEvent.objects.claim("evt_1")

        assert EmailedEvent.objects.filter(event_id="evt_old").exists()
