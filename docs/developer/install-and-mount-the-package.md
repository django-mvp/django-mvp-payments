# How to install and mount the package

This adds the package to a django-mvp project and puts a Billing group in the Account Center. It
needs no payment provider yet. The Stripe app, which gives the group a page to show, is a
separate step: [install the Stripe app](../how-to/install-the-stripe-app.md).

1. Install the package:

   ```bash
   pip install django-mvp-payments
   ```

   It needs Python 3.12 or later, Django 5.2, 6.0 or 6.1, and django-mvp 0.51 or later.

2. Add it to `INSTALLED_APPS` **above** `mvp`:

   ```python
   INSTALLED_APPS = [
       ...,
       "mvp_payments",
       "mvp",
   ]
   ```

   The package ships its own `mvp/account/overview.html` and extends django-mvp's from inside it.
   Django finds the first template of a name in `INSTALLED_APPS` order, so with `mvp` first the
   payments card is missing from the overview without an error. System check
   `mvp_payments.W001` warns about this order.

3. Include its URLs inside the Account Center's own prefix, or wherever you want the pages:

   ```python
   urlpatterns = [
       ...,
       path("account/billing/", include("mvp_payments.urls")),
   ]
   ```

   The package's addresses carry no backend name, so the subscription page is at
   `account/billing/subscription/`.

4. Run `python manage.py check`. With nothing else installed it reports nothing from this
   package, and the Account Center shows no payments entry, because a backend you have not
   installed contributes nothing.

To see a page, [install the Stripe app](../how-to/install-the-stripe-app.md). To offer a public plans page
as well, [offer the plans page](offer-the-plans-page.md).
