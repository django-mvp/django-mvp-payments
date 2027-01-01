# Decisions — 006 Billing emails

Rationale too long to sit in `spec.md`, and the ambiguities resolved while specifying it. The
decisions under *Agreed with the prototype* were shown in the prototype (#146) and approved. The
rest were settled while specifying, from the code on main, the constitution and Stripe's
documented behaviour, and can be overruled at review.

## Agreed with the prototype

- **Updating payment details links the user subscriptions page**, not a billing-portal link. A
  portal session is short-lived and is created by a POST (ADR 0005), so an email cannot carry
  one. The page already holds the way through to the portal.
- **On the last failed attempt, paying the invoice comes first**; while Stripe will retry,
  updating payment details comes first. Once Stripe stops retrying, paying the open invoice is
  the only thing that keeps the subscription.
- **No greeting without a first name.**
- **The recipient is the site account's address**, not the one Stripe holds. The two can differ
  when a person changes their address on the site, and the site's is the one they manage here.
- **Plan names come from the site's records**, the name the user subscriptions page shows.
- **The receipt links Stripe's hosted invoice, and its PDF when Stripe gives one.**
- **Two new Cotton components lay out the receipt's rows**, `<c-stripe.email.summary>` and
  `<c-stripe.email.summary-row>`. None of django-mvp's email components holds a row of a label
  and an amount, and page components use daisyUI classes that mail clients never receive.
- **Each email has its own setting, all off by default.** A project still using Stripe's
  customer emails must never send two.

## Settled while specifying

### Four stories, not one or five

The three emails each serve something different a subscriber sets out to do: check what they
paid, put a failed payment right, decide whether to keep a plan after a trial. They are three
stories. Turning them on and replacing their templates is what a developer does, a fourth story,
kept apart because a developer's and a subscriber's stories are never merged. Sending once per
event, the language, the recipient and failure handling are safeguards that hold for all three,
so they are scenarios and shared requirements, not stories of their own.

### An email is written from what Stripe holds, not from the event

Article XI makes a verified event a prompt to ask Stripe for the current state. The event's
payload is authentic, but it can be stale by the time the email is written: a failed invoice may
have been paid on a retry, or a trialing subscription cancelled. Writing from the current state
also means an email not sent because the state moved on is never wrong. Stripe's preview of the
next invoice, a schedule's next phase and whether a payment method is on file are not in the
events' payloads, so the trial-ending email asks Stripe in any case.

### No receipt for an invoice that charged nothing, or bills no subscription

A free trial starts with an invoice for nothing, which Stripe marks paid. A receipt for it would
tell a person they paid when they did not. An invoice raised by hand in Stripe's dashboard bills
no subscription, and the package handles subscriptions only (README, "What this deliberately is
not"). The same subscription rule holds for a failed payment.

### Language and time zone come from django-mvp's preferences

The signal's receivers run without the person's request, so neither can be negotiated from a
browser. django-mvp keeps both for each person (`mvp/preferences.py`, the `locale` group),
defaulting to automatic and to `settings.TIME_ZONE`. Automatic has nothing to negotiate from here,
so it means the project's `LANGUAGE_CODE`.

### A failure sends nothing, and leaves the webhook's answer alone

The signal is sent with `send_robust`, and the webhook answers 200 whatever a receiver does, so an
email that fails cannot be retried by Stripe automatically. Answering 500 to make Stripe retry
would make Stripe resend an event the app has already recorded, for a reason that is not
Stripe's. The failure is logged by event identifier and type, like any receiver's, and the event
is not counted as emailed, so resending it from Stripe's dashboard sends the email.

### Once per event, with a note of what was emailed

Stripe delivers an event at least once. The emails remember which events they have been sent for.
Whether that note lives in the project's cache or in a small table is the plan's to decide; the
spec asks only that two deliveries, including two at once, send one email, and that a failed send
does not count. The Stripe app's existing cache check already warns about a cache that is not
shared between processes (`mvp_payments_stripe` cache check in `checks.py`). A table would be the
first record the Stripe app keeps that the provider did not report, which is why Article XI is
rewritten either way.

### The plan an early invoice names

`invoice.*` events do not sync the customer (`customer_for()` in `mvp_payments/stripe/views.py`),
and Stripe sends a new subscription's first `invoice.paid` around the same moment as its
`customer.subscription.created`. When the site does not yet hold the subscription, the email
names the product as Stripe does, rather than naming nothing or waiting.

### An inactive account gets no billing email

Django sends a password reset to no inactive account, and the same reasoning holds: a deactivated
account is one the site has stopped dealing with.

### The settings are checked at startup

A string such as `"False"` is truthy, so a value other than `True` or `False` would turn an email
on that the developer meant off. A system check names it, as the app's checks already do for its
other settings.

### Sending happens in the webhook's request

The emails go through the project's email backend inside the webhook's request. A project whose backend is slow sets one that queues. A background job of the package's own
would need a task runner the package does not depend on (Article VII).

### G1 is extended rather than a new goal added

The billing emails do for a provider's customer emails what G1 does for its pages: a project gets
them looking like the rest of its site without building them. Extending G1's wording keeps one
goal for one aim. A separate goal is the alternative if that reads as widening G1 too far.

## Settled while building

### D1 — A table remembers which events were emailed

FR-007 is a MUST. A cache entry is forgotten on a flush and guards nothing on the dummy cache or a
cache each worker keeps for itself, both of which the app's own checks warn about. A table, unique
on the event's identifier, is claimed before the email is written and removed when it cannot be
sent, so two deliveries at once send one email and a failed send does not count. It holds the
identifier and the time only. Rows older than thirty days go when a new one is claimed, so the table
stays small and `created` is left unindexed.

**ADR:** docs/adr/0018-the-stripe-app-reads-an-invoice-to-write-an-email.md

### D2 — The plan's own django-mvp and compliance pins are left as they are

Bringing the packages up to date finds django-mvp 0.54.0 capped out by this repository's
`<0.54` and django-mvp-compliance 0.6.9 requiring django-mvp below 0.53. Nothing here needs either
release, and compliance's own release is the one that lifts the hold.

**ADR:** none — a dependency note, not a decision about the package's design

### D3 — A failed payment is emailed only for an open invoice, as approved

FR-015 says the invoice must still be open. On an account whose retry settings mark an invoice
uncollectible after the last attempt, the final-attempt email may not go out. The approved words
are kept; the how-to names that retry setting. Raised in the report as a question for the spec.

**ADR:** none — a reading of an approved requirement

### D4 — A claim is released when there is nothing to send

The receiver claims an event before asking Stripe about it. When Stripe's answer means no email is
due, the claim is released with the failed ones, so a later delivery of the same event reads what
Stripe holds then. A claim is kept only for an email that was sent.

**ADR:** none — a detail of the receiver

### D5 — The how-to sits in the developer guide

The documentation layout check places a new page under `developer/` or `reference/`, and this
repository has no folder of its own declared for how-tos. The page is `docs/developer/`, linked
from `point-stripe-at-the-webhook.md`, rather than beside it.

**ADR:** none — a placement

### D6 — A discount is drawn as a deduction

The receipt shows a discount as a row with a minus sign in front of Stripe's positive amount. The
amount itself is untouched, so nothing is computed.

**ADR:** none — presentation
