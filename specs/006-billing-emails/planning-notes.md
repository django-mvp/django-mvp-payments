# Planning notes — 006 Billing emails

Suggestions for how this is built. Research answers each one by name. Add to this file at any time
before the build starts.

## The prototype

The emails were shown and agreed as a prototype, recorded in #146, on the branch
`prototype-site-emails`. Its `PROTOTYPE.md` lists every state it seeds, the templates to start
from, the components, and what it faked. The whole of it is this feature. It is a guide to the
look and the shape of the code, never code to keep: the build starts from its templates and
components where they serve, and its demo page and seed command are not part of the build.

## From the prototype's hand-over

Hang the sending off the `stripe_event_received` signal from #143 rather than calling it directly,
as the prototype did.

Decide whether "once per event" is a cache entry, as the prototype has it, or a small table of the
event identifiers that were emailed, and test a repeated event either way.

Ask Stripe for what the prototype faked under `proto_` keys: the preview of the next invoice, the
next phase of a subscription schedule, whether the customer has a default payment method, and the
display names of tax rates.

The three emails share one context shape (the first name, the user subscriptions page and the
plan), so give them one base. Render the subject first and hand it to both bodies, so the HTML's
title is the subject without a second copy of its wording.

Build the trial-ending email's date and plan wording in the context rather than with `{% with %}`
in both bodies.

The receipt's summary component would be useful to any package that emails a summary. Its natural
home may be django-mvp, as an email component of its own; decide whether to propose it there or
keep it in the `stripe` namespace.
