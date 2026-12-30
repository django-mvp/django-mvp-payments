"""The signal a project listens to in order to act on the events Stripe sends."""

from django.dispatch import Signal

stripe_event_received = Signal()
"""Sent once for each verified Stripe webhook event, after the app has handled it.

The sender is ``stripe.Event``. Receivers are called with:

* ``event``: the verified ``stripe.Event``.
* ``customer``: the ``Customer`` the event is about, read after the app brought it
  into step with Stripe, or ``None`` when the event is about no customer the site keeps.

It is sent for every event type Stripe delivers to the endpoint, including types the app
ignores. It is sent after the transaction the request runs in, if any, commits, and with
``send_robust``, so a receiver that raises is logged and does not change the answer.
"""
