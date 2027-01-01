# Research — 006 Billing emails

## Assumptions checked

What the specification assumes already works, checked against the code on main (commit `b253cf9`)
and the installed django-mvp 0.53.0, before the specification was written.

| Assumption | Checked in | Result |
|---|---|---|
| `stripe_event_received` is sent once per verified event, after the sync, with `event` and `customer`, on commit and with `send_robust` | `mvp_payments/stripe/signals.py`, `webhook()` and `announce()` in `mvp_payments/stripe/views.py` | Holds. A receiver that raises is logged by event id and type and the webhook answers 200 |
| The signal is not sent for a failed signature or a failed sync | `webhook()` | Holds: 400 and 500 return before `transaction.on_commit` |
| `customer` is found for invoice and subscription events | `stripe_id_of()` | Holds: it reads the object's `customer` when it is an identifier |
| `invoice.*` events do not sync the customer; `customer.subscription.*` events do | `customer_for()` | Holds. The plan an early invoice names may be missing from the site's records |
| A `Customer` belongs to one user | `Customer.user`, a `OneToOneField` in `mvp_payments/stripe/models.py` | Holds. Organisations (ADR 0016) are not built |
| The site records each subscription's plan name | `Subscription.product_name` | Holds, written by `Customer.sync()` |
| Amounts can be formatted with their currency, zero-decimal currencies included | `Money` and `frequency_words` in `mvp_payments/money.py` | Both exist |
| The user subscriptions page has a URL name to link | `Contribution.view_name()` in `mvp_payments/contributions.py`, namespace `payments` | Holds |
| New `MVP_PAYMENTS` keys must be known or a check warns | `mvp_payments_stripe.W002` in `mvp_payments/stripe/checks.py`, keys from `conf.DEFAULTS` | Holds, so the three settings go into `DEFAULTS` |
| django-mvp's email layout, components and link tags exist at the floor, 0.51 | `mvp/templates/mvp/email/base.html`, `cotton/mvp/email/{text,button,note}.html`, `mvp/templatetags/mvp_email.py` at tags v0.51.0 to v0.53.0 | All present at each tag |
| Links can be built outside a request | `EmailSite.address()` in `mvp/templatetags/mvp_email.py` | Holds, from the current `Site`. It raises `ImproperlyConfigured` when `django.contrib.sites` is missing or the `Site` has no domain, so the how-to names it |
| A person's language and time zone are kept | `LocalePreferences` in `mvp/preferences.py` (present at v0.51.0) and `mvp/middleware.py` | Holds. The language is optional and empty means automatic; the time zone defaults to `settings.TIME_ZONE` |

## Planning notes, answered

| Note | Answer |
|---|---|
| The prototype is a guide, not code to keep | **Adopted.** The build starts from its three template sets and the two row components; its direct call, the `proto_` keys, its demo page and seed command are left behind. |
| Hang the sending off `stripe_event_received` | **Adopted.** One receiver connected in the Stripe app's `ready()`. |
| Cache entry or table for "once per event" | **Table.** FR-007 says at most once however often and however close together. A cache entry is lost on a flush and is no guard at all on the dummy or per-process caches the app's own checks already warn about. A table of event identifiers, unique on the identifier, is claimed before sending and deleted when the send fails, so two deliveries at once send one email and a failed send does not count. Rows older than thirty days are removed when a new one is claimed, since Stripe stops redelivering after three. Decision D1. |
| Ask Stripe for what the prototype faked | **Adopted.** The invoice, a subscription and its schedule, the preview of the next invoice, whether a payment method is on file, the product behind each line and the display name of each tax rate are asked of Stripe through `client()` when the email is written. |
| One base for the three emails, subject rendered first | **Adopted.** One `render_email()` and one base context. |
| Build the trial-ending date and plan wording in the context | **Adopted.** |
| Where the summary component lives | **Kept in the `stripe` namespace.** Proposing `<c-mvp.email.details>` to django-mvp is another package's decision; this pull request does not depend on it. |

## What already exists

| New code | Where the search stopped | Found |
|---|---|---|
| Receiver for the event signal | `mvp_payments/stripe/signals.py`, `views.announce()` | The signal exists; only a receiver is new. |
| Reading Stripe | `mvp_payments/stripe/client.py` `client()`, `is_missing()` | Used as it is. |
| Timestamps to datetimes | `mvp_payments/stripe/models.py` `from_epoch()` | Used as it is. |
| Naming a product | `Customer.product_names` pattern, `Catalogue.cached()` then `products.retrieve` | Reused; moved to a shared function if the receipt needs it outside `Customer`. |
| Money and frequency wording | `mvp_payments/money.py` `Money`, `frequency_words` | Used as they are. |
| Setting defaults, key check, error checks | `conf.DEFAULTS`, `checks.check_settings` | Three keys join `DEFAULTS`; one new error id beside E004. |
| Email layout, text, button, note | django-mvp `mvp/email/base.html`, `cotton/mvp/email/*` | Used. Nothing there holds a label and amount row, so the two row components are new. |
| Language and time zone of a person | django-mvp `mvp/preferences.py` `LocalePreferences` | Read, not re-implemented. |
| The record of emailed events | `mvp_payments/stripe/models.py` | Nothing holds it; one small model is new. |
