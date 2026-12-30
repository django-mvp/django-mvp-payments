"""The signal a verified webhook event is announced with."""

import logging

import pytest
import stripe
from django.db import transaction

from mvp_payments.stripe.models import Customer, Subscription
from mvp_payments.stripe.signals import stripe_event_received
from tests.factories import (
    StripeCustomerFactory,
    StripeSubscriptionFactory,
    UserFactory,
)
from tests.stripe_fake import (
    checkout_session_payload,
    customer_payload,
    event_payload,
    product_payload,
    sign_webhook,
    subscription_payload,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def received(django_capture_on_commit_callbacks):
    """Collect what the signal carries, running the callbacks a commit would."""
    calls = []

    def receiver(sender, **kwargs):
        calls.append({"sender": sender, **kwargs})

    stripe_event_received.connect(receiver, weak=False)
    yield calls
    stripe_event_received.disconnect(receiver)


@pytest.fixture
def post(deliver, django_capture_on_commit_callbacks):
    def deliver_and_commit(payload, signature=None):
        with django_capture_on_commit_callbacks(execute=True):
            return deliver(payload, signature)

    return deliver_and_commit


def stripe_holds(fake, customer_id, *subscriptions):
    fake.respond("GET", f"/v1/customers/{customer_id}", customer_payload(customer_id))
    fake.respond_with_list("/v1/subscriptions", list(subscriptions))
    fake.respond("GET", "/v1/products/prod_1", product_payload("prod_1", "Pro"))


def subscription_updated(status="active"):
    return event_payload(
        "customer.subscription.updated",
        subscription_payload("sub_1", "cus_1", status=status),
        stripe_id="evt_sub",
    )


class TestTheSignalIsSentAfterTheCustomerIsSynced:
    def test_the_receiver_sees_the_synced_records_and_the_customer(
        self, post, stripe_fake, received
    ):
        customer = StripeCustomerFactory(stripe_id="cus_1")
        StripeSubscriptionFactory(customer=customer, stripe_id="sub_1", status="active")
        stripe_holds(
            stripe_fake, "cus_1", subscription_payload("sub_1", "cus_1", status="past_due")
        )
        seen = []
        stripe_event_received.connect(
            lambda sender, **kwargs: seen.append(Subscription.objects.get().status),
            weak=False,
            dispatch_uid="status-at-signal",
        )

        response = post(subscription_updated(status="active"))

        stripe_event_received.disconnect(dispatch_uid="status-at-signal")
        assert response.status_code == 200
        assert seen == ["past_due"]
        (call,) = received
        assert isinstance(call["event"], stripe.Event)
        assert call["event"].id == "evt_sub"
        assert call["event"].type == "customer.subscription.updated"
        assert call["customer"] == customer

    def test_a_checkout_carries_the_customer_it_recorded(
        self, post, stripe_fake, received
    ):
        user = UserFactory()
        stripe_fake.respond(
            "GET",
            "/v1/checkout/sessions/cs_1",
            checkout_session_payload(
                "cs_1",
                client_reference_id=Customer.client_reference(user),
                customer="cus_new",
            ),
        )
        stripe_holds(stripe_fake, "cus_new", subscription_payload("sub_new", "cus_new"))

        post(
            event_payload(
                "checkout.session.completed",
                checkout_session_payload(
                    "cs_1", client_reference_id="ignored", customer="cus_new"
                ),
            )
        )

        (call,) = received
        assert call["customer"] == Customer.objects.get(user=user)

    def test_a_customer_deleted_at_stripe_is_none(self, post, stripe_fake, received):
        StripeCustomerFactory(stripe_id="cus_1")
        stripe_fake.respond_with_error("GET", "/v1/customers/cus_1", "resource_missing")

        post(event_payload("customer.deleted", customer_payload("cus_1")))

        (call,) = received
        assert call["customer"] is None


class TestTheSignalIsSentForEveryVerifiedEvent:
    def test_an_event_type_the_app_ignores_is_announced_with_its_customer(
        self, post, received
    ):
        customer = StripeCustomerFactory(stripe_id="cus_1")

        response = post(
            event_payload(
                "invoice.payment_failed",
                {"id": "in_1", "object": "invoice", "customer": "cus_1"},
            )
        )

        assert response.status_code == 200
        (call,) = received
        assert call["event"].type == "invoice.payment_failed"
        assert call["customer"] == customer

    def test_an_event_about_nobody_the_site_keeps_carries_none(self, post, received):
        post(
            event_payload(
                "invoice.paid",
                {"id": "in_1", "object": "invoice", "customer": "cus_stranger"},
            )
        )

        (call,) = received
        assert call["customer"] is None

    def test_an_event_with_no_customer_in_it_carries_none(self, post, received):
        post(event_payload("ping", {"object": "ping"}))

        (call,) = received
        assert call["customer"] is None


class TestTheSignalWaitsForTheTransactionTheRequestRunsIn:
    def test_a_receiver_hears_nothing_until_it_commits(
        self, deliver, received, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks() as callbacks:
            with transaction.atomic():
                deliver(event_payload("ping", {"object": "ping"}))
                heard_inside = len(received)

        assert heard_inside == 0
        assert len(callbacks) == 1
        callbacks[0]()
        assert len(received) == 1


class TestTheSignalIsNotSentWhenStripeWillSendTheEventAgain:
    def test_a_bad_signature_sends_nothing(self, post, received):
        payload = subscription_updated()

        response = post(payload, sign_webhook(payload, secret="whsec_someone_else"))

        assert response.status_code == 400
        assert received == []

    def test_a_sync_that_fails_sends_nothing(self, post, stripe_fake, received):
        StripeCustomerFactory(stripe_id="cus_1")
        stripe_fake.respond_with_error("GET", "/v1/customers/cus_1", "api_error")

        response = post(subscription_updated())

        assert response.status_code == 500
        assert received == []

    def test_the_retry_that_succeeds_sends_it(self, post, stripe_fake, received):
        StripeCustomerFactory(stripe_id="cus_1")
        stripe_fake.respond_with_error("GET", "/v1/customers/cus_1", "api_error")
        post(subscription_updated())
        stripe_holds(stripe_fake, "cus_1")

        post(subscription_updated())

        assert [call["event"].id for call in received] == ["evt_sub"]


class TestAReceiverThatFails:
    @pytest.fixture
    def failing(self):
        def receiver(sender, **kwargs):
            raise RuntimeError("jane@example.com")

        stripe_event_received.connect(receiver, weak=False, dispatch_uid="failing")
        yield
        stripe_event_received.disconnect(dispatch_uid="failing")

    def test_it_does_not_make_the_webhook_fail_or_stop_the_others(
        self, post, received, failing, caplog
    ):
        caplog.set_level(logging.DEBUG)

        response = post(event_payload("ping", {"object": "ping"}))

        assert response.status_code == 200
        assert len(received) == 1

    def test_the_log_names_the_event_and_holds_none_of_its_body(
        self, post, failing, caplog
    ):
        body = {"object": "ping", "email": "jane@example.com"}

        post(event_payload("ping", body, stripe_id="evt_failed"))

        ours = [
            record.getMessage()
            for record in caplog.records
            if record.name == "mvp_payments.stripe.views"
        ]
        assert len(ours) == 1
        assert "evt_failed" in ours[0]
        assert "ping" in ours[0]
        assert "jane@example.com" not in ours[0]
