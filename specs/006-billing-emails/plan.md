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
| II Simplicity, III Anti-abstraction | One module, `mvp_payments/stripe/emails.py`, holds a table of the three emails, a claim, a fetch, a context builder each and one `render_email()`. No registry and no plug-in point; a project replaces a template |
| V Security | An email goes only to the site account's address. The failure log names the event's identifier and type. No template is given a secret or a Stripe response wholesale |
| VI Documentation | Each setting, component and template name is documented in the group that adds it |
| VIII i18n | Every string is marked. Language and time zone come from the person's preferences |
| X Cohesion | The sending sits beside the signal and the records it reads, in the Stripe app |
| XI Provider app | The email says what Stripe reported, written from what Stripe holds, with every amount as Stripe states it. The note of emailed events holds the identifier only. The constitution is rewritten as the spec's "Rules this changes" says |
| XII No SDK outside the app | The SDK is used only inside `mvp_payments.stripe` |
| XIII Installed, not wired | The pages stay gated on installation. The emails are each turned on by a setting, off by default, per the rewrite |
| XV Money | Every amount through `Money`, tested in a two-decimal and a zero-decimal currency |

## Approach

- **Settings.** `STRIPE_EMAIL_RECEIPT`, `STRIPE_EMAIL_PAYMENT_FAILED` and `STRIPE_EMAIL_TRIAL_ENDING`
  join `conf.DEFAULTS` as `False`. `check_settings` reports one that is not a bool under a new
  error id beside E004.
- **Claim.** `EmailedEvent(event_id unique, created)` in the Stripe app. `claim(event_id)` creates
  the row (an `IntegrityError` means already emailed) and removes rows older than thirty days;
  `release(event_id)` deletes it. D1 in `decisions.md`.
- **Receiver.** `send_for_event(sender, event, customer, **kwargs)`, connected in
  `StripeConfig.ready()` with a `dispatch_uid`. It does nothing for another type, a setting that
  is off, a `None` customer, or an account with no address or inactive. It wraps the write and the
  send so that any exception releases the claim, logs the identifier and type and returns.
- **Writing from Stripe.** Receipt: retrieve the invoice with its lines, the product of each
  line and each tax rate's display name. Failed: retrieve the invoice and stop unless it is open.
  Trial: retrieve the subscription and stop unless it is trialing; read its schedule's next phase,
  the preview of the next invoice (`invoices.create_preview`), and whether a payment method is on
  file for the subscription or its customer. An invoice that bills no subscription, or charged
  nothing, sends no receipt.
- **Rendering.** `render_email(prefix, context)` renders the subject first and hands it to both
  bodies inside the recipient's language and time zone (django-mvp's preferences, falling back to
  `LANGUAGE_CODE` and `TIME_ZONE`). The nine templates live under
  `mvp_payments/templates/mvp_payments/stripe/email/`. The trial's date and wording are built in
  the context.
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
