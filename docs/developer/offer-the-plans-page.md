# How to offer the plans page

The plans page is a public page that draws every recurring price in your Stripe account. It needs
the [Stripe app](../how-to/install-the-stripe-app.md), a `STRIPE_SECRET_KEY`, and
[the package's URLs](install-and-mount-the-package.md) mounted, because its checkout form posts
to them.

1. Include the plans URLs at the address you choose, outside the Account Center:

   ```python
   urlpatterns = [
       ...,
       path("account/billing/", include("mvp_payments.urls")),
       path("plans/", include("mvp_payments.plans_urls")),
   ]
   ```

   The page is then at `/plans/` and is reached by the name `payments_plans:stripe-plans`. If
   `mvp_payments.urls` is not included, system check `mvp_payments.E001` reports it.

2. Link to it from your navigation. The page has no Account Center entry, so name
   `payments_plans:stripe-plans` as the view of one of your own menu items, or use it in a
   template:

   ```django
   <a href="{% url 'payments_plans:stripe-plans' %}">Plans</a>
   ```

3. Add a product and a recurring price in the Stripe dashboard. The page shows it within an hour,
   or at once when a webhook reports the change: see
   [point Stripe at the webhook](../how-to/point-stripe-at-the-webhook.md). The hour is
   `STRIPE_CATALOGUE_TIMEOUT`.

To draw the plans on a page of your own instead, use the `{% stripe_plans %}` tag described in
[the plans page reference](../reference/plans-page.md#placing-and-replacing).
