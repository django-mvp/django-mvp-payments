"""The demonstration project's own pages."""

from mvp.views import MVPTemplateView


class HomeView(MVPTemplateView):
    """Show what this package is, and where the component pages appear."""

    template_name = "demo/home.html"
    page_title = "Home"
    page_subtitle = "Payment and subscription interfaces as Cotton components"
    breadcrumbs = [{"text": "Home"}]


class SiteEmailsView(MVPTemplateView):
    """Prototype: every state of the site's billing emails, and a way to send each again.

    Throwaway. The emails themselves are read in Mailpit; this page links to each one,
    shows which setting turns it on, and sends a state again, either as a new Stripe event
    or as Stripe delivering the same event a second time.
    """

    template_name = "demo/site_emails.html"
    page_title = "Billing emails"
    page_subtitle = "The receipt, failed-payment and trial-ending emails, in every state"
    breadcrumbs = [{"text": "Home", "url": "/"}, {"text": "Billing emails"}]

    def get_context_data(self, **kwargs):
        """List the states, grouped by email, each with its newest message in Mailpit."""
        from demo.site_emails import MAILPIT_INBOX, STATES, inbox_link
        from mvp_payments.stripe import conf
        from mvp_payments.stripe.emails import KINDS

        groups = []
        for state in STATES:
            if not groups or groups[-1]["email"] != state.email:
                kind = KINDS[state.event_type]
                groups.append(
                    {
                        "email": state.email,
                        "event_type": state.event_type,
                        "setting": kind.setting,
                        "on": bool(conf.get(kind.setting)),
                        "rows": [],
                    }
                )
            groups[-1]["rows"].append({"state": state, "inbox": inbox_link(state)})
        return super().get_context_data(
            groups=groups,
            inbox_url=f"{MAILPIT_INBOX}/search?q=tag%3Asite-emails",
            **kwargs,
        )

    def post(self, request, *args, **kwargs):
        """Send one state again, as a new event or as the same event delivered twice."""
        from django.contrib import messages
        from django.shortcuts import redirect

        from demo.site_emails import BY_KEY, deliver

        state = BY_KEY.get(request.POST.get("state", ""))
        if state is None:
            return redirect(request.path)
        fresh = request.POST.get("action") != "redeliver"
        result = deliver(state, fresh=fresh)
        words = {
            "sent": "sent. Open it in Mailpit.",
            "already sent": "not sent: this event was already emailed, so a "
            "redelivery sends nothing.",
            "off": "not sent: its setting is off.",
            "no recipient": "not sent: the customer has no account or email address.",
        }.get(result, result)
        level = messages.success if result == "sent" else messages.info
        level(request, f"{state.email}, {state.title.lower()}: {words}")
        return redirect(request.path)
