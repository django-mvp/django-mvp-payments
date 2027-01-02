"""The admin shows the records and offers no way to alter them."""

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.models import Permission
from django.contrib.messages import get_messages
from django.db import connection, models
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from mvp_payments.stripe import admin as stripe_admin
from mvp_payments.stripe.limits import RateLimit
from mvp_payments.stripe.models import Customer, Subscription
from tests.factories import (
    StripeCustomerFactory,
    StripeSubscriptionFactory,
    UserFactory,
)
from tests.stripe_fake import customer_payload, product_payload, subscription_payload

pytestmark = [pytest.mark.django_db]

SUBSCRIPTIONS = "admin:mvp_payments_stripe_subscription_"
CUSTOMERS = "admin:mvp_payments_stripe_customer_"


@pytest.fixture
def superuser():
    return get_user_model().objects.create_superuser("root", "root@example.com", "pw")


@pytest.fixture
def admin_client(client, superuser):
    client.force_login(superuser)
    return client


def staff_with(*codenames):
    staff = UserFactory(is_staff=True)
    staff.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    return staff


class TestListing:
    def test_a_superuser_lists_subscriptions(self, admin_client):
        subscription = StripeSubscriptionFactory(stripe_id="sub_listed")

        response = admin_client.get(reverse(f"{SUBSCRIPTIONS}changelist"))

        assert response.status_code == 200
        assert list(response.context["cl"].result_list) == [subscription]

    def test_subscriptions_are_filtered_by_status(self, admin_client):
        active = StripeSubscriptionFactory(status="active")
        StripeSubscriptionFactory(status="canceled")

        response = admin_client.get(
            reverse(f"{SUBSCRIPTIONS}changelist"), {"status__exact": "active"}
        )

        assert list(response.context["cl"].result_list) == [active]

    @pytest.mark.parametrize("term", ["ada", "ada@example.com", "sub_ada", "cus_ada"])
    def test_subscriptions_are_found_by_username_email_or_stripe_id(
        self, admin_client, term
    ):
        customer = StripeCustomerFactory(
            stripe_id="cus_ada",
            user=UserFactory(username="ada", email="ada@example.com"),
        )
        wanted = StripeSubscriptionFactory(customer=customer, stripe_id="sub_ada")
        StripeSubscriptionFactory()

        response = admin_client.get(reverse(f"{SUBSCRIPTIONS}changelist"), {"q": term})

        assert list(response.context["cl"].result_list) == [wanted]

    @pytest.mark.parametrize("term", ["ada", "ada@example.com", "cus_ada"])
    def test_customers_are_found_by_username_email_or_stripe_id(
        self, admin_client, term
    ):
        wanted = StripeCustomerFactory(
            stripe_id="cus_ada",
            user=UserFactory(username="ada", email="ada@example.com"),
        )
        StripeCustomerFactory()

        response = admin_client.get(reverse(f"{CUSTOMERS}changelist"), {"q": term})

        assert list(response.context["cl"].result_list) == [wanted]

    def test_the_subscription_list_runs_the_same_queries_for_one_row_or_several(
        self, admin_client, django_assert_num_queries
    ):
        url = reverse(f"{SUBSCRIPTIONS}changelist")
        StripeSubscriptionFactory()
        admin_client.get(url)  # warm the per-process caches the first request fills
        with CaptureQueriesContext(connection) as one_row:
            admin_client.get(url)
        StripeSubscriptionFactory.create_batch(5)

        with django_assert_num_queries(len(one_row)):
            admin_client.get(url)


class TestChangeView:
    def test_a_subscription_shows_its_values(self, admin_client):
        subscription = StripeSubscriptionFactory(
            customer=StripeCustomerFactory(
                stripe_id="cus_shown", user=UserFactory(username="grace")
            ),
            stripe_id="sub_shown",
            status="past_due",
            price_id="price_shown",
            product_name="Gold",
            amount=1500,
            currency="jpy",
            current_period_end="2026-06-01T00:00:00Z",
        )

        response = admin_client.get(
            reverse(f"{SUBSCRIPTIONS}change", args=[subscription.pk])
        )

        content = response.content.decode()
        assert response.status_code == 200
        for shown in (
            "grace",
            "cus_shown",
            "sub_shown",
            "Past due",
            "price_shown",
            "Gold",
            "1,500 JPY",
        ):
            assert shown in content

    def test_a_status_the_app_does_not_know_is_shown_as_stored(self, admin_client):
        subscription = StripeSubscriptionFactory(status="a_status_not_yet_invented")

        response = admin_client.get(
            reverse(f"{SUBSCRIPTIONS}change", args=[subscription.pk])
        )

        assert "a_status_not_yet_invented" in response.content.decode()

    def test_a_price_with_no_amount_shows_none(self, admin_client):
        subscription = StripeSubscriptionFactory(amount=None)

        response = admin_client.get(
            reverse(f"{SUBSCRIPTIONS}change", args=[subscription.pk])
        )

        assert response.status_code == 200

    def test_a_customer_shows_its_values(self, admin_client):
        customer = StripeCustomerFactory(
            stripe_id="cus_shown", user=UserFactory(username="grace")
        )

        response = admin_client.get(reverse(f"{CUSTOMERS}change", args=[customer.pk]))

        content = response.content.decode()
        assert "cus_shown" in content
        assert "grace" in content


