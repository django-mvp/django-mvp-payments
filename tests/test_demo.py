"""The demo project, which is where the components get looked at as they land.

It is tested for the same reason ``test_app.py`` tests the template directory:
everything here fails quietly. A Cotton component that cannot be resolved
renders as empty output, a Tailwind class the packaged stylesheet does not emit
does nothing, and a navigation entry whose URL will not resolve is dropped from
the sidebar. None of that raises, so none of it shows up anywhere except in a
browser.
"""

import importlib.util
import logging
import re
from pathlib import Path

import pytest
import stripe
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.urls import reverse

from demo import settings as demo_settings
from mvp_payments.stripe.catalogue import Catalogue
from mvp_payments.stripe.models import Customer as StripeCustomer
from mvp_payments.stripe.models import Subscription as StripeSubscription
from tests.factories import StripeCustomerFactory, StripeSubscriptionFactory
from tests.stripe_fake import (
    customer_payload,
    event_payload,
    price_payload,
    product_payload,
    sign_webhook,
    subscription_payload,
)

SANDBOX_SUBSCRIBER_NAMES = ("regular.user", "staff.user", "other.subscriber")


class TestHomePage:
    def test_page_is_served(self, client, db):
        assert client.get("/").status_code == 200

    def test_page_is_drawn_inside_the_application_shell(self, home_page):
        assert "<aside" in home_page
        assert 'aria-label="Main navigation"' in home_page
        assert 'aria-label="Breadcrumbs"' in home_page
        current_step = re.search(
            r'<span aria-current="page">(.*?)</span>', home_page, re.S
        )
        assert re.sub(r"<[^>]+>|\s+", "", current_step.group(1)) == "Home"

    def test_title_names_the_page_and_the_site(self, home_page):
        title = re.search(r"<title>(.*?)</title>", home_page, re.S).group(1)
        assert " ".join(title.split()) == "Home | django-mvp-payments"


