# Plan — 006 Billing emails

**Spec:** `spec.md` (approved) · **Research:** `research.md`

## Summary

The Stripe app connects one receiver to `stripe_event_received`. For `invoice.paid`,
`invoice.payment_failed` and `customer.subscription.trial_will_end` it checks the email's setting,
finds the site account the event's customer belongs to, claims the event in a small table so it
is emailed once, asks Stripe for the invoice or subscription as it holds it now, and sends a
plain-text and an HTML message through the project's email backend. The claim is released when
nothing was sent. Every failure is logged by event identifier and type and never reaches the
webhook's answer. The three emails start from the agreed prototype's templates and its two row
components; everything behind them is rebuilt test-first.

## Technical context

Python 3.12+, Django 5.2–6.1, django-mvp 0.51+ (its email layout and per-person preferences),
Cotton, stripe 17 through the `stripe-lite` extra, uv. Tests use pytest with `tests/stripe_fake.py`
for Stripe and Django's in-memory email outbox. No new dependency. One small model and its
migration.

## Constitution check

| Article | How the plan meets it |
|---|---|
| II Simplicity, III Anti-abstraction | One module, `mvp_payments/stripe/emails.py`, holds one `BillingEmail` class and a small subclass per email (three callers exist). No registry and no plug-in point; a project replaces a template |
| V Security | An email goes only to the site account's address. The failure log names the event's identifier and type. No template is given a secret or a Stripe response wholesale |
| VI Documentation | Each setting, component and template name is documented in the group that adds it |
| VIII i18n | Every string is marked. Language and time zone come from the person's preferences |
| X Cohesion | What shares a noun lives on a class: `BillingEmail` holds the event type, setting and template prefix, with `recipient()`, `render()` and `send()`, and each subclass its own `fetch()` and `context()`. `claim()` and `release()` are methods of `EmailedEvent`'s manager. The signal receiver is a thin module-level function |
| XI Provider app | The email says what Stripe reported, written from what Stripe holds, with every amount as Stripe states it. The note of emailed events holds the identifier only. The constitution is rewritten as the spec's "Rules this changes" says |
| XII No SDK outside the app | The SDK is used only inside `mvp_payments.stripe` |
| XIII Installed, not wired | The pages stay gated on installation. The emails are each turned on by a setting, off by default, per the rewrite |
| XV Money | Every amount through `Money`, tested in a two-decimal and a zero-decimal currency |

## Approach

- **Settings.** `STRIPE_EMAIL_RECEIPT`, `STRIPE_EMAIL_PAYMENT_FAILED` and `STRIPE_EMAIL_TRIAL_ENDING`
  join `conf.DEFAULTS` as `False`. `check_settings` reports one that is not a bool under a new
  error id beside E004.
- **Claim.** `EmailedEvent(event_id unique, created)` in the Stripe app, with `claim(event_id)` and
  `release(event_id)` on its manager. `claim()` creates the row inside `transaction.atomic()` (a
  savepoint), so an `IntegrityError` means already emailed without spoiling the caller's
  transaction, and removes rows older than thirty days. D1 in `decisions.md`.
- **Receiver.** A thin `send_for_event(sender, event, customer, **kwargs)`, connected in
  `StripeConfig.ready()` with a `dispatch_uid`, picks the `BillingEmail` subclass for the event's
  type and calls `send()`. Nothing is done for another type, a setting that is off, a `None`
  customer, or an account with no address or inactive. Any exception releases the claim and is
  logged with `logger.error` as the event's identifier, its type and the exception's class name,
  never `logger.exception`, never the message (which can carry an address or part of a key), the
  same as `announce()`.
- **Writing from Stripe.** Receipt: retrieve the invoice and read every line with auto-paging;
  name each line's product from `Catalogue.cached()` and then `products.retrieve` for the rest,
  and each tax by `tax_rates.retrieve`. "Total paid" is `amount_paid`; when Stripe's `total` differs
  (credit applied) the receipt also shows that total, so every row is one Stripe states. No
  receipt unless `amount_paid > 0` on an invoice that bills a subscription. Failed payment:
  retrieve the invoice and stop unless it is open and bills a subscription (an uncollectible
  invoice is not open; see decision D3); the plan falls back to Stripe's product as the receipt's
  does. Trial: retrieve the subscription and stop unless it is trialing; preview the next invoice
  with `schedule=<id>` when the subscription has a schedule, otherwise `subscription=<id>`; read
  the schedule's next phase. Cancelling means `cancel_at_period_end`, or `cancel_at` at or before
  `trial_end`. A payment method is on file when the subscription's default payment method or
  default source, or the customer's invoice default payment method or default source, is set.
  Timestamps use the existing `from_epoch()`.
- **Rendering.** `BillingEmail.render()` renders the subject first and hands it to both bodies
  inside the recipient's language and time zone, read with
  `registry.get_preferences(user)["locale"]`: `.get("language") or settings.LANGUAGE_CODE` (a
  project with one language has no language key) and the time zone key, which always exists. The
  nine templates live under `mvp_payments/templates/mvp_payments/stripe/email/`. The trial's date
  and wording are built in the context.
- **Components.** `<c-stripe.email.summary>` and `<c-stripe.email.summary-row>` under
  `cotton/stripe/email/`, inline styles, colours from django-mvp's email brand.
- **Documents.** Each group documents its names in `docs/reference/stripe-app.md` and
  `stripe-events.md`. The how-to, the constitution, README, AGENTS, GOALS and CONTEXT rewrites,
  ADR 0018 and the changelog fragment land with the developer story. The demo's event list for
  `stripe listen` gains the three types.

## Risks

- Stripe's object shapes for the pinned API version are read from the SDK's types and asserted in
  the fake's payloads; a field missing at runtime is a send that fails safe (nothing sent, logged).
- The signal runs inside the webhook's request, so a slow email backend slows the answer; the
  how-to says so.