class TestNothingCanBeAlteredHere:
    def test_a_superuser_is_refused_adding(self, admin_client):
        assert admin_client.get(reverse(f"{SUBSCRIPTIONS}add")).status_code == 403
        assert admin_client.get(reverse(f"{CUSTOMERS}add")).status_code == 403

    def test_a_superuser_cannot_change_a_record_by_posting(self, admin_client):
        subscription = StripeSubscriptionFactory(status="active")

        response = admin_client.post(
            reverse(f"{SUBSCRIPTIONS}change", args=[subscription.pk]),
            {"status": "canceled", "product_name": "Changed"},
        )

        subscription.refresh_from_db()
        assert response.status_code == 403
        assert (subscription.status, subscription.product_name) == ("active", "Pro")

    def test_a_superuser_cannot_delete_a_record(self, admin_client):
        subscription = StripeSubscriptionFactory()
        customer = subscription.customer

        for name, record in ((SUBSCRIPTIONS, subscription), (CUSTOMERS, customer)):
            url = reverse(f"{name}delete", args=[record.pk])
            assert admin_client.get(url).status_code == 403
            assert admin_client.post(url, {"post": "yes"}).status_code == 403

        assert Subscription.objects.filter(pk=subscription.pk).exists()
        assert Customer.objects.filter(pk=customer.pk).exists()

    def test_the_bulk_delete_action_is_not_offered(self, admin_client):
        StripeSubscriptionFactory()

        for name in (SUBSCRIPTIONS, CUSTOMERS):
            response = admin_client.get(reverse(f"{name}changelist"))
            choices = response.context["action_form"].fields["action"].choices
            assert "delete_selected" not in dict(choices)

    def test_the_bulk_delete_action_cannot_be_posted_either(self, admin_client):
        subscription = StripeSubscriptionFactory()

        admin_client.post(
            reverse(f"{SUBSCRIPTIONS}changelist"),
            {
                "action": "delete_selected",
                "_selected_action": [subscription.pk],
                "post": "yes",
            },
        )

        assert Subscription.objects.filter(pk=subscription.pk).exists()

    def test_the_changelist_offers_no_add_link(self, admin_client):
        response = admin_client.get(reverse(f"{SUBSCRIPTIONS}changelist"))

        assert response.context["has_add_permission"] is False


class TestDeletingAUserStillWorks:
    def test_the_user_admin_deletes_a_user_with_a_customer_and_its_subscriptions(
        self, admin_client
    ):
        subscription = StripeSubscriptionFactory()
        user = subscription.customer.user
        url = reverse("admin:demo_user_delete", args=[user.pk])

        confirmation = admin_client.get(url)
        assert confirmation.status_code == 200
        assert not confirmation.context["perms_lacking"]

        admin_client.post(url, {"post": "yes"})

        assert not get_user_model().objects.filter(pk=user.pk).exists()
        assert not Customer.objects.filter(pk=subscription.customer_id).exists()
        assert not Subscription.objects.filter(pk=subscription.pk).exists()


class TestWhoMaySee:
    def test_a_staff_user_with_view_permission_sees_the_list(self, client):
        client.force_login(staff_with("view_subscription"))

        response = client.get(reverse(f"{SUBSCRIPTIONS}changelist"))

        assert response.status_code == 200

    def test_a_staff_user_without_view_permission_sees_nothing(self, client):
        client.force_login(UserFactory(is_staff=True))

        assert client.get(reverse(f"{SUBSCRIPTIONS}changelist")).status_code == 403
        index = client.get(reverse("admin:index")).content.decode()
        assert "Stripe subscriptions" not in index


