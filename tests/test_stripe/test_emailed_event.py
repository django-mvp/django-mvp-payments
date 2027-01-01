"""The record of which Stripe events the site has already emailed about."""

from datetime import timedelta

import pytest
from django.db import transaction
from django.utils import timezone

from mvp_payments.stripe.models import EmailedEvent
from tests.factories import EmailedEventFactory

pytestmark = pytest.mark.django_db


class TestClaim:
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
