# Stripe app reference

`mvp_payments.stripe` keeps a small copy of each user's Stripe subscription in your project's
database. Stripe stays the source of truth: the app records who each user's Stripe customer is
and that customer's subscriptions, with their status, price and period, and refreshes the copy
from Stripe whenever Stripe reports a change. It adds no payment logic. A plan is chosen on
the plans page; paying for it, switching, cancelling and updating a card all happen on Stripe's
own hosted pages.

To set it up, see [how to install the Stripe app](../how-to/install-the-stripe-app.md) and
[how to point Stripe at the webhook](../how-to/point-stripe-at-the-webhook.md).

## Settings

Every setting lives in the `MVP_PAYMENTS` dictionary and is read only from there. The app reads
it in one place, `mvp_payments.stripe.conf`, whose `configured()` returns the dictionary as the
project set it (and raises `ImproperlyConfigured` when it is not a dictionary), whose `get(name)`
returns one setting or its default, and whose `is_seconds(value)` says whether a value is a whole
number of seconds above zero. A key the app does not read is warned about by a
[system check](#system-checks), so a misspelt one is not silently ignored.

`STRIPE_SECRET_KEY`
: Your Stripe secret key, `sk_...` or `rk_...`. Required. Every call the app makes to Stripe is
  authorised with it.

`STRIPE_WEBHOOK_SECRET`
: The signing secret of the webhook endpoint Stripe sends events to, `whsec_...`. Required. Every
  webhook is verified against it.

`STRIPE_CATALOGUE_TIMEOUT`
: How many seconds the list of plans read from Stripe is kept in your project's cache. Optional,
  `3600` (an hour) when not set. A whole number above zero: the plans are never kept for ever. See
  [The catalogue](#the-catalogue).

`STRIPE_TIMEOUT`
: How many seconds one attempt at a request to Stripe may take. Optional, `10` when not set, and a
  whole number above zero. An attempt that times out, cannot connect or meets an error on Stripe's
  side is tried twice more before the app reports a failure, so a Stripe that does not answer holds
  a worker for about three times this long. Stripe answers every call the app makes in well under a
  second, and a worker left waiting is one a page cannot use.

`STRIPE_EMAIL_RECEIPT`
: Whether the site emails a person a receipt when Stripe reports an invoice paid. Optional, `False`
  when not set. Only `True` or `False`: anything else is reported by
  `mvp_payments_stripe.E005`.

`STRIPE_EMAIL_PAYMENT_FAILED`
: Whether the site emails a person when Stripe reports a payment failed. Optional, `False` when not
  set, and only `True` or `False`.

`STRIPE_EMAIL_PAYMENT_ACTION_REQUIRED`
: Whether the site emails a person when Stripe reports a payment the cardholder must confirm, such
  as with 3D Secure. Optional, `False` when not set, and only `True` or `False`.

`STRIPE_EMAIL_TRIAL_ENDING`
: Whether the site emails a person when Stripe reports a trial is about to end. Optional, `False`
  when not set, and only `True` or `False`.

Neither secret value appears in a template, a log message or an error page. The webhook marks the
signing secret as sensitive, and building the Stripe client marks both secrets as sensitive, so an
error report Django builds, such as the one `AdminEmailHandler` mails, shows them as stars. The same
goes for a customer's details while their subscriptions are brought into step with Stripe: the email
address, name, address and phone Stripe returns never appear in a report of a failure at that point.
The app also never reads or
writes the Stripe SDK's own module-level configuration, so another integration in the same
process cannot change the key or the API version the app uses.

When Stripe refuses a call, the app logs the kind of error and never Stripe's message, which can
repeat part of a key. Stripe's own SDK writes its requests and responses to the `stripe` logger,
at info and debug level, so leave that logger above those levels in production.

## System checks

| Check | Raised when |
|---|---|
| `mvp_payments_stripe.E001` | `MVP_PAYMENTS["STRIPE_SECRET_KEY"]` is missing or empty |
| `mvp_payments_stripe.E002` | `MVP_PAYMENTS["STRIPE_WEBHOOK_SECRET"]` is missing or empty |
| `mvp_payments_stripe.E003` | `MVP_PAYMENTS` is not a dictionary |
| `mvp_payments_stripe.E004` | `STRIPE_TIMEOUT` or `STRIPE_CATALOGUE_TIMEOUT` is not a whole number of seconds above zero |
| `mvp_payments_stripe.E005` | `STRIPE_EMAIL_RECEIPT`, `STRIPE_EMAIL_PAYMENT_FAILED`, `STRIPE_EMAIL_PAYMENT_ACTION_REQUIRED` or `STRIPE_EMAIL_TRIAL_ENDING` is not `True` or `False`. The message names the setting |
| `mvp_payments_stripe.W001` | `CACHES["default"]` is Django's dummy cache. The catalogue is never kept and every view of the plans page asks Stripe, the rate limits cannot count and so refuse every checkout and portal request, and the pause on the return from Stripe never holds |
| `mvp_payments_stripe.W002` | `MVP_PAYMENTS` has a key the app does not read. The message names the nearest setting when there is one |
| `mvp_payments_stripe.W003` | `CACHES["default"]` is a local-memory cache. Each process keeps its own copy of the catalogue, its own rate-limit counts and its own return pause, so a change to the plans that Stripe reports reaches only the worker that heard of it. It suits a single process only: use a cache every worker shares |

A message names the setting. It never prints a value. The checks carry the tag
`mvp_payments_stripe`, and the cache checks Django's `caches` tag, so
`python manage.py check --tag mvp_payments_stripe` runs them alone.

Installing the app without Stripe's package fails when Django loads it, with an
`ImproperlyConfigured` that names the extra to install:
`pip install "django-mvp-payments[stripe-lite]"`.

Two checks of the package itself, `mvp_payments.W001` and `mvp_payments.E001`, are described in
[the README](../../README.md#install).

## The Stripe API version

Every call carries the API version the app is written against, `mvp_payments.stripe.client.API_VERSION`,
rather than your account's default. Changing your account's default version does not change what
the app receives.

## Records

All tables carry the `mvp_payments_stripe` label.

### `Customer`

One row per user who has a Stripe customer, tied to the user by `user` (reverse name
`stripe_customer`). The customer is made when the user first starts a checkout, so a row says
nothing about whether they ever paid. Deleting the user deletes the customer and its subscriptions here. Nothing is
changed on Stripe, unless the account is deleted through django-mvp-compliance with the app's
kinds declared ([Personal data](#personal-data)).

| Field | Holds |
|---|---|
| `user` | The user the customer belongs to. One customer per user |
| `stripe_id` | Stripe's customer identifier. Unique |
| `created` | When the customer was first recorded here |

### `Subscription`

`Subscription.objects` is a `SubscriptionQuerySet`, described under
[Asking whether a user is subscribed](#asking-whether-a-user-is-subscribed).

One row per Stripe subscription, reached from a customer as `customer.subscriptions`. A user who
subscribes twice has two rows. Newest billing period first is the default order.

| Field | Holds |
|---|---|
| `customer` | The customer the subscription belongs to |
| `stripe_id` | Stripe's subscription identifier. Unique |
| `status` | The status exactly as Stripe reported it, including a status this version does not know |
| `price_id` | Stripe's price identifier |
| `product_name` | The name of the price's product |
| `amount` | The price in the currency's minor unit, as Stripe reports it. `2000` in `usd` is $20.00, and `1500` in `jpy` is ¥1,500. Empty for a price with no fixed amount |
| `currency` | The lower-case ISO currency code |
| `interval`, `interval_count` | How often it bills: `month` and `1` is monthly, `month` and `3` is quarterly |
| `current_period_start`, `current_period_end` | The billing period Stripe reported |
| `cancel_at_period_end` | Whether it ends when the period does |
| `ended_at` | When it ended, if it has |
| `updated` | When the row was last written from Stripe |

Records change only from what Stripe reports. Nothing here is edited by hand.

### `EmailedEvent`

One row for each Stripe event the site has sent, or is sending, an email about, so that an event
Stripe delivers twice, or twice at once, sends one email. It holds no person's data. It is not
shown in the admin.

| Field | Holds |
|---|---|
| `event_id` | Stripe's event identifier. Unique |
| `created` | When the event was claimed |

`EmailedEvent.objects` is an `EmailedEventManager`. `claim(event_id)` records the event and returns `True`, or returns `False`
when it is already recorded. It runs in a savepoint, so a refused claim does not break a
transaction the caller is in. A granted claim also removes the rows older than thirty days.
`release(event_id)` forgets the event, so a repeat delivery may send its email
again; the site releases an event whose email could not be sent.

## The catalogue

`mvp_payments.stripe.catalogue.Catalogue` reads the plans a project offers from Stripe and keeps
them in Django's default cache, under the key `mvp_payments_stripe:catalogue`. Nothing is stored in
the database. Your project's default cache decides how widely the list is shared: a local-memory
cache keeps one copy per process, and a shared cache (Redis, Memcached, a database or file cache)
keeps one copy for all of them. The same cache holds each person's rate-limit counts and the pause
on the return from Stripe, so a cache that keeps nothing or keeps a copy per process changes
those too.

The list is forgotten when `STRIPE_CATALOGUE_TIMEOUT` seconds have passed, when a verified
`product.*` or `price.*` webhook arrives, and when `stripe_sync` runs. The webhook and the command
run in their own processes, so they reach the page only through a cache the processes share. With a
local-memory or dummy cache, a change in Stripe's dashboard shows when each process's copy expires.
A dummy cache keeps nothing at all, so every view of the plans page asks Stripe, and the
`mvp_payments_stripe.W001` check warns about it. The `mvp_payments_stripe.W003` check warns about a
local-memory cache, which suits a single process only.

A webhook can arrive while the list is being read. `Catalogue.clear()` raises a count kept in the
cache, `Catalogue.GENERATION_KEY`, and a read that began before it finishes without keeping what
it read, so the plans page never shows a change as undone for an hour. When the list expires, one
worker at a time reads Stripe again, holding `Catalogue.LOCK_KEY` for at most
`Catalogue.LOCK_TIMEOUT` seconds, while the others keep showing the last list read, kept under
`Catalogue.STALE_KEY` for that long beyond the expiry.

A price is on offer when it is active, recurring, billed per unit with a fixed amount, licensed
(not metered), and its product is active. Tiered, metered, one-off and no-amount prices are left
out, because a page cannot show one honest amount for them.

`Catalogue.prices()`
: Every price on offer, as plain dictionaries with the product expanded. Products come cheapest
  first within a currency (amounts are compared as they stand, with no conversion), with each product's prices together and the shortest billing period first. Reads every
  page from Stripe on a cache miss. Returns `None`, and caches nothing, when
  `STRIPE_SECRET_KEY` is not set. Returns `None` when Stripe cannot be asked, and remembers that
  for 60 seconds under the same key, so an outage does not hold a worker on every request. The
  log names the kind of error and never Stripe's message.

`Catalogue.cached()`
: The prices the cache holds now, or none, and never a request to Stripe. A sync uses it to name
  products.

`Catalogue.price(price_id)`
: The price on offer with that id, or `None`.

`Catalogue.clear()`
: Forgets the list and any remembered failure, so the next read asks Stripe, and makes a read that
  is still under way discard what it reads.

`Catalogue.timeout()`
: The seconds a list is kept, from `STRIPE_CATALOGUE_TIMEOUT`.

The interface reaches the catalogue through `apps.get_app_config("mvp_payments_stripe").catalogue`
and never imports it.

## Asking whether a user is subscribed

`SubscriptionQuerySet` adds two methods to `Subscription.objects`, and to any queryset made from it.

`for_user(user)`
: The user's subscriptions, newest billing period first. It returns an empty queryset for someone
  who is not signed in and for a user who has not been saved, so it is safe to call with
  `request.user`.

`subscribed()`
: Only the subscriptions whose status is `active` or `trialing`. A subscription set to cancel at
  the end of its period still has one of those statuses until the period ends, so it counts.
  `past_due`, `unpaid`, `incomplete`, `incomplete_expired`, `paused`, `canceled`, and any status
  this version does not know, do not.

`current()`
: Every subscription that has not finished: every status except `canceled` and
  `incomplete_expired`, including any status this version does not know. This is what the user
  subscriptions page lists, so that a payment that has failed is shown and can be put right. It is
  not an answer to whether someone is subscribed.

```python
from mvp_payments.stripe.models import Subscription

Subscription.objects.for_user(request.user).subscribed().exists()  # True or False
Subscription.objects.for_user(request.user).subscribed().first()  # the current one, or None
```

A user with several subscriptions is subscribed when any one of them counts. What being subscribed
lets a user see is for your views to decide. See
[how to check whether a user is subscribed](../how-to/check-whether-a-user-is-subscribed.md).

## `Customer.sync()`

Every record is written by one method, `Customer.sync()`. It asks Stripe for the customer and for
all of the customer's subscriptions, whatever their status, and writes what comes back. Stripe is
asked first, with no database lock or transaction held, so a slow Stripe never leaves a connection
idle in a transaction. Then the customer's row is locked, the subscriptions are listed once more
and written, so the later of two syncs writes the newer state:

- A subscription Stripe returns is created, or updated in place by its Stripe identifier. Running
  `sync()` again with nothing changed at Stripe leaves the same rows.
- A subscription's price and billing period come from its first item. Stripe's checkout
  creates subscriptions with one item, and subscriptions with several are not supported.
- A subscription of the customer's that Stripe no longer returns is deleted.
- A subscription Stripe reports as ended stays, with the status Stripe gave it.
- A customer Stripe reports as deleted, or no longer has, is deleted here with its subscriptions.
  Nothing is changed on Stripe. Stripe answers that it has no such customer for every customer
  when the secret key belongs to another account, or to test mode on a live site, so
  `sync(forget_missing=False)` changes nothing on that answer and returns `False`. A customer
  Stripe reports as deleted is still deleted. `sync()` returns `True` in every other case.
- A product's name comes from the cached catalogue when it holds the product, and is fetched from
  Stripe, once per product, for any other, since Stripe will not include it in the subscription
  list. The name is read each time the customer is synced, so a product renamed at Stripe reaches an
  existing subscription the next time its customer syncs: a webhook for the product clears the
  catalogue, not the subscriptions' names.
- A subscription that lacks a field the app reads is logged, naming its identifier and the kind of
  problem and nothing else, and left as it was. The customer's other subscriptions are still
  written, and the webhook answers 200, since Stripe sending the event again would change nothing.
- Any other error from Stripe, including Stripe being unreachable, is raised and leaves the
  records as they were.

`Customer.sync()` names its Stripe-facing locals as sensitive, so an error report built while it
runs never shows a customer's details.

```python
from mvp_payments.stripe.models import Customer

Customer.objects.get(stripe_id="cus_123").sync()
```

## The `stripe_sync` command

```bash
python manage.py stripe_sync
python manage.py stripe_sync --user ada
```

Runs `Customer.sync()` for every recorded customer, one after another, and prints how many it
synced. Run it after a period when webhooks did not arrive, such as a deploy, an expired signing
secret or a changed address. Running it again straight away changes nothing.

`--prune`
: Deletes every customer Stripe says it has no record of, however many that is. Without it, the
  command deletes those customers only when Stripe lacks at most half of the customers it was
  able to ask about.

`--user`
: The `USERNAME_FIELD` value of one user, such as their username. Only that user's customer is
  synced. A name no user has, or a user with no recorded customer, stops the command with an
  error before Stripe is asked anything.

The command also clears the cached catalogue before it syncs, so the plans page reads Stripe
again, whether or not any customer is recorded.

A customer Stripe no longer has is removed with its subscriptions, as `sync()` does, but only after
every customer has been asked about. A secret key for another Stripe account, or for test mode on a
live site, gets that answer for every customer, and a deleted row cannot be recovered: it is the
only link between a user and their Stripe customer, and the app never matches a customer to a user
by email address. So when Stripe lacks more than half of the customers it was able to ask about,
the command deletes none of them and stops with an error that names the likely cause. Customers
Stripe does hold are still synced. Run it again with `--prune` once you know Stripe really no
longer has them.

Each customer is synced in a transaction of its own. A customer that cannot be synced, for example
on a permission error from a restricted key, does not stop the customers after it. The command
writes a line for it to standard error, with the customer's Stripe id and the kind of error, and
when it has finished it exits with an error that says how many customers it synced and how many
failed, so a scheduled run still reports the failure. Running it again retries only what is still
out of step.

The command stops at once, naming how many customers it had synced, only on an error that would
hit every customer: a refused key (`stripe.AuthenticationError`), no connection to Stripe
(`stripe.APIConnectionError`) or a rate limit (`stripe.RateLimitError`). It then deletes nothing.
Running it again finishes the rest. Its messages name the kind of failure and never Stripe's
message.

## The admin

Both models are registered in the Django admin, and both are read-only for everyone, a superuser
included. Nothing can be added, changed or deleted from their pages, and the bulk delete action is
not offered. Whether a staff user sees them at all follows Django's view permissions, so grant
`view_customer` and `view_subscription` to the staff who answer billing questions.

Subscriptions are listed with their Stripe ID, user, status, product name and period end. Filter
them by status or by whether they cancel at the end of the period, and search by the user's
username or email address, the subscription's Stripe ID or the customer's. The email address is
searched only when your user model has the field `get_email_field_name()` names, so a user model
without one searches by username alone. A subscription's page shows the user, the customer, both
Stripe identifiers, the status by its label (as Stripe sent it, when this version has no label for
it), the price identifier, the amount with its currency (`1,500 JPY` for a zero-decimal price,
`20.00 USD` for two decimals), the billing interval, the period and whether it cancels at its end.

Customers are listed with their user, Stripe ID and creation time, and searched the same way. A
customer's page lists the customer's subscriptions with their status, product, price, period end
and whether they cancel at its end, each linking to its own page, with no way to add, change or
delete one there.

Each Stripe identifier on a customer's or subscription's page links to that record in Stripe's
dashboard, opening in a new tab. A test key (`sk_test_…` or `rk_test_…`) links to the test-mode
dashboard, any other key to the live one.

### Sync from Stripe

Both lists offer a **Sync from Stripe** action, to any staff user who may view the list. It runs
`Customer.sync()` for each selected customer, or for the customer of each selected subscription,
the same sync as `manage.py stripe_sync --user`, so a row left stale by a missed webhook can be
put right without a shell. It writes only what Stripe reports. A customer Stripe says it has no
record of is kept, as `stripe_sync` keeps one without `--prune`, and named in a warning, since a
key for another Stripe account gets the same answer. A failure to ask Stripe changes nothing and
names the customer and the kind of error. One staff user may sync 20 customers a minute, counted
in the project's cache like the checkout and portal limits. Customers past the limit are left as
they were and named.

Deleting a user in the user admin still removes their customer and subscriptions with them, since
a deletion that cascades to a record asks that record's admin whether it may go. Only the app's own
delete pages are refused. Nothing is changed on Stripe.

The package does not mount the admin. Your project does, as it does for its own models.

## `Customer.erase()`

`customer.erase()` deletes the customer at Stripe, which cancels every subscription it has at
once, and then deletes the customer and its subscriptions here. A customer Stripe no longer has is
deleted here all the same. Any other error from Stripe, including Stripe being unreachable, is
raised as `stripe.StripeError` and changes nothing here. The error names the kind of failure and
never carries Stripe's message, which can repeat part of a key, so a project that logs it logs no
secret.

```python
from mvp_payments.stripe.models import Customer

Customer.objects.get(stripe_id="cus_123").erase()
```

## Personal data

`mvp_payments.stripe.personal_data` declares the app's records as
[django-mvp-compliance](https://github.com/django-mvp/django-mvp-compliance) kinds, for a project
that gives people a copy of their data and lets them delete their account. Nothing imports it
unless `MVP_COMPLIANCE_PERSONAL_DATA` names it, so django-mvp-compliance is not a dependency of
this package.

`StripeCustomer`
: The person's customer, as one record: `stripe_id` and `created`.

`StripeSubscriptions`
: Every subscription recorded for the person, ended ones included: `stripe_id`, `product_name`,
  `status`, `amount`, `currency`, `interval`, `interval_count`, `current_period_start`,
  `current_period_end`, `cancel_at_period_end` and `ended_at`.

Both kinds' `erase(user)` calls `erase_customers(user)`, which calls `Customer.erase()` on the
person's customer, so deleting an account deletes the customer at Stripe and fails as a whole when Stripe does not. See
[how to include a person's Stripe records in their data copy and account
deletion](../how-to/declare-the-stripe-records-to-django-mvp-compliance.md).

## `Customer.for_user()`

`Customer.for_user(user)` returns the user's customer, or `None` when they have none. It also
returns `None` for someone who is not signed in or not saved, so it is safe to call with
`request.user`.

## `Customer.client_reference()` and `Customer.from_checkout()`

A purchase is tied to a user only through the identity of the signed-in user, carried through
Stripe's checkout. Email addresses are never matched.

`Customer.client_reference(user)` returns the value every checkout the app starts carries as its
`client_reference_id`. It is the user's primary key and a signature of it, joined by `_`, so
it holds only letters, digits and underscores. The signature is made with your `SECRET_KEY` and a
salt of this app's own. A checkout started with someone else's primary key therefore ties
nothing to that person. A signature made before you rotated `SECRET_KEY` still verifies while the
old key is in `SECRET_KEY_FALLBACKS`, so a checkout open at the moment of the rotation is not lost. [ADR 0011](../adr/0011-a-checkout-is-tied-to-its-user-by-a-signed-reference.md)
records why.

```python
from mvp_payments.stripe.models import Customer

reference = Customer.client_reference(request.user)
```

`Customer.from_checkout(session_id)` retrieves a completed Checkout Session from Stripe and
returns the customer to sync, or `None`. It returns `None`, and records nothing, when:

- the session is not a subscription checkout, or has no customer;
- the reference is missing, is a bare primary key, or does not verify;
- the reference names a user who no longer exists;
- the user already has a different Stripe customer, or the session's customer is already recorded
  for another user. Both cases are logged as errors naming the identifiers and nothing else.

A user who subscribes again keeps the same customer, and the new subscription is recorded beside
the old one. Two deliveries of the same event can tie the same first purchase at once. Whichever records the
customer second gets the row the first recorded. The webhook does this before it syncs and outside
any transaction, since it asks Stripe.

## Handoffs to Stripe's own pages

Four views send a signed-in person to Stripe and bring them back. They are mounted with the
package's URLs under the same prefix as the webhook, and they exist only while `mvp_payments.stripe`
is in `INSTALLED_APPS`. Each needs a signed-in person and sends anyone else to the project's sign-in
page. The user subscriptions page links to them, and a project can too.

| View | URL name | Address | Method |
|---|---|---|---|
| `BillingPortalView` | `payments:stripe-billing-portal` | `stripe/billing-portal/` | POST |
| `PlanSwitchView` | `payments:stripe-plan-switch` | `stripe/plan-switch/` | POST |
| `BillingReturnView` | `payments:stripe-billing-return` | `stripe/return/` | GET |
| `CheckoutView` | `payments:stripe-checkout` | `stripe/checkout/` | POST |

`BillingPortalView` and `PlanSwitchView` answer with `{"url": ...}`, the address of a Stripe
billing-portal session for the person's customer, which a script follows. They answer:

| Answer | When |
|---|---|
| 200 | A portal session was created |
| 302 | The person is not signed in. They are sent to sign in and Stripe is not asked |
| 405 | The request is not a POST |
| 409 | The person has no Stripe customer, or, for the plan switch, nothing subscribed. Stripe is not asked and nothing is created |
| 429 | The person has opened the portal or the plan switch ten times in the current minute, the two counted together. Stripe is not asked |
| 502 | Stripe could not be asked or refused. The log names the kind of error and never Stripe's message |

`CheckoutView` is where a plan's Choose button posts, with the `price` chosen and a `return_to`
on your site. It needs a signed-in person, starts a checkout only for a POST, and keeps Django's CSRF check.
It checks the price against the catalogue, then calls `Customer.start_checkout()` and redirects the
reader to Stripe's checkout page. The session is a subscription for the price, with promotion codes
allowed and the person's signed reference attached. It is always for the person's own Stripe
customer. A person who has none has one made first, with their email address if the account has one,
so buying twice can never leave a paid subscription on a second customer the site does not know
([ADR 0015](../adr/0015-a-customer-is-made-before-the-first-checkout.md)). When two first checkouts
by one person race, the customer the app did not record is deleted at Stripe straight away. If Stripe no longer has
the customer, the app deletes its local copy, makes a new one and asks for the session again.

Whatever stops the checkout, the reader goes back to `return_to` with a message that
`mvp/base.html` shows above the page. A `return_to` may be a path on your site or an absolute address
on the same host. Anything else is replaced by the plans page, and so is a `return_to` the project
has no plans page to return to: the reader then goes to `/`.

A person who is not signed in, because their session ended before they pressed Choose, is sent
to sign in and then back to `return_to` with `?plan=<price>#<price>`, which selects the plan they
chose. A GET on the checkout address, from a bookmark or a reload, redirects to the plans page
whoever asks and asks Stripe nothing.

| Case | What the reader gets |
|---|---|
| The person is not signed in (POST) | A redirect to sign in, then back to the plan chosen |
| The person is not signed in or signed in (GET) | A redirect to the plans page. Stripe is not asked |
| The catalogue cannot be read | An error message |
| The price is not on offer, or was not sent | A warning that the plan is no longer on offer |
| The person already holds the price | A redirect to the user subscriptions page |
| The person has started ten checkouts in the current minute, or the cache keeps nothing and cannot count | A warning to wait a moment. Stripe is not asked |
| Stripe refuses or cannot be reached | An error message. The log names the kind of error and never Stripe's message |

`Customer.start_checkout(user, price_id, success_url, cancel_url)` returns the address of the
Checkout Session and raises `stripe.StripeError` when Stripe cannot be asked. The view builds
`success_url` from the return view's absolute address with `?session_id={CHECKOUT_SESSION_ID}`
appended, so Stripe fills the session's id in. The return view only reads the id's presence: it
is how a return from checkout is told from a return from the portal.

Each of these creates something at Stripe for whoever posts, so each counts one person's requests
in the project's default cache and refuses them past ten a minute. CSRF keeps another site from
posting, but not the person themselves, and one account posting in a loop would otherwise spend
the Stripe account's rate limit for everyone. A shared cache counts across processes, a
local-memory one per process. A cache that stores nothing, such as the dummy cache, cannot count,
so `RateLimit.allows()` refuses every request and logs why. The limits are `CheckoutView.rate_limit` and
`BillingPortalView.rate_limit`, each a `mvp_payments.stripe.limits.RateLimit`, which a subclass can
replace. A run of new accounts is not something one person's limit can stop: throttle sign-up for
that.

The portal view opens the portal's home. The plan-switch view opens the plan-change screen for the
person's subscription, or the portal's home when they have several current subscriptions. Both send the reader back
through the return view.

`BillingReturnView` runs `Customer.sync()` for the signed-in person's customer, so a change made in
the portal is already recorded, and redirects to the user subscriptions page. A return from checkout,
which carries `session_id`, redirects with `?returned=1`, so the page waits for the payment to arrive.
A return from the portal or a plan switch redirects to the plain page: a change there may leave
nothing current, and no payment is awaited. It redirects whatever happens: a person with no customer
is not sent to Stripe, and a Stripe failure is logged and leaves the page to wait for the webhook.
It asks Stripe at most once per person every `BillingReturnView.REFRESH_PAUSE` seconds (ten). Any page can make a browser
load it, and without the pause one account could spend the Stripe account's rate limit for
everyone. A return inside the pause redirects straight away and leaves the update to the webhook. A development server,
which Stripe cannot reach, relies on this to show a change at once.

The views are classes with hooks `is_offered(customer)` and `get_flow_data(customer, return_url)`,
so a project can subclass them.

On the customer, three more methods do the Stripe calls:

`Customer.make_for(user)`
: Makes a Stripe customer for a user who has none, with their email address when they have one and
  their primary key as the `user_pk` metadata, which lets someone looking at the customer in
  Stripe find the user. The app never matches by either. Records it and returns it. When another request recorded one for the user first, that one is
  returned and the one just made is left on Stripe with nothing bought on it. Raises
  `stripe.StripeError` when Stripe cannot be asked, and records nothing.

`Customer.portal_url(return_url, flow_data=None)`
: Creates a billing-portal session and returns its address. Raises `stripe.StripeError` when
  Stripe cannot be asked.

`Customer.plan_change_flow(return_url)`
: The `flow_data` that opens the plan-change screen for the customer's one current subscription
  when it is subscribed, or `None` otherwise: with no subscribed subscription, and with more than
  one current subscription even if only one is subscribed, since the user subscriptions page lists
  them all.

## The webhook

The address is `stripe/webhook/` under wherever you mounted the package's URLs, and its URL name
is `payments:stripe-webhook`. It exists only while `mvp_payments.stripe` is in `INSTALLED_APPS`.
The view is `mvp_payments.stripe.views.webhook`. It accepts POST and refuses every other method
with 405, and it needs no CSRF token.

The signature is verified with Stripe's own SDK before anything in the request is read. A request
that does not verify, including one signed with a secret you have since replaced, changes nothing.

A verified event is a reason to ask Stripe for the current state, not the state itself. A
subscription event, a deleted customer or a completed checkout makes the app call
`Customer.sync()` for the customer it concerns. The same event arriving twice, late, or after a
newer one about the same subscription therefore leaves the same records.

| Event | Customer synced |
|---|---|
| `checkout.session.completed` | The one `Customer.from_checkout()` returns |
| `customer.subscription.*` | The one whose `stripe_id` is the subscription's customer |
| `customer.deleted` | The one whose `stripe_id` is the deleted customer |
| Any other type | None |

Once the records are in step, the app announces the event to your own code with the
[`stripe_event_received` signal](stripe-events.md), for every verified event of every type.

A verified `product.*` or `price.*` event also calls `Catalogue.clear()`, so the next read of the
catalogue asks Stripe and the plans page shows the change. An event that does not verify clears
nothing. The clearing reaches the plans page only when the cache is shared across processes; see
[the catalogue](#the-catalogue).

| Answer | When |
|---|---|
| 400 | The signature is missing, wrong or expired, or the body is not a Stripe event |
| 500 | Stripe could not be asked, or `STRIPE_WEBHOOK_SECRET` is not set. Stripe sends the event again, and no record has changed |
| 200 | Everything else, including an event type the app does not keep, a customer that was never tied to a user, and a subscription of a shape the app cannot read, which is logged |

Every answer has an empty body.

## Email components

The billing emails lay their figures out with two components, in
`mvp_payments/templates/cotton/stripe/email/`. Both use inline styles and the colours of
`{% email_brand %}`, so they hold in every mail client.

`<c-stripe.email.summary>`
: A full-width table that holds rows. Its slot is the rows, one `<c-stripe.email.summary-row>` each.

`<c-stripe.email.summary-row label value detail total>`
: One row: `label` on the left, with `detail` as a muted line beneath it when given, and `value` set
  to the right. `total` (default `False`) makes it the closing row: bold, with a stronger rule above
  it. Only `label` is required.

## Module names

These are importable but are not the app's interface. They are listed so that nothing public goes
undescribed.

`mvp_payments.stripe.client.http_client`
: `None` in normal use, so the app builds the SDK's `RequestsClient` with the configured timeout. A
  test sets it to a `stripe.HTTPClient` of its own to keep requests off the network.

`mvp_payments.stripe.conf.TIMEOUT` and `CATALOGUE_TIMEOUT`
: The seconds used when `STRIPE_TIMEOUT` or `STRIPE_CATALOGUE_TIMEOUT` is not set: ten, and an hour.

`mvp_payments.stripe.client.MAX_NETWORK_RETRIES`
: The two retries every request gets.

`mvp_payments.stripe.client.is_missing(error)`
: Whether a Stripe error says the thing asked about does not exist.

`mvp_payments.stripe.limits.RateLimit(name, limit, seconds)`
: Counts one person's requests in fixed windows of `seconds`. `allows(user)` counts the request and
  says whether it is within `limit`.

`mvp_payments.stripe.personal_data.erase_customers(user)`
: Deletes the person's customer at Stripe and here, which both personal-data kinds' `erase()` call.

`mvp_payments.stripe.models.from_epoch(seconds)`
: Turns a Stripe timestamp in epoch seconds into an aware UTC datetime, or `None` when Stripe
  reported none.

`mvp_payments.stripe.views.BillingPortalView`, `PlanSwitchView`, `BillingReturnView` and
`CheckoutView`
: The handoff views described above.

`mvp_payments.stripe.views.customer_for(event)`
: Finds the `Customer` a verified webhook event is about, or `None`.

`mvp_payments.stripe.views.announce(event)` and `stripe_id_of(event)`
: Send the signal for a handled event, and find the Stripe customer identifier an event's object
  names, whatever its type.

`mvp_payments.stripe.emails.BillingEmail(event, customer)`
: One email the site sends about a Stripe event. A subclass sets `event_type`, `setting` and
  `prefix` (the start of its template names under `mvp_payments/stripe/email/`: `<prefix>_subject.txt`,
  `<prefix>_message.txt` and `<prefix>_message.html`), and overrides `fetch()` to ask Stripe for what
  the email states (`None` means there is nothing to send) and `context(user, data)` to build what
  the templates read. `product_of(line)`, `subscription_of(invoice)` and `plan_name(subscription_id, lines, products)` find what an invoice bills and name its plan. `recipient()` is the customer's account, or `None` when it is inactive or holds
  no address. `render(context)` returns the subject, the text and the HTML. `send(user)` renders in
  the person's language and time zone, from their `locale` preferences (the project's
  `LANGUAGE_CODE` when they are on automatic or the project has one language), then sends.

`mvp_payments.stripe.emails.ReceiptEmail`
: The receipt, sent for `invoice.paid` when `STRIPE_EMAIL_RECEIPT` is `True`. `fetch()` retrieves the
  invoice, reads every page of its lines, and names each line's product (from the cached catalogue,
  asking Stripe only for one it lacks) and each tax by its rate's display name. It returns `None`, so
  nothing is sent, unless the invoice bills a subscription and `amount_paid` is above zero. Its
  templates are `receipt_subject.txt`, `receipt_message.txt` and `receipt_message.html` in
  `mvp_payments/stripe/email/`. They read `plan`, `number`, `paid_at`, `lines` (each with `label`,
  `start`, `end` and `amount`), `subtotal`, `adjustments` (each discount and tax, with `label`, which reads "Includes" and the name for an inclusive tax, and
  `amount`), `invoice_total` (set only when it differs from `total`), `total`, `invoice_url` and
  `pdf_url`. Every amount is a `Money` Stripe states.

`mvp_payments.stripe.emails.PaymentFailedEmail`
: The failed-payment email, sent for `invoice.payment_failed` when `STRIPE_EMAIL_PAYMENT_FAILED` is
  `True`. `fetch()` retrieves the invoice and returns `None`, so nothing is sent, unless its status
  is `open` and it bills a subscription. Its templates are `payment_failed_subject.txt`,
  `payment_failed_message.txt` and `payment_failed_message.html` in `mvp_payments/stripe/email/`.
  They read `plan`, `number`, `amount` (the amount due), `next_attempt` (when Stripe tries again, or
  `None` when it will not) and `invoice_url`, and lay out the links in the order the variant calls
  for. Every amount is a `Money` Stripe states.

`mvp_payments.stripe.emails.PaymentActionRequiredEmail`
: The payment-confirmation email, sent for `invoice.payment_action_required` when
  `STRIPE_EMAIL_PAYMENT_ACTION_REQUIRED` is `True`. `fetch()` retrieves the invoice and returns
  `None`, so nothing is sent, unless its status is `open` and it bills a subscription. Its templates
  are `payment_action_required_subject.txt`, `payment_action_required_message.txt` and
  `payment_action_required_message.html` in `mvp_payments/stripe/email/`. They read `plan`,
  `number`, `amount` (the amount due, a `Money` Stripe states) and `invoice_url`, where the payment
  is confirmed.

`mvp_payments.stripe.emails.TrialEndingEmail`
: The trial-ending email, sent for `customer.subscription.trial_will_end` when
  `STRIPE_EMAIL_TRIAL_ENDING` is `True`. `fetch()` retrieves the subscription and returns `None`, so
  nothing is sent, unless its status is `trialing`. Unless it is cancelling, it also asks Stripe for
  a preview of the next invoice (of the schedule when the subscription has one) and, for a schedule,
  the price of the phase that runs as the trial ends. Its templates are `trial_ending_subject.txt`,
  `trial_ending_message.txt` and `trial_ending_message.html` in `mvp_payments/stripe/email/`. They
  read `plan`, `next_plan` (the plan a schedule moves to, or `None`), `kept_plan`, `trial_date` and `trial_time` (the
  day and the time of day in the person's time zone), `cancelling`, `has_payment_method`, `without_payment_method` and
  `without_payment_method_words`, `first_payment` (a `Money`, or `None` when cancelling) and
  `frequency`.

`mvp_payments.stripe.catalogue.Catalogue.product_names(stripe_client, product_ids)`
: Names products from the cached catalogue, asking Stripe only for one the cache does not hold.
  Returns each product's identifier and name.

`mvp_payments.stripe.emails.EMAILS`
: The email each Stripe event type sends, by event type. It holds `ReceiptEmail` for `invoice.paid`, `PaymentFailedEmail` for `invoice.payment_failed`, `PaymentActionRequiredEmail` for `invoice.payment_action_required` and `TrialEndingEmail` for `customer.subscription.trial_will_end`.

`mvp_payments.stripe.emails.send_for_event(sender, event, customer, **kwargs)`
: The receiver of `stripe_event_received` that sends the email an event's type calls for, when its
  setting is `True`, the customer is one the site keeps and the account has an address and is active.
  It claims the event with `EmailedEvent.objects.claim()` first, so one event sends one email, and
  releases the claim when the send fails or there was nothing to send. A failure is logged as the
  event's identifier, its type and the exception's class name only.

`mvp_payments.stripe.models.logger`, `mvp_payments.stripe.views.logger` and
`mvp_payments.stripe.emails.logger`
: The modules' loggers, named after the module. They record error types and identifiers, never a
  secret or Stripe's message.
