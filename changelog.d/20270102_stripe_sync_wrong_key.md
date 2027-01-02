### Fixed

- `stripe_sync` no longer deletes every customer when the secret key belongs to another Stripe account, or to test mode on a live site. It deletes the customers Stripe says it has no record of only once every customer has been asked about, and when Stripe lacks more than half of them it deletes none and stops with an error naming the likely cause. The new `--prune` option deletes them anyway.
- `stripe_sync` carries on past a customer it cannot sync instead of stopping there every time. It writes the customer's Stripe id and the kind of error to standard error, and ends with an error giving how many it synced and how many failed. It still stops at once on an error that would hit every customer: a refused key, no connection to Stripe or a rate limit.
- A customer made at Stripe for a user now carries the user's primary key as `user_pk` metadata, so it can be traced back to its user from Stripe's side. Customers made before this release have none.
- `Customer.sync()` takes `forget_missing`, which is `True` by default. When `False`, a customer Stripe has no record of is left alone and `sync()` returns `False`.
