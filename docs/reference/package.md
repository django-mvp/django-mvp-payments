# The package

What `mvp_payments` itself provides, apart from any backend: the URLs, the template tag, the
system checks and what a namespace contributes to the Account Center. The Stripe app is in the
[Stripe app reference](stripe-app.md).

To set it up, see [how to install and mount the package](../developer/install-and-mount-the-package.md).

## Settings

The package has no settings. What is in `INSTALLED_APPS` decides what exists. The Stripe app reads
the `MVP_PAYMENTS` dictionary, described in the [Stripe app reference](stripe-app.md#settings).

## URL configurations

| Include | Routes | Reached as |
|---|---|---|
| `mvp_payments.urls` | One page for each page of every installed namespace, at `<slug>/`, and the Stripe app's own routes while `mvp_payments.stripe` is installed | `payments:<name>` |
| `mvp_payments.plans_urls` | The plans page, at the root of the include, while `mvp_payments.stripe` is installed | `payments_plans:stripe-plans` |

Include `mvp_payments.urls` once. A page's address is its slug alone, so the Stripe subscription
page is `<your prefix>/subscription/`. Its URL name carries the namespace, `stripe-subscription`,
so two backends' pages never collide, and it is reversed as `payments:stripe-subscription`.

The Stripe app adds these routes to the same include, each under `stripe/`:

| Path | Name | What it does |
|---|---|---|
| `stripe/webhook/` | `payments:stripe-webhook` | Receives Stripe's events |
| `stripe/billing-portal/` | `payments:stripe-billing-portal` | Sends a signed-in person to Stripe's billing portal |
| `stripe/plan-switch/` | `payments:stripe-plan-switch` | Sends a signed-in person to Stripe's plan-change screen |
| `stripe/checkout/` | `payments:stripe-checkout` | Starts a checkout for a chosen price |
| `stripe/return/` | `payments:stripe-billing-return` | Where Stripe sends a person back to |

The [Stripe app reference](stripe-app.md) describes each.

## The template tag

Load `mvp_payments` to use it. `{% stripe_plans %}` and the price filters are described in
[the plans page reference](plans-page.md#the-tag-and-the-filters).

`{% payment_cards %}`
: Renders one overview card for each installed namespace whose pages all reverse, and nothing
  when there are none. The package's own `mvp/account/overview.html` calls it inside the Account
  Center overview's `account.cards` block, after the cards django-mvp itself draws. You need to
  call it only if you replace that template. A namespace whose pages cannot be reversed is left
  out rather than breaking the overview.

## System checks

| ID | Level | Reported when |
|---|---|---|
| `mvp_payments.W001` | Warning | `mvp` comes before `mvp_payments` in `INSTALLED_APPS`, so the payments card is missing from the overview. Move `mvp_payments` above `mvp` |
| `mvp_payments.E001` | Error | `mvp_payments.stripe` is installed but `payments:stripe-checkout` does not reverse, because the project has not included `mvp_payments.urls`. It runs with the URL checks |

The Stripe app has checks of its own, listed in the [Stripe app
reference](stripe-app.md#system-checks).

## What a namespace contributes

A namespace is declared as one `mvp_payments.contributions.Contribution`. While its backend
is installed it adds to the Account Center:

- A navigation group named after the namespace, labelled with the contribution's `group_label`
  (**Billing** for Stripe), holding one entry for each page.
- One route for each page, served by `PaymentPageView` or the subclass the page names. It needs a
  signed-in person and sends anyone else to sign in.
- One card on the overview, drawn from the contribution's `card_template` and linking to its
  first page.

For Stripe, the one page is **Subscription**, described in the
[user subscriptions page reference](user-subscriptions-page.md). To add a namespace for another
backend, see [adding a namespace](../namespaces.md).
