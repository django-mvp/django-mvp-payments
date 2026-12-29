### Fixed

- A change to the plans that a Stripe webhook reports is no longer undone by a read of Stripe that began just before it, which kept the old list for an hour and made a newly created price impossible to buy. When the list expires, one worker at a time reads Stripe again while the others keep showing the last list.