class TestAdminKeepsSecretsOut:
    def test_no_page_of_the_app_shows_either_secret(self, admin_client, settings):
        subscription = StripeSubscriptionFactory()
        pages = [
            reverse(f"{SUBSCRIPTIONS}changelist"),
            reverse(f"{SUBSCRIPTIONS}change", args=[subscription.pk]),
            reverse(f"{CUSTOMERS}changelist"),
            reverse(f"{CUSTOMERS}change", args=[subscription.customer_id]),
        ]
        secrets = [
            settings.MVP_PAYMENTS["STRIPE_SECRET_KEY"],
            settings.MVP_PAYMENTS["STRIPE_WEBHOOK_SECRET"],
        ]

        for page in pages:
            response = admin_client.get(page)
            assert response.status_code == 200
            for secret in secrets:
                assert secret not in response.content.decode()


class TestTheCustomersSubscriptions:
    def test_a_customer_page_lists_its_subscriptions_and_no_others(self, admin_client):
        customer = StripeCustomerFactory()
        own = StripeSubscriptionFactory(customer=customer)
        StripeSubscriptionFactory()

        response = admin_client.get(reverse(f"{CUSTOMERS}change", args=[customer.pk]))

        (inline,) = response.context["inline_admin_formsets"]
        assert [form.original for form in inline] == [own]

    def test_the_list_offers_no_way_to_add_change_or_delete_a_subscription(
        self, admin_client
    ):
        customer = StripeSubscriptionFactory().customer

        response = admin_client.get(reverse(f"{CUSTOMERS}change", args=[customer.pk]))

        (inline,) = response.context["inline_admin_formsets"]
        assert not inline.has_add_permission
        assert not inline.has_change_permission
        assert not inline.has_delete_permission


TEST_DASHBOARD = "https://dashboard.stripe.com/test"


class TestLinksToStripe:
    def test_a_customer_page_links_to_the_customer_in_stripes_test_dashboard(
        self, admin_client
    ):
        customer = StripeCustomerFactory(stripe_id="cus_linked")

        response = admin_client.get(reverse(f"{CUSTOMERS}change", args=[customer.pk]))

        link = f'href="{TEST_DASHBOARD}/customers/cus_linked"'
        assert link in response.content.decode()

    def test_a_subscription_page_links_to_the_subscription_and_its_customer(
        self, admin_client
    ):
        subscription = StripeSubscriptionFactory(
            stripe_id="sub_linked",
            customer=StripeCustomerFactory(stripe_id="cus_linked"),
        )

        response = admin_client.get(
            reverse(f"{SUBSCRIPTIONS}change", args=[subscription.pk])
        )

        content = response.content.decode()
        assert f'href="{TEST_DASHBOARD}/subscriptions/sub_linked"' in content
        assert f'href="{TEST_DASHBOARD}/customers/cus_linked"' in content

    @pytest.mark.parametrize(
        ("key", "address"),
        [
            ("sk_live_x", "https://dashboard.stripe.com/customers/cus_1"),
            ("rk_live_x", "https://dashboard.stripe.com/customers/cus_1"),
            ("sk_test_x", f"{TEST_DASHBOARD}/customers/cus_1"),
            ("rk_test_x", f"{TEST_DASHBOARD}/customers/cus_1"),
        ],
    )
    def test_the_dashboard_is_the_one_for_the_keys_mode(self, settings, key, address):
        settings.MVP_PAYMENTS = {**settings.MVP_PAYMENTS, "STRIPE_SECRET_KEY": key}

        assert stripe_admin.dashboard_url("customers", "cus_1") == address


def stripe_holds(stripe_fake, customer_id, *subscriptions):
    stripe_fake.respond(
        "GET", f"/v1/customers/{customer_id}", customer_payload(customer_id)
    )
    stripe_fake.respond_with_list("/v1/subscriptions", list(subscriptions))
    stripe_fake.respond("GET", "/v1/products/prod_1", product_payload("prod_1", "Pro"))


def sync(client, name, *records):
    return client.post(
        reverse(f"{name}changelist"),
        {
            "action": "sync_from_stripe",
            "_selected_action": [record.pk for record in records],
        },
        follow=True,
    )


def messages_of(response):
    return [str(message) for message in get_messages(response.wsgi_request)]


