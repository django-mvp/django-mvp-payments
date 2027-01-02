# How to turn on the billing emails

The Stripe app can send four emails itself, in your site's layout and language, through your
project's email backend: a receipt, a notice that a payment failed, a request to confirm a payment
the card's bank is holding (such as for 3D Secure) and a reminder before a trial ends. All four are
off by default, so a project that still relies on Stripe's own emails never
sends two. Do this once the [webhook is set up](../how-to/point-stripe-at-the-webhook.md).

## Choose the emails

Each email has a setting in `MVP_PAYMENTS`, `False` when it is not set. Turn on the ones you want:

```python
MVP_PAYMENTS = {
    # ...
    "STRIPE_EMAIL_RECEIPT": True,
    "STRIPE_EMAIL_PAYMENT_FAILED": True,
    "STRIPE_EMAIL_PAYMENT_ACTION_REQUIRED": True,
    "STRIPE_EMAIL_TRIAL_ENDING": True,
}
```

Each email is sent for one kind of event, so add that type to the webhook endpoint in the Stripe
Dashboard, under Developers, Webhooks. Stripe sends an endpoint only the types it is told to. Each
email also replaces one of Stripe's own customer emails, which you turn off so a person does not
get both. In the Dashboard these are under Settings, Customer emails.

| Setting | Event type to add | Stripe's email to turn off |
|---|---|---|
| `STRIPE_EMAIL_RECEIPT` | `invoice.paid` | Successful payments, the receipt |
| `STRIPE_EMAIL_PAYMENT_FAILED` | `invoice.payment_failed` | Failed payments |
| `STRIPE_EMAIL_PAYMENT_ACTION_REQUIRED` | `invoice.payment_action_required` | Under Settings, Billing, Subscriptions and emails: the Stripe-hosted link sent when a payment needs 3D Secure confirmation |
| `STRIPE_EMAIL_TRIAL_ENDING` | `customer.subscription.trial_will_end` | Upcoming renewals, the trial-ending reminder |

Stripe can report an attempt that needs confirming as a failed payment too. With both
`STRIPE_EMAIL_PAYMENT_FAILED` and `STRIPE_EMAIL_PAYMENT_ACTION_REQUIRED` on, the person then gets
both emails, and the failed-payment one gives the bank's request as the reason.

A value that is not `True` or `False` is reported by `manage.py check`, and the message names the
setting. The [settings reference](../reference/stripe-app.md#settings) lists them all.

## What the emails need

- **The sites framework.** Each email links back to your site, and builds the link from the current
  `Site`. Add `django.contrib.sites` to `INSTALLED_APPS`, set `SITE_ID`, and give the site a real
  domain in the admin, not `example.com`. An email whose address cannot be found is not sent, and the
  failure is logged.
- **An account with an address.** An account with no email address, and an inactive account, get
  nothing.
- **Your email backend.** The email is sent inside the webhook's request, through the backend your
  project configures. A slow backend holds the request, and Stripe sends the event again when it
  waits too long. If your backend is slow, use one that queues the message.

An event Stripe delivers more than once sends its email once. The Stripe app keeps a small table of
the events it has emailed about for that, and removes a row after thirty days, so run `migrate`
after updating.

## When no email is sent

An email is written from what Stripe holds when it is written, not from the event. So a failed
payment that has since been paid sends nothing, and neither does a trial whose subscription has
ended.

A failed payment is emailed while its invoice can still be paid: while it is open, and once Stripe
has marked it uncollectible after its last retry. So whatever your retry settings in Stripe do when
the last attempt fails, the person gets an email for that final failure, whose main button pays
the invoice on Stripe's hosted page. A failed payment whose invoice was paid or voided before the
email is written sends nothing.

A payment waiting to be confirmed is emailed only while its invoice is open. One that was confirmed,
or whose invoice was voided, before the email is written sends nothing.

## Change an email

Each email has three templates in `mvp_payments/stripe/email/`: `<name>_subject.txt`,
`<name>_message.txt` and `<name>_message.html`, where `<name>` is `receipt`, `payment_failed`,
`payment_action_required` or `trial_ending`. To replace one, put a file of the same name at the same path in a `templates`
directory of your own app, listed before `mvp_payments.stripe` in `INSTALLED_APPS`, or in a
directory in your template settings. The [reference](../reference/stripe-app.md#module-names) lists what
each template is given, under `ReceiptEmail`, `PaymentFailedEmail`, `PaymentActionRequiredEmail` and
`TrialEndingEmail`.

The HTML emails lay out their amounts with two components, `<c-stripe.email.summary>` and
`<c-stripe.email.summary-row>`. Replace either the same way, at `cotton/stripe/email/summary.html`
or `cotton/stripe/email/summary_row.html`, and every email that uses it follows.
