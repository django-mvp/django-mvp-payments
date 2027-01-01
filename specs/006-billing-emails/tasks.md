# Tasks: Billing emails

Groups 2 to 4 all edit `emails.py` and its test module, so they are built one after another.

Ordered. Test-first wherever there is behaviour. The prototype's templates and the two row
components are the starting point; its `proto_` keys, direct call, demo page and seed command are
not carried over. A task documents a public name where it adds it.

## Phase 1 — Foundational: settings, the note of emailed events, the receiver

### Group 1

- [ ] T001 `mvp_payments/stripe/conf.py` three bool settings in `DEFAULTS`, `BOOLEANS`
  tuple; `checks.check_settings` reports any set to a non-bool under a new id, naming the
  setting, and W002 knows them. Tests in `tests/test_stripe/test_checks.py`. Document in
  `docs/reference/stripe-app.md`.
- [ ] T002 `EmailedEvent` model and migration, with `claim()` (inside a savepoint) and `release()` on
  its manager and the thirty-day pruning, in `mvp_payments/stripe/models.py`; `EmailedEventFactory`
  in `tests/factories.py`. Tests: a second claim of one identifier fails without spoiling the
  surrounding transaction, a released one can be claimed again, an old row is removed. Document the
  model.
- [ ] T003 `mvp_payments/stripe/emails.py`: the `BillingEmail` class (event type, setting, prefix;
  `recipient()`, `render()`, `send()`) and the thin receiver connected in `StripeConfig.ready()`;
  recipient lookup (site account, address, active); claim and release around one send; failure
  logging by identifier, type and exception class only; rendering in the recipient's language and
  time zone read with `.get("language")`; the shared base context and base layout template. In
  `tests/stripe_fake.py`: an invoice payload builder (parent subscription details, lines, taxes,
  status, next attempt, `amount_paid`) and the trial fields on `subscription_payload`, for the
  stories to call. Tests
  through the real webhook with `stripe_fake`: setting off sends nothing; an unknown customer, no
  address and an inactive account send nothing; a send that fails leaves the webhook's answer
  unchanged, releases the claim, and logs the class name only (no address, no exception text); a
  repeated and a concurrent delivery send one; every not-sent test also asserts the emails logger
  logged no error, so a crash cannot pass as "nothing sent"; a person with language `de` and
  time zone `Asia/Tokyo` gets a date rendered in German on the Tokyo day, a person on automatic
  gets `LANGUAGE_CODE`, and a project with one language (no language key) still sends.

## Phase 2 — User Story 1: a subscriber checks what they paid (P1)

### Group 2

- [ ] T004 [US1] `<c-stripe.email.summary>` and `<c-stripe.email.summary-row>`; reference entries
  with attributes. Component tests in `tests/test_components/test_stripe.py`.
- [ ] T005 [US1] Receipt: fetch the invoice with every page of lines, each line's product and each tax rate's name; context,
  subject, text and HTML templates; no receipt unless `amount_paid` is above zero on a subscription invoice, and Stripe's total shown beside the amount paid when a credit balance made them differ; plan from
  the site's record or Stripe's product; line labels for credit, remaining time and seats; hosted
  invoice and PDF links; no greeting without a first name. Tests for scenarios 1–7 including JPY, a second page of lines and a starting balance.
  Document in `docs/reference/stripe-events.md`.

## Phase 3 — User Story 2: a subscriber whose payment failed (P1)

### Group 3

- [ ] T006 [US2] Failed payment: fetch the invoice, stop unless open and subscription-billing;
  retry and final variants with the order of links; the plan falls back to Stripe's product when the site holds no subscription; the link to the
  user subscriptions page is absolute. Tests for scenarios 1–5, one with no `Subscription` row,
  and one that the link equals the absolute address of `payments:stripe-subscription` (scenario 6:
  the sign-in redirect already has its test). Document.

## Phase 4 — User Story 3: a subscriber whose trial is ending (P2)

### Group 4

- [ ] T007 [US3] Trial ending: fetch the subscription, stop unless trialing; preview of the next
  invoice (`schedule=<id>` when the subscription has a schedule, else `subscription=<id>`, asserted by
  the fake), the schedule's next phase, whether a payment method is on file (the subscription's or
  the customer's default payment method or source); cancelling means `cancel_at_period_end` or
  `cancel_at` at or before `trial_end`; the four variants (card
  on file, plan change, no payment method with the trial settings' end behaviour, cancelling). The
  date and wording are built in the context. Tests for scenarios 1–6. Document.

## Phase 5 — User Story 4: a developer turns the emails on and makes them their own (P1)

### Group 5

- [ ] T008 [US4] Tests that a project's template of each of the nine names, and of either row
  component, replaces the package's. Depends on T005–T007, so it runs last. Add the three event types to the demo's `stripe listen` list and any demo
  settings needed.
- [ ] T009 [US4] `docs/developer/turn-on-the-billing-emails.md` (each setting, its event type, the
  Stripe customer email to turn off, the site address the links use, the note on a slow backend),
  linked from `point-stripe-at-the-webhook.md` and the README; the rewrites listed under "Rules
  this changes" in `spec.md` (constitution, README, `stripe-events.md`, AGENTS.md, GOALS.md);
  `CONTEXT.md` entries for billing email and emailed event; ADR 0018; the changelog fragment.

## Phase 6 — User Story 3 fix: the trial's end is stated with its time (P2)

### Group 6

- [ ] T010 [US3] The trial-ending email gives the date and the time the trial ends in the
  subscriber's time zone (US3 scenario 1), not the date alone, in the subject-free body of both
  the text and the HTML. Test: a person on `Asia/Tokyo` and one on `America/Los_Angeles` with the
  same `trial_end` get the time of day of their own zone in the context the templates read.

## Phase 7 — User Story 1 review fixes (P1)

### Group 7

- [ ] T012 [US1] The receipt always draws its subtotal, in the text and the HTML, as US1 scenario 1
  and the reference say. Test with an invoice of two lines and no discount or tax whose subtotal
  differs from each line, asserting a subtotal row.
- [ ] T013 [US1] Tests that read the receipt's paid-on date and each line's period, with a paid
  date on a different day from the period's start and end, and the failed-payment email's retry
  date as formatted, not just its year.
- [ ] T014 [US1] `docs/developer/turn-on-the-billing-emails.md` points at the section of
  `docs/reference/stripe-app.md` that lists each email's template context.
- [ ] T015 [US1] A tax Stripe states as inclusive is labelled as included in the subtotal
  ("Includes %(tax)s", translated), with Stripe's amount unchanged; test with an inclusive and an
  exclusive tax. Record in `decisions.md` that a discount is shown as a deduction by its sign in
  the receipt's row, Stripe's amount kept as stated.
- [ ] T016 [US1] Tighten three weak assertions: `first_payment == Money(2500, "usd")` in the
  cancel-after-trial test, drop the `None` address case that duplicates `""`, and drop the
  `conf.BOOLEANS` membership assertion in `tests/test_stripe/test_checks.py`.

### Group 8

- [ ] T017 [US3] The sentence that states when the trial ends no longer ends on the time, so an
  English time written "6:25 a.m." is not followed by a second full stop, in the text and the
  HTML of the trial-ending email. Test: the body carries no doubled full stop for a time in the
  morning.
