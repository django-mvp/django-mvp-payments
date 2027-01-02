# Feature Specification: Billing emails

**Feature Branch**: `006-billing-emails`

**Created**: 2026-12-31

**Status**: Draft

**Serves**: G1 (a project using a supported payment provider gets that provider's pages, looking like the rest of its django-mvp site, without building them), extended by this feature to the provider's customer emails (see *Rules this changes*)

**Roadmap**: —

**Issue**: #144

**Input**: Stripe can email a customer a receipt, a failed-payment notice and a reminder before a
trial ends, but in Stripe's layout and wording and only in the languages Stripe supports. The Stripe
app sends the site's own versions of those three emails instead, built on django-mvp's email
layout and sent through the project's email backend. Each is sent from the verified Stripe event
that calls for it (`invoice.paid`, `invoice.payment_failed`,
`customer.subscription.trial_will_end`), by a receiver of the `stripe_event_received` signal, and
each is turned on by its own `MVP_PAYMENTS` setting, all off by default, so a project still using
Stripe's emails never sends two. An event Stripe delivers more than once sends its email once.
Every amount is one Stripe states on the invoice or on its preview of the next invoice; nothing
is added up here. A project can replace any email's subject, text or HTML template. A how-to says
how to turn the emails on, which event types to add to the webhook endpoint in Stripe, and which
of Stripe's own customer emails to turn off. The emails were shown and agreed as a prototype
(#146) before this specification was written.

## Clarifications

### Session 2026-12-31

The coverage scan found five ambiguities. Each was answered from the intake issue, the agreed
prototype, the constitution and the code already on main. Longer rationale is in `decisions.md`.

- **Q: Is an email written from the event's payload, or from what Stripe holds when the email is
  written?**
  A: From what Stripe holds then. A verified event is a prompt to ask Stripe, never the state
  itself (Article XI), so an email is not sent when Stripe no longer holds what the event
  reported: a failed invoice that has since been paid or voided, or a trial whose subscription
  has since ended. Recorded as FR-004.

- **Q: Which paid invoices get a receipt?**
  A: An invoice that bills a subscription and on which something was paid. An invoice for
  nothing (the first invoice of a free trial, or one a full discount covers) and an invoice that
  bills no subscription (one raised by hand in Stripe's dashboard) send no receipt. The package
  bills subscriptions only. Recorded as FR-011. The same subscription rule holds for a failed
  payment, FR-015.

- **Q: In what language, and in which time zone, is an email written, when there is no request
  to negotiate either?**
  A: In the language and time zone the person chose in django-mvp's preferences. A person who
  left the language on automatic gets the project's default language, and the time zone defaults
  to the project's. Recorded as FR-005.

- **Q: What happens when an email cannot be written or sent: Stripe cannot be asked, the email
  backend fails, or the site's address cannot be found?**
  A: Nothing is sent for that event, the failure is logged by the event's identifier and type
  only, and the webhook answers as it would have without the email. The event is not counted as
  emailed, so a later delivery of it, such as one sent again from Stripe's dashboard, sends the
  email. Recorded as FR-006 and FR-007.

- **Q: Which plan does an email name, when the site may not yet hold the subscription an invoice
  bills?**
  A: The plan as the site records it, the name the person sees on their user subscriptions page.
  When the site does not hold that subscription yet, which happens when a first invoice's event
  arrives before the subscription's own, the plan is named as Stripe names its product. Recorded
  as FR-003.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A subscriber checks what they paid, from the site's own receipt (Priority: P1) — **delivered**

Delivered in https://github.com/django-mvp/django-mvp-payments/pull/152

Issue: https://github.com/django-mvp/django-mvp-payments/issues/154

A subscriber whose payment went through receives a receipt from the site, in the site's own
email layout and in their own language. It says which plan they paid for, when, and what the
invoice charged them for, line by line, with any discount and tax and the total paid, exactly as
Stripe states them. It links Stripe's hosted invoice, and its PDF when Stripe has one.

**Why this priority**: A receipt is the email every paying subscriber gets every billing period,
so it is the one that most shows whether the site's emails can replace Stripe's.

**Independent Test**: With the receipt turned on, deliver a verified `invoice.paid` event for a
customer the site keeps, and read the one email the project's email backend receives.

**Acceptance Scenarios**:

1. **Given** the receipt is turned on and a subscriber's renewal invoice is paid, **When** Stripe
   delivers `invoice.paid`, **Then** one email goes to the address on the subscriber's site
   account, naming the plan, the invoice's number, the date it was paid, each line with the
   period it covers and its amount, the subtotal and the total paid, with a link to Stripe's
   hosted invoice and one to its PDF.
2. **Given** Stripe gives the invoice no PDF, **When** the receipt is sent, **Then** it links the
   hosted invoice and offers no PDF link.
3. **Given** the invoice carries a credit for unused time on one plan, a charge for the remaining
   time on another, several seats, a discount and tax, **When** the receipt is sent, **Then**
   every one of those appears as Stripe states it, each line labelled by the product it is for and
   whether it is a credit for unused time or a charge for remaining time, and each amount and the
   total are the amounts on the invoice.
4. **Given** the invoice is in a zero-decimal currency such as JPY, **When** the receipt is sent,
   **Then** every amount is shown in that currency's own unit.
5. **Given** the invoice charged nothing, or bills no subscription, **When** Stripe delivers
   `invoice.paid`, **Then** no receipt is sent.
6. **Given** the receipt has already been sent for an event, **When** Stripe delivers the same
   event again, **Then** no second email is sent.
7. **Given** the subscriber has no first name on record, **When** the receipt is sent, **Then** it
   addresses nobody by name.

---

### User Story 2 - A subscriber whose payment failed puts it right (Priority: P1) — **delivered**

Delivered in https://github.com/django-mvp/django-mvp-payments/pull/152

Issue: https://github.com/django-mvp/django-mvp-payments/issues/155

A subscriber whose payment did not go through is told so by the site: which plan and amount,
whether Stripe will try again and when, and how to put it right. While Stripe will retry, the way
offered first is updating their payment details, through the site's user subscriptions page.
When Stripe has made its last attempt, the way offered first is paying the invoice on Stripe's
hosted invoice page, and updating payment details is still offered.

**Why this priority**: A failed payment left unnoticed ends a subscription the person meant to
keep. It is the email whose absence costs the most.

**Independent Test**: With the failed-payment email turned on, deliver a verified
`invoice.payment_failed` event for a customer the site keeps, once with a next attempt scheduled
and once without, and read each email.

**Acceptance Scenarios**:

1. **Given** the failed-payment email is turned on and Stripe has scheduled another attempt,
   **When** Stripe delivers `invoice.payment_failed`, **Then** one email goes to the address on
   the subscriber's site account, naming the plan and the amount due, saying when Stripe will
   try again, and offering first a link to the user subscriptions page to update payment details,
   then a link to pay the invoice now.
2. **Given** Stripe has scheduled no further attempt, **When** Stripe delivers
   `invoice.payment_failed`, **Then** the email says Stripe will not try again, and offers first a
   link to pay the invoice on Stripe's hosted invoice page, then a link to the user subscriptions
   page to update payment details.
3. **Given** the invoice has been paid or voided by the time the email is written, **When** Stripe
   delivers `invoice.payment_failed`, **Then** no email is sent.
4. **Given** the failed invoice bills no subscription, **When** Stripe delivers
   `invoice.payment_failed`, **Then** no email is sent.
5. **Given** the email has already been sent for an event, **When** Stripe delivers the same event
   again, **Then** no second email is sent.
6. **Given** the subscriber who opens the link to update payment details is not signed in,
   **When** they follow it, **Then** they sign in and reach their user subscriptions page, where
   the way through to Stripe's billing portal already is.

---

### User Story 5 - A subscriber whose bank asks them to confirm a payment confirms it (Priority: P2) — **delivered**

Delivered in https://github.com/django-mvp/django-mvp-payments/pull/171

Issue: https://github.com/django-mvp/django-mvp-payments/issues/150

A subscriber whose card's bank wants the payment confirmed, such as with 3D Secure, is told so by
the site: which plan and amount, and where to confirm it. The way offered first is the hosted
invoice page, where the payment is confirmed. Updating payment details through the user
subscriptions page is offered second.

**Why this priority**: A renewal waiting for confirmation stays unpaid until the person happens to
visit, and ends the subscription if they never do.

**Independent Test**: With the payment-confirmation email turned on, deliver a verified
`invoice.payment_action_required` event for a customer the site keeps, and read the email.

**Acceptance Scenarios**:

1. **Given** the payment-confirmation email is turned on, **When** Stripe delivers
   `invoice.payment_action_required` for an open invoice that bills a subscription, **Then** one
   email goes to the address on the subscriber's site account, naming the plan and the amount due,
   and offering first a link to the hosted invoice, then a link to the user subscriptions page.
2. **Given** the invoice is no longer open by the time the email is written, or bills no
   subscription, **When** Stripe delivers `invoice.payment_action_required`, **Then** no email is
   sent.
3. **Given** the email has already been sent for an event, **When** Stripe delivers the same event
   again, **Then** no second email is sent.
4. **Given** the setting is off, **When** Stripe delivers `invoice.payment_action_required`,
   **Then** no email is sent.

---

### User Story 3 - A subscriber whose trial is ending decides whether to keep the plan (Priority: P2) — **delivered**

Delivered in https://github.com/django-mvp/django-mvp-payments/pull/152

Issue: https://github.com/django-mvp/django-mvp-payments/issues/156

A subscriber whose trial ends in three days is told by the site when it ends, which plan it
becomes, what the first payment will be and how often they will be charged after that. A
subscriber with no payment method on file is asked to add one and told what Stripe will do at
the end of the trial without it. A subscriber whose subscription is set to cancel is told it
will end with the trial and nothing will be charged.

**Why this priority**: Useful, but Stripe sends this event only for subscriptions with a trial,
which not every project offers.

**Independent Test**: With the trial-ending email turned on, deliver a verified
`customer.subscription.trial_will_end` event for each of the four kinds of trial below, and read
each email.

**Acceptance Scenarios**:

1. **Given** the trial-ending email is turned on and the subscription has a payment method and
   will continue on the same plan, **When** Stripe delivers
   `customer.subscription.trial_will_end`, **Then** one email goes to the address on the
   subscriber's site account, giving the date and time the trial ends in the subscriber's time
   zone, the plan, the first payment as Stripe's preview of the next invoice states it, and how
   often it will be charged after that.
2. **Given** a schedule moves the subscription to another plan when the trial ends, **When** the
   email is sent, **Then** it names the plan the subscription moves to, with that plan's first
   payment and billing frequency.
3. **Given** no payment method is on file for the subscription or its customer, **When** the email
   is sent, **Then** it asks the subscriber to add one through the user subscriptions page, and
   says what Stripe will do at the trial's end without one, as the subscription's trial settings
   say: cancel it, pause it, or raise an invoice to be paid.
4. **Given** the subscription is set to cancel, **When** the email is sent, **Then** it says the
   subscription ends with the trial and nothing will be charged, and gives no first payment.
5. **Given** the subscription has ended by the time the email is written, **When** Stripe delivers
   `customer.subscription.trial_will_end`, **Then** no email is sent.
6. **Given** the email has already been sent for an event, **When** Stripe delivers the same event
   again, **Then** no second email is sent.

---

### User Story 4 - A developer turns on the site's billing emails and makes them their own (Priority: P1) — **delivered**

Delivered in https://github.com/django-mvp/django-mvp-payments/pull/152

Issue: https://github.com/django-mvp/django-mvp-payments/issues/157

A developer turns each email on with its own `MVP_PAYMENTS` setting, adds its event type to the
webhook endpoint in Stripe, and turns off Stripe's matching customer email, following one
how-to. They can replace any email's subject, text or HTML template, or the components the
receipt's rows are drawn with, from their own templates.

**Why this priority**: Nothing reaches a subscriber until a developer turns an email on, and a
developer who turns one on without turning Stripe's off sends their customers two.

**Independent Test**: In a project with the Stripe app installed, change each setting and each
template in turn and deliver the matching event.

**Acceptance Scenarios**:

1. **Given** a project sets none of `MVP_PAYMENTS["STRIPE_EMAIL_RECEIPT"]`,
   `MVP_PAYMENTS["STRIPE_EMAIL_PAYMENT_FAILED"]` and `MVP_PAYMENTS["STRIPE_EMAIL_TRIAL_ENDING"]`,
   **When** any of the three events is delivered, **Then** no email is sent.
2. **Given** a project turns on one of the three, **When** each of the three events is delivered,
   **Then** only the email that setting turns on is sent.
3. **Given** a project sets one of the three to anything other than `True` or `False`, **When**
   Django's system checks run, **Then** a check reports the setting by name.
4. **Given** a project sets one of the three, **When** Django's system checks run, **Then** no
   check reports it as a key the Stripe app does not read.
5. **Given** a project's templates hold its own copy of an email's subject, text or HTML template,
   or of a receipt row component, under the same name, **When** that email is sent, **Then** the
   project's copy is used.
6. **Given** an email is turned on, **When** its event is delivered and the email cannot be
   written or sent, **Then** the webhook answers as it would with the email turned off, and the
   failure is logged by the event's identifier and type only.
7. **Given** a developer reads the how-to, **When** they follow it, **Then** it tells them each
   setting, the event type each one needs added to the webhook endpoint in Stripe, the matching
   Stripe customer email to turn off in Stripe's dashboard, and that links in the emails are
   built from the site's address in `django.contrib.sites`.

---

### Edge Cases

Each case about what code already on main does was checked against that code; `research.md`
lists the checks.

- **An event for a Stripe customer the site does not keep** sends nothing. The signal's
  `customer` is `None` for it, as `announce()` in `mvp_payments/stripe/views.py` finds the
  customer only among the site's records.
- **A customer whose site account has no email address, or is inactive**, is sent nothing.
- **An event the webhook cannot handle** (a signature that does not verify, or Stripe not
  answering while the customer is synced) sends no email, because the signal is not sent for it.
  When Stripe sends that event again and it is handled, the email is sent then.
- **Two deliveries of one event arriving together** send one email between them.
- **A first invoice's event arriving before its subscription's** names the plan as Stripe names
  its product. `invoice.*` events do not sync the customer (`customer_for()` returns `None` for
  them), so the site may not yet hold that subscription.
- **A trial-ending event** arrives after the customer is synced (`customer.subscription.*` events
  are), so the plan the site records is current.
- **The site's address cannot be found**: the signal's receivers run without a request, so
  django-mvp's email layout builds links from the current `Site`, and raises when
  `django.contrib.sites` is not installed or the `Site` has no domain. Nothing is sent, and the
  failure is logged as FR-006 says.
- **A person who chose no language** gets the project's default language; django-mvp's language
  preference is optional and empty means automatic.
- **An organisation's subscription** ([ADR 0016](../../docs/adr/0016-an-organisations-places-are-its-subscriptions-quantity.md))
  is not built yet. A customer is a user's today, and the emails go to that user.

## Requirements *(mandatory)*

### Functional Requirements

**Shared by the three emails (US1, US2, US3)**

- **FR-001**: The Stripe app MUST send each email from a receiver of `stripe_event_received`,
  only for the event type that calls for it, and only when its setting is `True`.
- **FR-002**: An email MUST go only to the address on the site account the event's customer
  belongs to, never to an address Stripe holds, and MUST NOT be sent when the site keeps no such
  customer, or the account has no email address or is inactive.
- **FR-003**: An email MUST name the plan as the site records it, and as Stripe names its product
  when the site does not hold the subscription yet.
- **FR-004**: An email MUST be written from the invoice or subscription as Stripe holds it when
  the email is written, and MUST NOT be sent when Stripe no longer holds what the event reported
  (US2 scenario 3, US3 scenario 5).
- **FR-005**: An email MUST be written in the recipient's chosen language and give dates and
  times in their chosen time zone, falling back to the project's defaults. Every string in it
  MUST be marked for translation (Article VIII); no translations are written.
- **FR-006**: When an email cannot be written or sent, the Stripe app MUST send nothing for that
  event, log the failure by the event's identifier and type and never its body, and leave the
  webhook's answer as it would be with the email turned off.
- **FR-007**: An event MUST send its email at most once, however many times and however close
  together Stripe delivers it. An event whose email could not be sent MUST NOT count as emailed.
- **FR-008**: Every amount MUST be one Stripe states on the invoice or on its preview of the next
  invoice, rendered with its currency in that currency's unit (Article XV). Nothing MUST be
  added, subtracted, multiplied or converted here.
- **FR-009**: Every link MUST be an absolute address: on the site, built from its address as
  django-mvp's email layout finds it, or one of Stripe's hosted pages as Stripe gives it. A link
  to update payment details MUST lead to the user subscriptions page, never to a billing-portal
  session.
- **FR-010**: Each email MUST be sent through the project's email backend from
  `DEFAULT_FROM_EMAIL`, with a plain-text body and an HTML body on django-mvp's email layout,
  and MUST greet the recipient by first name only when the account has one.

**Receipt (US1)**

- **FR-011**: `invoice.paid` MUST send a receipt for an invoice that bills a subscription and on
  which something was paid, and nothing for any other invoice.
- **FR-012**: The receipt MUST give the plan, the invoice's number, the date it was paid, each
  line with the period it covers and its amount, every discount and tax, the subtotal and the
  total paid, and link Stripe's hosted invoice and, when Stripe gives one, its PDF. When a card
  paid the invoice, it MUST name the card by the brand and last four digits on the charge Stripe
  reports, and no other card detail.
- **FR-013**: Each line MUST be labelled by the product it is for, in the recipient's language,
  saying whether it is a credit for unused time or a charge for remaining time, and how many
  seats when there is more than one, rather than by Stripe's own line description, which is in
  English only.
- **FR-014**: The receipt's rows MUST be drawn by two new Cotton components,
  `<c-stripe.email.summary>` and `<c-stripe.email.summary-row>`, each documented in the Stripe
  app reference with its attributes.

**Payment failed (US2)**

- **FR-015**: `invoice.payment_failed` MUST send an email for an invoice that bills a subscription
  and can still be paid, open or marked uncollectible by the last attempt, naming the plan and the
  amount due. When Stripe's reason for the latest decline is one it lets a cardholder be told, the
  email MUST give that reason in words; any other reason, above all one Stripe asks to present as a
  generic decline, MUST be left out.
- **FR-016**: While Stripe has another attempt scheduled, the email MUST say when, and offer
  updating payment details first and paying the invoice second. When it has none, the email MUST
  say Stripe will not try again, and offer paying the invoice on Stripe's hosted invoice page
  first and updating payment details second.

**Trial ending (US3)**

- **FR-017**: `customer.subscription.trial_will_end` MUST send an email for a subscription that is
  still trialing, giving when the trial ends and the plan it becomes.
- **FR-018**: Unless the subscription is set to cancel, the email MUST give the first payment as
  the amount due on Stripe's preview of the subscription's next invoice, and how often the plan
  is billed after that, for the plan a schedule moves it to when it has one.
- **FR-019**: When no payment method is on file for the subscription or its customer, the email
  MUST ask the recipient to add one through the user subscriptions page and say what Stripe will
  do at the trial's end without one, as the subscription's trial settings say.
- **FR-020**: When the subscription is set to cancel, the email MUST say it ends with the trial and
  nothing will be charged.

**Asking for a payment to be confirmed (US5)**

- **FR-026**: `invoice.payment_action_required` MUST send an email for an open invoice that bills a
  subscription, naming the plan and the amount due, offering first the hosted invoice, where the
  payment is confirmed, and second the user subscriptions page.

**Turning them on, and making them the project's own (US4)**

- **FR-021**: The Stripe app MUST read `MVP_PAYMENTS["STRIPE_EMAIL_RECEIPT"]`,
  `MVP_PAYMENTS["STRIPE_EMAIL_PAYMENT_FAILED"]`, `MVP_PAYMENTS["STRIPE_EMAIL_PAYMENT_ACTION_REQUIRED"]`
  and `MVP_PAYMENTS["STRIPE_EMAIL_TRIAL_ENDING"]`,
  each `False` when the project leaves it out, and the system check for unknown keys MUST know
  them.
- **FR-022**: A system check MUST report any of the four set to something other than `True` or
  `False`, naming it.
- **FR-023**: Each email's subject, plain-text body and HTML body MUST be a template of its own
  under `mvp_payments/stripe/email/`, which a project replaces by shipping a template of the same
  name, and the receipt's row components MUST be replaceable the same way.
- **FR-024**: The pull request MUST add a how-to in the developer guide, linked from `docs/how-to/point-stripe-at-the-webhook.md`
  covering each setting, the event type each needs added to the webhook endpoint in Stripe, the
  matching Stripe customer email to turn off in Stripe's dashboard, and the site address the
  links are built from. It MUST document the settings in the Stripe app reference, add a
  CHANGELOG fragment, and update the README and the demo's `stripe listen` event list.

**Rules this changes (US1, US2, US3, US4)**

- **FR-025**: The pull request MUST make each rewrite under *Rules this changes*, and add the ADR
  recording this decision.

### Rules this changes

Each line below is contradicted by what the stories do, and is rewritten in this feature's pull
request (FR-025).

1. **`CONSTITUTION.md`, Article XI, "A provider app mirrors the provider, and decides nothing."**
   It says a provider app "talks to one payment provider and keeps the local records the
   interface reads", and that "Local records change only from the provider. A record is written
   when the provider reports something, never by hand". It names nothing a provider app sends a
   person. Rewrite: a provider app also, when the project turns each one on, emails a person what
   the provider reported about their billing. Add the bullet **"An email says what the provider
   reported, once."**: it is sent only from a verified event, written from what the provider holds
   when it is written, with every amount as the provider states it; the provider app may remember
   which events it has emailed about so a repeated event sends nothing, and that note is of what
   the package did, never a copy of anything the provider holds, and nothing reads it to decide
   what a person sees, pays or may access. The bullet "No payment logic" says "the package only
   shows the answer"; rewrite as "the package only shows or tells the person the answer".
2. **`CONSTITUTION.md`, Article XI, closing paragraph.** "A defect in a provider app can leave a
   local record out of step with the provider ... Neither can take a payment, move money, expose a
   card or leak a key." Rewrite to add that a defect in a provider app can also send a person a
   billing email that is wrong or missing, and that this too cannot take a payment or move money.
3. **`CONSTITUTION.md`, Article XIII, "Gate on installation, never on configuration."** "There is
   no settings flag to set and no registry to populate, so turning a provider on is one line in
   `INSTALLED_APPS`." The emails are each turned on by a setting. Rewrite: the rule governs what a
   provider app adds to the site; something it sends to a person away from the site, such as an
   email, is turned on by its own setting and off by default, because the provider may already be
   sending it and a person must never get two.
4. **`README.md`, *Install*.** "There is no settings block, no flag to turn on and no registry to
   populate — what is in `INSTALLED_APPS` decides what exists." Rewrite to say this of the pages,
   and that the billing emails are each turned on by a setting, with a link to the how-to.
5. **`README.md`, *Scope & philosophy*, "What this is."** "A presentation layer for payment and
   subscription state ... They show a person where they stand." Rewrite to add that, for each
   email a project turns on, the Stripe app tells a person by email what Stripe reported about
   their billing, in the site's layout and language, and still decides nothing.
6. **`docs/reference/stripe-events.md`, *`stripe_event_received`* and *Rules for a receiver*.** It
   says the signal is sent "including types the app itself ignores, such as `invoice.paid` or
   `customer.subscription.trial_will_end`", its example receiver sends a failed-payment email, and
   it says "Put slow work, such as sending an email, in a background job." The Stripe app now acts
   on those two types when its emails are on, and sends its own emails inside the webhook's
   request. Rewrite: name the app's own email receivers and the settings that turn them on, give
   an example receiver that does something the app does not, and say the app's emails go through
   the project's email backend, so a project whose backend is slow uses one that queues.
7. **`AGENTS.md`, the provider app paragraph.** "Records change only from what the provider
   reports, except which members hold an organisation's places", and "nothing here takes a
   payment, holds a card or decides what anyone is charged or may access." Rewrite to add the
   billing emails and the note of which events were emailed, as in item 1.
8. **`GOALS.md`, G1.** "A project using a supported payment provider gets that provider's pages,
   looking like the rest of its django-mvp site, without building them". Rewrite to "that
   provider's pages and customer emails, looking like the rest of its django-mvp site". This
   feature is the first work toward that half of it.
9. **ADR 0010, *What it costs*.** "Scope has to be held. Taxes, invoice lists, metered billing,
   one-off payments and billing for teams are each a reason to grow the app". The receipt shows
   an invoice's lines, discounts and tax. The ADR stays as accepted; a new ADR 0018 records that
   the Stripe app reads an invoice, its preview and their discounts and taxes to write an email,
   keeps none of them, and computes none of them.

### Key Entities

- **Billing email**: one of the three emails, sent to a person about their billing from one Stripe
  event. It is new vocabulary and goes into `CONTEXT.md`.
- **Emailed event**: the note that an event's email was sent, kept only so a repeated event sends
  nothing. It holds no detail of the event, the person or the email.

### Out of scope

Filed separately, each awaiting approval:

- An email when a payment needs confirming, such as 3D Secure (#150).
- A footer line saying why the reader got the email (#151).

Also out of scope: emails for invoices that bill no subscription, emails to an organisation's
admins, and translations of the emails' text.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: With its setting on, each of the three events for a customer the site keeps sends
  exactly one email to the address on the site account, in every variant in User Stories 1 to 3;
  with the settings left out, none of the three events sends an email.
- **SC-002**: Delivering any of the three events a second time, or two copies at once, sends no
  further email.
- **SC-003**: Every amount in every email equals an amount on the Stripe invoice or preview it was
  written from, with its currency, in at least one two-decimal and one zero-decimal currency.
- **SC-004**: For every one of the three events, the webhook answers the same with the email on
  as with it off, including when the email cannot be written or sent.
- **SC-005**: Every link in every email is absolute, and each leads to the user subscriptions
  page, Stripe's hosted invoice, or its PDF.
- **SC-006**: A project template with the name of any of the nine email templates, or of either
  receipt row component, replaces the package's.
- **SC-007**: The how-to names all three settings, all three event types and the Stripe customer
  email each one replaces.

## Assumptions

- The `stripe_event_received` signal (#143, merged) is sent for every verified event after the
  app has handled it, with the event and the site's `Customer` or `None`, on commit and with
  `send_robust`.
- django-mvp's email layout (`mvp/email/base.html`), its email components and its per-person
  language and time zone preferences exist from 0.51, the package's floor.
- The prototype's screens (#146, branch `prototype-site-emails`) guide the look. The build is not
  measured against them.
