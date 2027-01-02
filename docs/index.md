# django-mvp-payments documentation

django-mvp-payments puts payment and subscription pages into a [django-mvp](https://github.com/django-mvp/django-mvp)
project. It draws the pages a person looks at: the plans on offer, what they currently hold, and
the way through to the provider's own screens for paying, switching plans and cancelling. For
Stripe it also ships an app, `mvp_payments.stripe`, that keeps a small copy of each user's Stripe
subscription in your database, so your views can ask whether someone is subscribed.

The package decides nothing about money. Prices, trials and prorations stay with Stripe, and what
a subscription lets a person see is your project's call.

## How it fits with django-mvp

- **The Account Center.** django-mvp has an Account Center, a set of signed-in pages for a
  person's own account. This package adds a **Billing** group to its navigation with one entry,
  **Subscription**, and a payments card to its overview page. You mount the package's URLs once
  and nothing else needs wiring.
- **Cotton components.** Every part of a page is a
  [django-cotton](https://django-cotton.com) component in the `stripe`
  namespace, such as `<c-stripe.plan-card>`. They render the daisyUI classes django-mvp already
  ships, so the pages follow your theme, and you can place or replace any one of them.
- **One namespace per backend.** A backend you have not installed contributes nothing. Today the
  only namespace is `stripe`.

## Start here

| To | Read |
|---|---|
| Add the package and see the Subscription page | [Install and mount the package](developer/install-and-mount-the-package.md) |
| Keep each user's Stripe subscription in your database | [Install the Stripe app](how-to/install-the-stripe-app.md) |
| Tell Stripe where to send events | [Point Stripe at the webhook](how-to/point-stripe-at-the-webhook.md) |
| Offer a public page of plans | [Offer the plans page](developer/offer-the-plans-page.md) |
| Gate a view on a subscription | [Check whether a user is subscribed](how-to/check-whether-a-user-is-subscribed.md) |
| Send receipts and payment notices from your site | [Turn on the billing emails](developer/turn-on-the-billing-emails.md) |
| Include Stripe records in a person's data copy and account deletion | [Declare the Stripe records to django-mvp-compliance](how-to/declare-the-stripe-records-to-django-mvp-compliance.md) |

## Reference

| Subject | Page |
|---|---|
| Urls, template tag, system checks and the Account Center contribution | [The package](reference/package.md) |
| Settings, records, the catalogue, `stripe_sync`, the admin and the webhook | [Stripe app](reference/stripe-app.md) |
| The signal sent for each Stripe event | [Stripe events](reference/stripe-events.md) |
| The Subscription page and its components | [User subscriptions page](reference/user-subscriptions-page.md) |
| The plans page, its components, tag and filters | [Plans page](reference/plans-page.md) |
| Adding a namespace for another backend | [Namespaces](namespaces.md) |
