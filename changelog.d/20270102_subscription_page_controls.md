### Fixed

- "Switch plans" is offered only to someone with an active or trialing subscription, the only people Stripe's plan-change screen accepts. Someone whose only subscription is past due, unpaid, incomplete or paused is offered "Manage subscription" alone instead of a button that always failed. With one subscribed and one other current subscription, "Switch plans" opens the portal's home, where the person picks, as the page lists both.
- "Manage subscription" and "Switch plans" work without any setup: each brings `billing_portal.js` into the page's head through django-mvp's head portal, once per page. A project that loads the script in its own base template can remove that line. While a request runs the button is disabled and marked busy, so a double click no longer opens two portal sessions.
- "Switch plans" says it opens Stripe's site, like "Manage subscription", and visitor-facing text says "Stripe" instead of "the provider".

### Added

- `<c-stripe.portal-control>`, the control "Manage subscription" and "Switch plans" are both drawn with.
