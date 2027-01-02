# Reacting to Stripe events

The Stripe app sends a Django signal for every event the webhook verifies, so your project can act
on what happens at Stripe, such as granting something when a checkout completes or telling your own
team when a subscription ends. It needs no second webhook endpoint and
no second signing secret.

## `stripe_event_received`

`mvp_payments.stripe.signals.stripe_event_received`

It is sent once for each verified event, after the app has finished with it: the plan catalogue
is cleared, or the customer synced. So a receiver reading the customer's subscriptions sees what
Stripe holds now. It is sent for every event type Stripe delivers to the endpoint, including types
the app itself does not act on, such as `checkout.session.expired`. The types the billing emails
answer, `invoice.paid`, `invoice.payment_failed`, `invoice.payment_action_required` and
`customer.subscription.trial_will_end`, are
sent too, and the app acts on them only for an email the project has turned on.

The sender is `stripe.Event`. A receiver is called with:

`event`
: The verified `stripe.Event`.

`customer`
: The `Customer` the event is about, or `None`. It is found from the Stripe customer the event's
  object names, whatever the type. It is `None` when the event names no customer, when the site
  keeps no such customer, and for `customer.deleted`, since the record has gone by then.

An example, connected when your app starts:

```python
# myproject/billing/receivers.py
from django.dispatch import receiver
from mvp_payments.stripe.signals import stripe_event_received

from .models import HandledStripeEvent


@receiver(stripe_event_received)
def tell_the_team_of_a_cancellation(sender, event, customer, **kwargs):
    if event.type != "customer.subscription.deleted" or customer is None:
        return
    _, created = HandledStripeEvent.objects.get_or_create(stripe_id=event.id)
    if created:
        post_to_the_teams_chat.delay(customer.user_id)
```

Import the module from your app's `AppConfig.ready()` so the receiver is connected.

## When it is sent, and when it is not

| Event | Signal | Webhook answers |
|---|---|---|
| Does not verify | No | 400 |
| Verifies, and Stripe cannot be asked while syncing | No | 500, and Stripe sends the event again |
| Verifies and is handled, whatever its type | Yes | 200 |

When Stripe sends an event again after a 500, the signal is sent once that attempt succeeds.

The signal is sent after the transaction the request runs in commits, so a project that sets
`ATOMIC_REQUESTS` still has its receivers read committed records. With no surrounding transaction it
is sent straight away.

It is sent with Django's `send_robust`. A receiver that raises does not stop the others and does
not change the answer: the webhook still answers 200, because Stripe sending the event again would
not change what the app has already recorded. The failure is logged by the event's identifier and
type, and never its body, which holds personal details.

