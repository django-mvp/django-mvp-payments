# Tasks: Billing emails

Ordered. Test-first wherever there is behaviour. The prototype's templates and the two row
components are the starting point; its `proto_` keys, direct call, demo page and seed command are
not carried over. A task documents a public name where it adds it.

## Phase 1 — Foundational: settings, the note of emailed events, the receiver

### Group 1

- [ ] T001 `mvp_payments/stripe/conf.py` three bool settings in `DEFAULTS`, `BOOLEANS`
  tuple; `checks.check_settings` reports any set to a non-bool under a new id, naming the
  setting, and W002 knows them. Tests in `tests/test_stripe/test_checks.py`. Document in
  `docs/reference/stripe-app.md`.
- [ ] T002 `EmailedEvent` model, migration, `claim()` and `release()` with the thirty-day
  pruning, in `mvp_payments/stripe/models.py`. Tests: a second claim of one identifier fails, a
  released one can be claimed again, an old row is removed. Document the model.
- [ ] T003 `mvp_payments/stripe/emails.py`: the table of the three emails, the receiver
  connected in `StripeConfig.ready()`, recipient lookup (site account, address, active), claim and
  release around one send, failure logging by identifier and type, `render_email()` in the
  recipient's language and time zone, the shared base context and the base layout template. Tests
  through the real webhook with `stripe_fake`: setting off sends nothing; an unknown customer, no
  address and an inactive account send nothing; a send that fails leaves the webhook's answer
  unchanged and releases the claim; a repeated and a concurrent delivery send one.

## Phase 2 — User Story 1: a subscriber checks what they paid (P1)

### Group 2

- [ ] T004 [US1] `<c-stripe.email.summary>` and `<c-stripe.email.summary-row>`; reference entries
  with attributes. Component tests in `tests/test_components/test_stripe.py`.
- [ ] T005 [US1] Receipt: fetch the invoice, its lines' products and tax rates' names; context,
  subject, text and HTML templates; no receipt for a zero or non-subscription invoice; plan from
  the site's record or Stripe's product; line labels for credit, remaining time and seats; hosted
  invoice and PDF links; no greeting without a first name. Tests for scenarios 1–7 including JPY.
  Document in `docs/reference/stripe-events.md`.

## Phase 3 — User Story 2: a subscriber whose payment failed (P1)

### Group 3

- [ ] T006 [US2] Failed payment: fetch the invoice, stop unless open and subscription-billing;
  retry and final variants with the order of links; the link to the user subscriptions page is
  absolute. Tests for scenarios 1–5, and one that follows the link signed out and lands on the
  subscriptions page after signing in (scenario 6). Document.

## Phase 4 — User Story 3: a subscriber whose trial is ending (P2)

### Group 4

- [ ] T007 [US3] Trial ending: fetch the subscription, stop unless trialing; preview of the next
  invoice, the schedule's next phase, whether a payment method is on file; the four variants (card
  on file, plan change, no payment method with the trial settings' end behaviour, cancelling). The
  date and wording are built in the context. Tests for scenarios 1–6. Document.

## Phase 5 — User Story 4: a developer turns the emails on and makes them their own (P1)

### Group 5

- [ ] T008 [US4] Tests that a project's template of each of the nine names, and of either row
  component, replaces the package's; the settings-off and one-on scenarios; the unknown-key check
  knows the three. Add the three event types to the demo's `stripe listen` list and any demo
  settings needed.
- [ ] T009 [US4] `docs/how-to/turn-on-the-billing-emails.md` (each setting, its event type, the
  Stripe customer email to turn off, the site address the links use, the note on a slow backend),
  linked from `point-stripe-at-the-webhook.md` and the README; the rewrites listed under "Rules
  this changes" in `spec.md` (constitution, README, `stripe-events.md`, AGENTS.md, GOALS.md);
  `CONTEXT.md` entries for billing email and emailed event; ADR 0018; the changelog fragment.
