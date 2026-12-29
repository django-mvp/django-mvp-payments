### Fixed

- A customer's email address, name, address and phone number no longer appear in an error report when bringing their subscriptions into step with Stripe fails, and neither Stripe secret appears in a report of a failure building the Stripe client.

- When two first checkouts by one person run at the same moment, the extra customer made at Stripe is deleted straight away, so the person's email address is not left on a customer the site never records and erasure never reaches.