The app itself connects one receiver to the signal, which sends the site's own billing emails when
the project turns them on with `STRIPE_EMAIL_RECEIPT`, `STRIPE_EMAIL_PAYMENT_FAILED`,
`STRIPE_EMAIL_PAYMENT_ACTION_REQUIRED` and `STRIPE_EMAIL_TRIAL_ENDING`
([the settings](stripe-app.md#settings)). It sends nothing while they
are `False`.

### The receipt

With `STRIPE_EMAIL_RECEIPT` set to `True`, the app emails the account's address a receipt for each
`invoice.paid` event. The app retrieves the invoice from Stripe and sends nothing unless it bills a
subscription and `amount_paid` is above zero. An invoice with no subscription, an invoice of nothing
and a customer the site does not keep get no receipt.

The receipt names the plan (the site's record of the subscription, otherwise the first line's
product as Stripe names it), the invoice number, the date it was paid and, when a card paid it, the
card as "Visa ending 4242": the brand and last four digits on the charge of the invoice's payment,
read from Stripe's invoice payments. A brand the app has no name for is written "Card ending 4242",
and a payment by anything other than a card names nothing. When the invoice payments cannot be read, for
example with a restricted key that lacks read access to them, the receipt goes without the card
line and the failure is logged; the decline reason in the failed-payment email below is left out
the same way. It lists every line of the
invoice, across all pages, with the period it covers and its amount. A credit for unused time, the
remaining time of a change, and a line of several seats are labelled from the product's name in the
reader's language. Below the lines it shows the subtotal, each discount and tax (a tax by its rate's
display name) and the total paid. A discount is drawn with a minus sign in front of Stripe's amount.
A tax Stripe states as inclusive is labelled "Includes" and then its name, because the subtotal already holds it, and its amount is the one Stripe states. When a credit balance made Stripe's total differ from the amount
paid, it shows both. Each figure is the amount Stripe states, in its own currency. The receipt links
to the hosted invoice and, when Stripe has one, to the PDF. It greets the person by first name only
when they have one.

One event sends at most one receipt. If Stripe cannot be asked, nothing is sent, the failure is
logged, and Stripe's next delivery of the event tries again.

### The failed-payment email

With `STRIPE_EMAIL_PAYMENT_FAILED` set to `True`, the app emails the account's address when Stripe
reports `invoice.payment_failed`. The app retrieves the invoice from Stripe and sends nothing unless
its status is `open` or `uncollectible` and it bills a subscription. An uncollectible invoice can
still be paid on its hosted page, and it has no next attempt, so it gets the variant below in which
Stripe will not try again. An invoice that is paid or void is not emailed, and neither is an invoice
with no subscription.

The email names the plan (the site's record of the subscription, otherwise the first line's product
as Stripe names it), the amount due, the invoice number and, when Stripe has scheduled one, the date
of the next attempt. It gives the reason the card was declined when Stripe's code for the latest
attempt is one a cardholder may be told: an expired card, insufficient funds, a card or spending
limit reached, a card that does not support the payment or its currency, a bank asking for the
payment to be confirmed, or a processing error. Every other reason is left out, above all the ones
[Stripe's decline codes](https://docs.stripe.com/declines/codes) say to present as a generic
decline, such as a card reported lost or stolen or a payment it suspects is fraudulent. The email
then reads as if no reason were known. It has two variants:

- **Stripe will try again.** The email says when. Its first link, a button, is to the user
  subscriptions page, to update the payment details. The second is to the hosted invoice, to pay now.
- **Stripe will not try again.** The email says so. Its first link, a button, is to the hosted
  invoice, to pay it. The second is to the subscriptions page.

Both links are absolute, and the subscriptions page's is built on the current `Site`. One event sends
at most one email, and a failure to ask Stripe is logged and tried again on its next delivery, as for
the receipt.

### The payment-confirmation email

With `STRIPE_EMAIL_PAYMENT_ACTION_REQUIRED` set to `True`, the app emails the account's address when
Stripe reports `invoice.payment_action_required`: the card's bank wants the cardholder to confirm
the payment, such as with 3D Secure, before it is taken. The app retrieves the invoice from Stripe
and sends nothing unless its status is `open` and it bills a subscription, so a payment confirmed
in the meantime, or a voided invoice, is not emailed.

The email names the plan (as the failed-payment email does), the amount due and the invoice number.
Its first link, a button, is to the hosted invoice, where the cardholder confirms the payment. The
second is to the user subscriptions page, to pay with another card from then on. Both links are
absolute. One event sends at most one email, and a failure to ask Stripe is logged and tried again
on its next delivery, as for the receipt.

### The trial-ending email

With `STRIPE_EMAIL_TRIAL_ENDING` set to `True`, the app emails the account's address when Stripe
reports `customer.subscription.trial_will_end`. The app syncs the customer first, so the plan's name
is current, then retrieves the subscription from Stripe and sends nothing unless its status is
`trialing`.

The email gives the day the trial ends in the person's time zone, the plan, the first payment and
how often they are billed after it. The first payment is the `amount_due` of Stripe's preview of the
next invoice, stated as Stripe states it. When a subscription schedule moves the subscription to
another plan as the trial ends, the email names that plan and states its billing frequency, and the
preview is asked of the schedule. It has three variants:

- **A payment method is on file**, on the subscription or as the customer's default. The email says
  the first payment is taken that day, links to the user subscriptions page and says to cancel
  before the trial ends to avoid it.
- **No payment method is on file.** The email asks the person to add one through the user
  subscriptions page and says what Stripe does when the trial ends without one, from the
  subscription's `trial_settings.end_behavior.missing_payment_method`: `cancel`, `pause` or
  `create_invoice` (the last when Stripe states none).
- **The subscription is set to end** with the period or at or before the trial's end. The email says
  it ends with the trial and that nothing is charged. It states no payment and asks for no preview.

The link is absolute, built on the current `Site`. One event sends at most one email, and a failure
to ask Stripe is logged and tried again on its next delivery, as for the receipt.

## Rules for a receiver

- **Expect the same event twice, and events out of order.** Stripe delivers an event at least once.
  Check `event.id` against what you have already handled before acting.
- **Keep it quick.** The webhook answers after every receiver has returned, and Stripe sends the
  event again when it waits too long. Put slow work in a background job. That includes the app's
  own billing emails, which are sent inside the webhook's request through your project's email
  backend, so a project whose backend is slow uses one that queues the message.
- **Read the records, not the event, for what is true now.** An event is a prompt. Ask `customer`
  for its subscriptions.
- **Keep personal details out of your logs.** An event's body holds names and email addresses.
- **Add the event type in Stripe first.** Stripe sends an endpoint only the types it was told
  to send. See [pointing Stripe at the webhook](../how-to/point-stripe-at-the-webhook.md).

The demo has one receiver, `demo.receivers.log_failed_payment`, which logs `invoice.payment_failed`.
Its billing emails are turned on by the four settings above, and the event types they need are in
[how to turn on the billing emails](../developer/turn-on-the-billing-emails.md).
