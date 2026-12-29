### Changed

- `CurrentSubscription.frequency_words` is now `mvp_payments.money.frequency_words`, with `interval_key` beside it. `PaymentPageView` uses Django's `LoginRequiredMixin`, and the Stripe app's system checks are registered from its app configuration with tags, so `check --tag mvp_payments_stripe` selects them.
