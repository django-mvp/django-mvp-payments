# Prototype: the site's own billing emails

Record: https://github.com/django-mvp/django-mvp-payments/issues/146. Idea:
https://github.com/django-mvp/django-mvp-payments/issues/144. This branch is a reference for the
build and is never merged.

The Stripe app sends a receipt, a failed-payment notice and a trial-ending reminder of its own,
built on django-mvp's email layout, from Stripe's `invoice.paid`, `invoice.payment_failed` and
`customer.subscription.trial_will_end` events. Each is turned on by its own setting and off by
default.

## Looking at it

```bash
uv run python manage.py migrate
uv run python manage.py seed_demo
uv run python manage.py seed_site_emails_prototype --domain localhost:8020
uv run python manage.py runserver 0.0.0.0:8020
```

Mailpit has to be running (`docker run -p 8025:8025 -p 1025:1025 axllent/mailpit`). The demo's
settings send email to it. The seed sends every state once, and the demo's **Billing emails** page
(`/emails/`) links each message in Mailpit. It can send any state again as a new event, or
deliver the same event a second time, which sends nothing. Sign in as `regular.user` (Alex Morgan)
or `regular.user2` (no name on record), password `password`, to follow the links in the emails.

| State | Email | Seeded as |
|---|---|---|
| `receipt-renewal` | Receipt | Alex, Pro, 12.00 EUR, one line, invoice PDF present |
| `receipt-no-pdf` | Receipt | As above, `invoice_pdf` null |
| `receipt-plan-switch` | Receipt | Alex, credit for unused Pro, remaining time and next period on five seats of a long plan name, discount, VAT 19 % |
| `receipt-no-name` | Receipt | regular.user2, Starter, 1,200 JPY |
| `failed-will-retry` | Payment failed | Alex, Pro, `next_payment_attempt` in three days |
| `failed-final` | Payment failed | Alex, Pro, `next_payment_attempt` null |
| `failed-no-name` | Payment failed | regular.user2, Starter, retry in five days |
| `trial-card-on-file` | Trial ending | Alex, the long-named plan continues, card on file |
| `trial-plan-change` | Trial ending | Alex, Pro trial moves to the long-named plan, billed yearly at 490.00 EUR |
| `trial-no-payment-method` | Trial ending | regular.user2, Pro, no payment method, Stripe set to cancel |
| `trial-cancelling` | Trial ending | Alex, `cancel_at_period_end` true |

## The features

One new way for a person to be told something: **the site emails a subscriber about their
billing**, and a developer turns each email on with a setting. It depends on
https://github.com/django-mvp/django-mvp-payments/issues/143 (a project can act on verified webhook
events), which the build hangs the sending off instead of this prototype's direct call.

Stories:

1. A subscriber whose payment succeeded receives a receipt: plan, amount and date as the invoice
   states them, its lines, any discount and tax, the total paid, a link to Stripe's hosted invoice
   and, when Stripe gave one, to its PDF.
2. A subscriber whose payment failed is told so, with when Stripe will try again, and a way to
   update payment details. On the last attempt the way to pay the invoice comes first.
3. A subscriber three days from a trial's end is told the date, the plan it becomes, the first
   payment and how often after that. With no payment method they're asked to add one and told what
   happens without it. With the subscription set to cancel they're told nothing will be charged.
4. A developer turns each email on with its own `MVP_PAYMENTS` setting, all off by default, and
   overrides any subject, text or HTML template.
5. A subscriber receives each email once, however often Stripe delivers its event.

Resolve work alongside: a how-to (turning the emails on, the three event types to add to the
webhook endpoint in Stripe, and which Stripe customer emails to turn off in its dashboard), beside
`docs/how-to/point-stripe-at-the-webhook.md`.

## Screens

Each email, all states seeded as above. The build's look check compares its email against these
in Mailpit at phone and desktop width, light and dark.

| Email | Templates (start from these) |
|---|---|
| Receipt | `mvp_payments/templates/mvp_payments/stripe/email/receipt_subject.txt`, `receipt_message.txt`, `receipt_message.html` |
| Payment failed | `payment_failed_subject.txt`, `payment_failed_message.txt`, `payment_failed_message.html` in the same folder |
| Trial ending | `trial_ending_subject.txt`, `trial_ending_message.txt`, `trial_ending_message.html` in the same folder |

## The components

Plan, per piece of each email:

| Piece | Component |
|---|---|
| Layout, logo, footer, dark scheme, phone width | `mvp/email/base.html` (django-mvp) |
| Headline | plain `h1`, styled by the base template |
| Paragraphs | `<c-mvp.email.text>` |
| Main action | `<c-mvp.email.button>` |
| Secondary links (PDF, pay now, subscriptions) | `<c-mvp.email.note>` |
| Invoice number, date, lines, subtotal, discount, tax, total | **new:** `<c-stripe.email.summary>` with `<c-stripe.email.summary-row>` |
| Amounts | `mvp_payments.money.Money`, formatted in the template |

