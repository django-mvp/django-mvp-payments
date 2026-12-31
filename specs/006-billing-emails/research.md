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