def load_demo_settings():
    """Run demo/settings.py afresh, so the environment it reads is the one the test set."""
    spec = importlib.util.spec_from_file_location(
        "demo_settings_probe", "demo/settings.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestDemoReach:
    def test_only_this_machine_may_reach_the_demo_unless_the_environment_lists_more(
        self, monkeypatch
    ):
        monkeypatch.setenv("DEMO_ALLOWED_HOSTS", "")

        assert load_demo_settings().ALLOWED_HOSTS == [
            "localhost",
            "127.0.0.1",
            "[::1]",
        ]

    def test_the_hosts_the_environment_lists_are_the_ones_allowed(self, monkeypatch):
        monkeypatch.setenv("DEMO_ALLOWED_HOSTS", "devserver, demo.example")

        assert load_demo_settings().ALLOWED_HOSTS == ["devserver", "demo.example"]

    def test_the_secret_key_comes_from_the_environment_when_it_is_there(
        self, monkeypatch
    ):
        monkeypatch.setenv("DEMO_SECRET_KEY", "not-the-published-one")

        assert load_demo_settings().SECRET_KEY == "not-the-published-one"


class TestDemoWebhookSecret:
    def test_the_secret_stripe_listen_prints_is_taken_from_the_environment(
        self, monkeypatch
    ):
        monkeypatch.setenv("STRIPE_TEST_WEBHOOK_SECRET", "whsec_from_stripe_listen")

        settings = load_demo_settings()

        assert (
            settings.MVP_PAYMENTS["STRIPE_WEBHOOK_SECRET"] == "whsec_from_stripe_listen"
        )

    def test_without_one_the_demo_still_has_a_value_so_it_runs(self, monkeypatch):
        monkeypatch.delenv("STRIPE_TEST_WEBHOOK_SECRET", raising=False)
        monkeypatch.setattr(Path, "exists", lambda self: False)

        settings = load_demo_settings()

        assert settings.MVP_PAYMENTS["STRIPE_WEBHOOK_SECRET"]


class TestDemoStripeReceiver:
    def deliver_event(self, client, event_type):
        payload = event_payload(
            event_type,
            {"id": "in_1", "object": "invoice", "customer": "cus_1"},
            stripe_id="evt_demo",
        )
        return client.post(
            reverse("payments:stripe-webhook"),
            data=payload,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE=sign_webhook(payload),
        )

    def test_a_failed_payment_is_logged_with_the_customer_and_the_event(
        self, client, db, caplog, stripe_fake, django_capture_on_commit_callbacks
    ):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        caplog.set_level(logging.WARNING, logger="demo.receivers")

        with django_capture_on_commit_callbacks(execute=True):
            self.deliver_event(client, "invoice.payment_failed")

        (record,) = caplog.records
        assert str(customer.pk) in record.getMessage()
        assert "evt_demo" in record.getMessage()

    def test_another_event_is_not_logged(
        self, client, db, caplog, stripe_fake, django_capture_on_commit_callbacks
    ):
        caplog.set_level(logging.WARNING, logger="demo.receivers")

        with django_capture_on_commit_callbacks(execute=True):
            self.deliver_event(client, "invoice.paid")

        assert caplog.records == []


class TestSidebarMenu:
    def test_the_home_page_is_linked(self, sidebar_navigation):
        assert 'href="/"' in sidebar_navigation

    def test_every_entry_leads_somewhere(self, home_page):
        assert 'href="None"' not in home_page

    def test_the_plans_page_is_linked(self, sidebar_navigation):
        assert 'href="/plans/"' in sidebar_navigation


class TestDemoCache:
    def test_the_demo_keeps_its_cache_in_files_in_an_ignored_directory_of_the_repo(
        self,
    ):
        settings = load_demo_settings()

        default = settings.CACHES["default"]
        location = Path(default["LOCATION"]).resolve()
        assert (
            default["BACKEND"] == "django.core.cache.backends.filebased.FileBasedCache"
        )
        assert settings.BASE_DIR in location.parents
        ignored = (settings.BASE_DIR / ".gitignore").read_text().splitlines()
        relative = location.relative_to(settings.BASE_DIR).as_posix()
        assert f"/{relative}/" in ignored or f"{relative}/" in ignored


class TestThemeSwitching:
    def test_every_configured_theme_is_offered_by_the_control(self, home_page):
        for theme in ("light", "dark", "corporate", "dracula"):
            assert f'data-set-theme="{theme}"' in home_page

    def test_the_sidebar_carries_the_configured_title(self, home_page):
        assert re.search(
            r'<span class="[^"]*\bmvp-sidebar-title\b[^"]*">django-mvp-payments</span>',
            home_page,
        )


@pytest.mark.django_db
class TestSeedDemoCommand:
    def subscriptions_of(self, username):
        user = get_user_model().objects.get(username=username)
        return StripeSubscription.objects.for_user(user)

    def test_regular_user_holds_two_active_subscriptions_in_different_currencies(self):
        call_command("seed_demo")

        subscriptions = list(self.subscriptions_of("regular.user").subscribed())
        assert len(subscriptions) == 2
        assert {subscription.status for subscription in subscriptions} == {"active"}
        assert len({subscription.currency for subscription in subscriptions}) == 2

    def test_staff_user_holds_a_trialing_subscription(self):
        call_command("seed_demo")

        assert list(
            self.subscriptions_of("staff.user").values_list("status", flat=True)
        ) == ["trialing"]

    def test_super_user_holds_no_customer_at_all(self):
        call_command("seed_demo")

        user = get_user_model().objects.get(username="super.user")
        assert not StripeCustomer.objects.filter(user=user).exists()

    def test_the_unlisted_subscriber_holds_a_subscription_of_their_own(self):
        call_command("seed_demo")

        assert self.subscriptions_of("other.subscriber").count() == 1

    def test_every_subscription_has_a_period_to_show(self):
        call_command("seed_demo")

        for subscription in StripeSubscription.objects.all():
            assert subscription.current_period_start < subscription.current_period_end

    def test_the_plans_are_primed_without_asking_stripe(self, stripe_fake):
        call_command("seed_demo")

        prices = Catalogue.prices()
        assert stripe_fake.requests == []
        assert {price["product"]["name"] for price in prices} == {
            "Basic",
            "Pro",
            "Team",
        }
        assert {price["recurring"]["interval"] for price in prices} == {
            "month",
            "year",
        }
        assert len(prices) == 6
        assert "price_demo_regular" in {price["id"] for price in prices}

    def test_the_subscription_seeded_for_the_regular_user_is_a_plan_on_offer(self):
        call_command("seed_demo")

        held = self.subscriptions_of("regular.user").get(product_name="Basic")
        offered = Catalogue.price(held.price_id)
        assert offered["product"]["name"] == "Basic"
        assert offered["unit_amount"] == held.amount

    def test_the_plans_page_shows_them_from_the_cache(self, client, stripe_fake):
        call_command("seed_demo")

        content = client.get("/plans/").content.decode()

        assert stripe_fake.requests == []
        for price in Catalogue.prices():
            assert f'id="mvp-payments-{price["id"]}"' in content

    def test_the_regular_users_own_plan_is_marked_as_theirs(self, client, stripe_fake):
        call_command("seed_demo")
        client.force_login(get_user_model().objects.get(username="regular.user"))

        response = client.get("/plans/")

        assert "price_demo_regular" in response.context["plans"]["held"]

    def test_running_it_twice_leaves_exactly_one_of_each_record(self):
        call_command("seed_demo")
        counts = (StripeCustomer.objects.count(), StripeSubscription.objects.count())
        call_command("seed_demo")

        assert get_user_model().objects.filter(username="regular.user").count() == 1
        assert (
            StripeCustomer.objects.count(),
            StripeSubscription.objects.count(),
        ) == counts


@pytest.mark.django_db
class TestSeedDemoAgainstTheSandbox:
    @pytest.fixture
    def sandbox(self, settings, stripe_fake):
        settings.DEV_ENV = {"STRIPE_TEST_SECRET_KEY": "sk_test_sandbox"}
        for name in SANDBOX_SUBSCRIBER_NAMES:
            stripe_fake.respond(
                "GET", f"/v1/customers/cus_{name}", customer_payload(f"cus_{name}")
            )
            stripe_fake.respond(
                "POST", f"/v1/customers/cus_{name}", customer_payload(f"cus_{name}")
            )
        stripe_fake.respond_with_list("/v1/customers", [])
        stripe_fake.respond_by(
            "POST",
            "/v1/customers",
            lambda params: customer_payload(f"cus_{params['name'][0]}"),
        )
        stripe_fake.respond_with_list(
            "/v1/prices",
            [
                price_payload(
                    "price_yearly",
                    self.sandbox_product(),
                    unit_amount=3600,
                    interval="year",
                ),
                price_payload("price_dear", self.sandbox_product(), unit_amount=999),
                price_payload("price_cheap", self.sandbox_product(), unit_amount=399),
            ],
        )
        stripe_fake.respond_with_list("/v1/subscriptions", [])
        stripe_fake.respond("GET", "/v1/products/prod_1", self.sandbox_product())
        stripe_fake.respond(
            "POST",
            "/v1/payment_methods/pm_card_visa/attach",
            {"id": "pm_visa", "object": "payment_method"},
        )
        stripe_fake.respond(
            "POST", "/v1/subscriptions", subscription_payload("sub_1", "cus_x")
        )
        return stripe_fake

    @staticmethod
    def sandbox_product():
        return {**product_payload("prod_1", "Plan"), "active": True}

    @staticmethod
    def subscriptions_created(fake):
        return {
            params["customer"][0]: params
            for method, path, params in fake.requests
            if (method, path) == ("POST", "/v1/subscriptions")
        }

    def test_each_subscriber_gets_one_on_the_cheapest_monthly_price(self, sandbox):
        call_command("seed_demo")

        created = self.subscriptions_created(sandbox)
        assert set(created) == {
            "cus_regular.user",
            "cus_staff.user",
            "cus_other.subscriber",
        }
        for params in created.values():
            assert params["items[0][price]"] == ["price_cheap"]
        assert created["cus_staff.user"]["trial_period_days"] == ["14"]
        assert "trial_period_days" not in created["cus_regular.user"]

    def test_somebody_already_subscribed_is_not_given_a_second(self, sandbox):
        sandbox.respond_with_list(
            "/v1/subscriptions", [subscription_payload("sub_held", "cus_x")]
        )

        call_command("seed_demo")

        assert self.subscriptions_created(sandbox) == {}

    def test_the_sdks_process_wide_key_is_never_set(self, sandbox):
        call_command("seed_demo")

        assert sandbox.requests
        assert stripe.api_key is None

    def test_plans_primed_by_an_offline_run_are_forgotten(self, sandbox):
        cache.set(Catalogue.KEY, [{"id": "price_demo_regular"}], 3600)

        call_command("seed_demo")

        assert cache.get(Catalogue.KEY) is None

    def test_super_user_is_left_with_nothing(self, sandbox):
        call_command("seed_demo")

        user = get_user_model().objects.get(username="super.user")
        assert not StripeCustomer.objects.filter(user=user).exists()

    def test_invented_subscriptions_from_an_offline_run_are_removed(self, sandbox):
        StripeSubscriptionFactory(stripe_id="sub_demo_regular")

        call_command("seed_demo")

        assert not StripeSubscription.objects.filter(
            stripe_id__startswith="sub_demo_"
        ).exists()

    def test_each_subscriber_is_recorded_by_the_stripe_app_from_the_sandbox(
        self, sandbox, stripe_fake
    ):
        call_command("seed_demo")

        recorded = dict(
            StripeCustomer.objects.values_list("user__username", "stripe_id")
        )
        assert recorded == {
            "regular.user": "cus_regular.user",
            "staff.user": "cus_staff.user",
            "other.subscriber": "cus_other.subscriber",
        }
        assert "/v1/customers/cus_regular.user" in stripe_fake.paths("GET")


@pytest.mark.django_db
class TestDemoSettings:
    def test_the_demo_passes_every_system_check_even_a_warning(self, settings):
        # The suite keeps its cache in memory; the demo's own is the one a
        # reader runs on.
        settings.CACHES = demo_settings.CACHES

        call_command("check", fail_level="WARNING")