New components and styling, with their justification:

| Piece | Justification |
|---|---|
| `<c-stripe.email.summary>` (`cotton/stripe/email/summary.html`) | A full-width table to hold rows. None of django-mvp's five email pieces holds rows of a label and a value, and `cotton_components --text` for "table of labels and values", "key value list", "receipt line" and "summary" found nothing for email. Page tables and lists (`c-list`, `mvp.page.list.summary`) use daisyUI classes, which mail clients never receive. |
| `<c-stripe.email.summary-row>` (`summary_row.html`) | One row: a label, an optional muted line under it (the dates a line covers), a value set right, and a bold `total` row with a stronger rule. A receipt read as paragraphs loses the column of amounts that makes it checkable. |
| Inline `style` on the row's two cells | Padding, alignment, `white-space: nowrap` on the amount and the top rule, inline because Gmail and Outlook drop style elements. django-mvp's `button.html` and `text.html` do the same. Colours come from `{% email_brand %}`. |
| Classes `mvp-email-block`, `mvp-email-muted`, `mvp-email-rule` | Not new: defined in `mvp/email/base.html`'s style element (spacing, muted text, the dark-scheme border colour). The inventory reports them as defined nowhere because they aren't in a stylesheet. |

This piece would be useful to every package that emails a summary. Its natural home is django-mvp
as `<c-mvp.email.details>`. The build decides whether to propose it there or keep it in the
`stripe` namespace.

## The shared pieces

- The three emails share one context shape: `name`, `subscriptions_path`, `plan`, plus their own
  fields. The build gives them one base, as `base_context()` does here.
- `render_email(prefix, context)` renders the subject first and passes it to both bodies, so the
  HTML title never repeats the subject's wording. That's one function for all three.
- The greeting sentence ("Hi Alex, …" or the same sentence without a greeting) recurs in all six
  bodies, each in two `blocktranslate` variants.
- The "update payment details" destination is the user subscriptions page in all three, through
  `{% email_url subscriptions_path %}`.

## Duplication to remove

- Each email's HTML and text bodies repeat their wording. That's how django-mvp-compliance's emails
  work too, and translators see each string once because the strings are identical.
- The trial-ending HTML builds `date` and `kept` with `{% with %}`, and so does its text. Building
  them in the context removes both.

## The data model

No new models in the prototype. The build decides how "once per event" is kept: a cache entry, as
here, or a small table of event ids that were emailed. It reads the existing `Customer` (to find
the user) and `Subscription` (for the plan name).

## Decided on my own

- Links to update payment details go to the site's user subscriptions page. A portal session is
  short-lived and created by a POST (ADR 0005), so an email cannot hold one, and Stripe's own
  emails can point at the site's subscription page the same way.
- On the final failed attempt, "Pay the invoice" (Stripe's hosted invoice) is the button and
  "update your payment details" the note. While Stripe will retry, it is the other way round.
- The plan name is the site's `Subscription.product_name`. Line labels are built from product
  names ("Unused time on Pro", "Remaining time on Team", "Team × 5"), because Stripe's line
  `description` is English only.
- No greeting when the account has no first name.
- The recipient is the site account's address, not the email Stripe holds.
- The trial's first payment is the `amount_due` of Stripe's preview of the next invoice, so seats,
  discounts and tax are in it without arithmetic here.
- Subjects: "Your receipt for Pro"; "Your payment for Pro didn't go through", or "Pay your Pro
  invoice to keep your subscription" on the last attempt; "Your Pro trial ends on …", or "Add a
  payment method to keep Pro" when none is on file.

## Faked or skipped

| What | The build has to |
|---|---|
| Stripe objects built by the seed, with `proto_` keys | Fetch the upcoming-invoice preview, the schedule's next phase, the customer's default payment method and tax rate names |
| Sending called directly | Hang it off the webhook signal from https://github.com/django-mvp/django-mvp-payments/issues/143 |
| Once-per-event as a week-long cache entry | Decide cache or table, and test a repeated event |
| Default language, server time zone | Send in the person's language, and give dates in their time zone |
| The commit hooks' lint and type checks skipped | Pass them |
| Tests | Write them for each email, the settings and a repeated event |
| Demo page `/emails/` and `demo/site_emails.py` | Nothing: scaffolding for looking, not part of the build |

## What it replaces

Nothing in the package. A project that turns an email on should turn off Stripe's matching
customer email in its dashboard, which the how-to says.
