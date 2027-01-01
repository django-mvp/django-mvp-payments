# ADR 0018 — The Stripe app reads an invoice to write an email

**Status:** accepted. [ADR 0010](0010-the-package-ships-its-own-stripe-app.md) stays accepted.

## Decision

When a project turns a billing email on, the Stripe app writes it from what Stripe holds at that
moment. It retrieves the invoice, its lines, its discounts and its taxes, or Stripe's preview of a
subscription's next invoice, and states each amount as Stripe states it. It keeps none of them and
adds up none of them: no invoice, line, discount, tax or preview is stored, and no total is worked
out here.

The one thing the app keeps is a small table of emailed events. A row holds a Stripe event's
identifier and the time it was claimed. The row is made before the email is written, and removed
when the email cannot be sent or nothing is due, so two deliveries of one event at the same moment
send one email and a failed send does not count as sent. Rows older than thirty days are removed
when a new one is made. Nothing reads the table to decide what a person sees, pays or may access.

## Why

- **An email has to say what is true when it is sent.** A webhook is a prompt, not the state
  itself. An invoice that has since been paid or voided, or a trial whose subscription has ended,
  should send nothing, and only asking Stripe shows that.
- **Adding up amounts here would be a second opinion on what a person pays.** Discounts, credits,
  taxes and a balance applied to an invoice are Stripe's to work out. Stating Stripe's figures
  cannot disagree with Stripe's own invoice.
- **A cache cannot guard an email.** A cache entry is lost on a flush, and guards nothing on
  Django's dummy cache or on a cache each worker keeps for itself. A table with a unique event
  identifier refuses the second claim whatever the cache does.

## What it costs

- [ADR 0010](0010-the-package-ships-its-own-stripe-app.md) says scope has to be held, and that
  taxes and invoice lists are each a reason to grow the app. The receipt does show an invoice's
  lines, discounts and tax. It reads them for a single email and never keeps them, so the app still
  holds no invoice.
- An email makes one or more calls to Stripe inside the webhook's request, and sends through the
  project's email backend there. A project whose backend is slow should use one that queues.
- The app has one more table, and a migration to make it.

## Revisit if

A project needs a history of what was emailed to whom, or to send an email later than the event.
Either makes the emailed event a record of its own, and a task queue the package would have to
depend on.