class TestSyncFromStripe:
    def test_a_selected_customer_is_brought_into_step_with_stripe(
        self, admin_client, stripe_fake
    ):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stale = StripeSubscriptionFactory(customer=customer, stripe_id="sub_gone")
        stripe_holds(stripe_fake, "cus_1", subscription_payload("sub_1", "cus_1"))

        sync(admin_client, CUSTOMERS, customer)

        synced = Subscription.objects.filter(customer=customer)
        assert list(synced.values_list("stripe_id", flat=True)) == ["sub_1"]
        assert not Subscription.objects.filter(pk=stale.pk).exists()

    def test_a_selected_subscription_syncs_its_customer(
        self, admin_client, stripe_fake
    ):
        subscription = StripeSubscriptionFactory(
            customer=StripeCustomerFactory(stripe_id="cus_1"),
            stripe_id="sub_1",
            status="active",
        )
        stripe_holds(
            stripe_fake,
            "cus_1",
            subscription_payload("sub_1", "cus_1", status="past_due"),
        )

        sync(admin_client, SUBSCRIPTIONS, subscription)

        subscription.refresh_from_db()
        assert subscription.status == "past_due"

    def test_staff_who_may_only_view_can_sync(self, client, stripe_fake):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        stripe_holds(stripe_fake, "cus_1", subscription_payload("sub_1", "cus_1"))
        client.force_login(staff_with("view_customer", "view_subscription"))

        sync(client, CUSTOMERS, customer)

        assert Subscription.objects.filter(stripe_id="sub_1").exists()

    def test_a_customer_stripe_has_no_record_of_is_kept(
        self, admin_client, stripe_fake
    ):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        kept = StripeSubscriptionFactory(customer=customer)
        stripe_fake.respond_with_error("GET", "/v1/customers/cus_1", "resource_missing")

        response = sync(admin_client, CUSTOMERS, customer)

        assert Customer.objects.filter(pk=customer.pk).exists()
        assert Subscription.objects.filter(pk=kept.pk).exists()
        assert any("cus_1" in message for message in messages_of(response))

    def test_stripe_failing_changes_nothing_and_names_the_customer(
        self, admin_client, stripe_fake
    ):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        kept = StripeSubscriptionFactory(customer=customer, status="active")
        stripe_fake.respond("GET", "/v1/customers/cus_1", customer_payload("cus_1"))
        stripe_fake.become_unreachable("GET", "/v1/subscriptions")

        response = sync(admin_client, CUSTOMERS, customer)

        kept.refresh_from_db()
        assert kept.status == "active"
        assert any("cus_1" in message for message in messages_of(response))

    def test_customers_past_the_rate_limit_are_left_as_they_were(
        self, admin_client, stripe_fake, monkeypatch
    ):
        monkeypatch.setattr(
            stripe_admin, "SYNC_LIMIT", RateLimit("admin-sync-test", 1, 60)
        )
        first = StripeCustomerFactory(stripe_id="cus_1")
        second = StripeCustomerFactory(stripe_id="cus_2")
        kept = StripeSubscriptionFactory(customer=second, stripe_id="sub_kept")
        stripe_holds(stripe_fake, "cus_1", subscription_payload("sub_1", "cus_1"))
        stripe_fake.respond("GET", "/v1/customers/cus_2", customer_payload("cus_2"))

        response = sync(admin_client, CUSTOMERS, first, second)

        assert Subscription.objects.filter(stripe_id="sub_1").exists()
        assert Subscription.objects.filter(pk=kept.pk).exists()
        assert any("cus_2" in message for message in messages_of(response))


class TestFilteringByCancellation:
    def test_subscriptions_are_filtered_by_whether_they_end_with_the_period(
        self, admin_client
    ):
        ending = StripeSubscriptionFactory(cancel_at_period_end=True)
        StripeSubscriptionFactory(cancel_at_period_end=False)

        response = admin_client.get(
            reverse(f"{SUBSCRIPTIONS}changelist"),
            {"cancel_at_period_end__exact": "1"},
        )

        assert list(response.context["cl"].result_list) == [ending]


class HandleOnlyUser(AbstractBaseUser):
    """A user model with a username and no email address."""

    handle = models.CharField(max_length=40, unique=True)
    USERNAME_FIELD = "handle"

    class Meta:
        abstract = True


class TestSearchFields:
    def test_a_user_model_with_no_email_field_is_searched_by_username_alone(self):
        assert stripe_admin.user_search_fields(HandleOnlyUser) == ("user__handle",)

    def test_a_user_model_with_an_email_field_is_searched_by_both(self):
        assert stripe_admin.user_search_fields(get_user_model()) == (
            "user__username",
            "user__email",
        )
