### Added

- The receipt email names the card that paid, such as "Visa ending 4242", from the charge Stripe reports. Nothing is named for a payment by anything else.
- The failed-payment email gives the reason the card was declined when Stripe's reason is one a cardholder may be told, such as an expired card or insufficient funds. Reasons Stripe asks never to reveal, such as a card reported lost or stolen, are left out.

### Fixed

- The failed-payment email is sent for an invoice the last attempt marked uncollectible, as well as for an open one, so accounts whose retry settings end that way still tell the person about the final failure and let them pay the invoice.
