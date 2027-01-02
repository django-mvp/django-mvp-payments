### Fixed

- The plans and subscription parts have a proper heading outline. With several billing frequencies each has an `<h2>` heading, kept for screen readers when the switch shows it, and the plan names under it are `<h3>`. Each subscription on the subscriptions page is headed by its plan's name.
- Two `<c-stripe.plans>` on one page no longer clash: the new optional `prefix` starts every id they write and the switch's radio name. Card ids are now `mvp-payments-<price id>` by default, and the sign-in return anchors to that id.
- Without JavaScript the billing-frequency switch, which could not work, is hidden.
- A plan the person already has says so in words under its card, "You already have this plan.", instead of a tooltip claiming they were subscribed, which touch and keyboard users never saw and which was untrue for a past-due or paused subscription.
- The empty subscriptions state has a short heading and a supporting line, like the other empty states.
