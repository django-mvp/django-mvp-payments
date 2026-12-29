### Fixed

- Coming back from Stripe's billing portal or a plan switch lands on the plain subscriptions page and no longer talks about a payment after a cancellation. While a payment from a checkout is being confirmed the page offers no second checkout, the waiting message is a polite status message that does not interrupt a screen reader, and a hidden live region says when the subscription has arrived.

### Removed

- The return view no longer looks a Checkout Session up from `session_id`, which could no longer be reached since a customer is made before every checkout. `session_id` now only marks a return from checkout.
