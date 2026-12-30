"""Fixtures shared by the Stripe app's tests."""

import pytest
from django.urls import reverse

from tests.stripe_fake import sign_webhook


@pytest.fixture
def url():
    return reverse("payments:stripe-webhook")


@pytest.fixture
def deliver(client, url):
    """Post a webhook body, signed unless told otherwise."""

    def post(payload, signature=None, **headers):
        if signature is None:
            signature = sign_webhook(payload)
        return client.post(
            url,
            data=payload,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE=signature,
            **headers,
        )

    return post
