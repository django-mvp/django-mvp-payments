### Added

- A customer's admin page lists the customer's subscriptions, read-only, each linking to its own page.
- Each Stripe identifier on a customer's or subscription's admin page links to that record in Stripe's dashboard, in test mode when the secret key is a test key.
- A "Sync from Stripe" admin action on both lists brings the selected customers' subscriptions into step with Stripe, as `stripe_sync --user` does. It keeps a customer Stripe has no record of, and one staff user may sync 20 customers a minute.
- The subscription list can be filtered by whether a subscription cancels at the end of its period.

### Fixed

- Searching the customer and subscription lists no longer raises `FieldError` when the user model has no `email` field: the email address is searched only when the field exists.
