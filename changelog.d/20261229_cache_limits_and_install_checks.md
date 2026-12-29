### Added

- System checks that say what a slightly wrong install needs. `mvp_payments.W001` warns when `mvp` comes before `mvp_payments` in `INSTALLED_APPS`, `mvp_payments.E001` reports a Stripe app whose URLs are not mounted, `mvp_payments_stripe.W003` warns about a local-memory cache, `mvp_payments_stripe.W002` about a key in `MVP_PAYMENTS` the app does not read, and `mvp_payments_stripe.E003` and `E004` about a `MVP_PAYMENTS` that is not a dictionary and a timeout that is not a whole number of seconds above zero. Installing the Stripe app without the `stripe-lite` extra, a contribution with no pages or with two pages of one slug, and `{% stripe_plans %}` without the request in the context now raise `ImproperlyConfigured` that says what to change.

### Changed

- `mvp_payments_stripe.W001` now says that the dummy cache also stops the rate limits and the pause on the return from Stripe. The rate limits refuse every request when the cache stores nothing, instead of allowing every one. `MVP_PAYMENTS` is read in one place, `mvp_payments.stripe.conf`, and `mvp_payments.stripe.client.TIMEOUT` is now `mvp_payments.stripe.conf.TIMEOUT`.
