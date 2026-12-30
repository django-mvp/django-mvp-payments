### Added

- A project can act on the Stripe events the webhook receives. `mvp_payments.stripe.signals.stripe_event_received` is sent for every verified event, whatever its type, after the app has synced the customer, carrying the `stripe.Event` and the matching `Customer` or `None`. A receiver that raises is logged by event id and type and the webhook still answers 200. The reference page is "Reacting to Stripe events".
