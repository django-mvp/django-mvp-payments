### Fixed

- Bringing a customer's subscriptions into step with Stripe no longer holds a database lock, or a transaction, while Stripe is asked, so a slow Stripe cannot leave connections waiting for minutes. A product's name now comes from the cached plans where it can, which saves one request per product, and a subscription that lacks a field the app reads is logged and left as it was, instead of making the webhook answer 500 for three days of retries.
