"""The emails the site sends from what Stripe reports.

They are receipts, failed payments and trials that are ending.

One :class:`BillingEmail` subclass describes each email: the Stripe event that sends
it, the ``MVP_PAYMENTS`` setting that turns it on and the prefix of its templates.
:func:`send_for_event` receives every verified event and sends the email the event's
type calls for, at most once for each event.

Nothing here changes a record, and every figure in an email is one Stripe states.
"""

from __future__ import annotations

import logging
from typing import Any

import stripe
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from mvp.preferences import registry

from mvp_payments.contributions import APP_NAMESPACE

from . import conf
from .models import Customer, EmailedEvent

logger = logging.getLogger(__name__)

TEMPLATE_DIR = "mvp_payments/stripe/email"


class BillingEmail:
    """One email the site sends about an event Stripe reported.

    A subclass sets ``event_type``, ``setting`` and ``prefix``, and overrides
    :meth:`fetch` to ask Stripe for what the email states and :meth:`context` to turn
    that into what its templates read.

    Args:
        event: The verified event.
        customer: The customer the event is about.

    Attributes:
        event_type: The Stripe event type that sends the email.
        setting: The ``MVP_PAYMENTS`` key that turns the email on.
        prefix: The start of the template names: ``<prefix>_subject.txt``,
            ``<prefix>_message.txt`` and ``<prefix>_message.html``, in
            ``mvp_payments/stripe/email/``.
        event: The verified event.
        customer: The customer the event is about.
    """

    event_type = ""
    setting = ""
    prefix = ""
    event: stripe.Event
    customer: Customer

    def __init__(self, event: stripe.Event, customer: Customer) -> None:
        self.event = event
        self.customer = customer

    def recipient(self) -> Any | None:
        """Find the person the email is for.

        Returns:
            The customer's account, or ``None`` when it is inactive or holds no address.
        """
        user = self.customer.user
        if not user.is_active or not getattr(user, "email", ""):
            return None
        return user

    def fetch(self) -> Any | None:
        """Ask Stripe for what the email states.

        Returns:
            What :meth:`context` reads, or ``None`` when Stripe says there is nothing to
            send. The event's own object unless a subclass asks for more.
        """
        return self.event.data.object

    def context(self, user: Any, data: Any) -> dict[str, Any]:
        """Build what the templates read.

        Args:
            user: The person the email is for.
            data: What :meth:`fetch` returned.

        Returns:
            The person's first name, empty when none is on record, and the path of the
            page where the control that opens Stripe's billing portal is.
        """
        return {
            "name": user.get_short_name(),
            "subscriptions_path": reverse(f"{APP_NAMESPACE}:stripe-subscription"),
        }

    def render(self, context: dict[str, Any]) -> tuple[str, str, str]:
        """Render the subject, the plain text and the HTML.

        The subject is rendered first and handed to both bodies as ``subject``, so
        neither repeats its wording.

        Args:
            context: What :meth:`context` built.

        Returns:
            The subject, always one line, the plain text and the HTML.
        """
        subject = " ".join(
            render_to_string(
                f"{TEMPLATE_DIR}/{self.prefix}_subject.txt", context
            ).split()
        )
        context = {**context, "subject": subject}
        text = render_to_string(f"{TEMPLATE_DIR}/{self.prefix}_message.txt", context)
        html = render_to_string(f"{TEMPLATE_DIR}/{self.prefix}_message.html", context)
        return subject, text, html

    def send(self, user: Any) -> bool:
        """Write the email in the person's language and time zone, and send it.

        Args:
            user: The person the email is for.

        Returns:
            ``True`` when an email was sent, ``False`` when :meth:`fetch` found nothing
            to send.
        """
        data = self.fetch()
        if data is None:
            return False
        locale = registry.get_preferences(user)["locale"]
        language = locale.get("language") or settings.LANGUAGE_CODE
        with translation.override(language), timezone.override(locale["timezone"]):
            subject, text, html = self.render(self.context(user, data))
        message = EmailMultiAlternatives(subject, text, to=[user.email])
        message.attach_alternative(html, "text/html")
        message.send()
        return True


#: The email each event type sends. Each email adds itself here.
EMAILS: dict[str, type[BillingEmail]] = {}


def send_for_event(
    sender: Any, event: stripe.Event, customer: Customer | None, **kwargs: Any
) -> None:
    """Send the email a verified event calls for, if the project turned it on.

    Connected to ``stripe_event_received``. The event is claimed before the email is
    written, so Stripe delivering it twice, or twice at once, sends one. A failure
    releases the claim, so the next delivery tries again, and is logged as the event's
    identifier, its type and the exception's class: never its message, which can hold an
    address, and never the traceback.

    Args:
        sender: The signal's sender, ``stripe.Event``.
        event: The verified event.
        customer: The customer the event is about, or ``None`` when the site keeps none.
        **kwargs: The rest of the signal's arguments.
    """
    email_class = EMAILS.get(event.type)
    if email_class is None or customer is None or not conf.get(email_class.setting):
        return
    email = email_class(event, customer)
    user = email.recipient()
    if user is None or not EmailedEvent.objects.claim(event.id):
        return
    try:
        sent = email.send(user)
    except Exception as error:
        logger.error(  # noqa: TRY400
            "The email for Stripe event %s (%s) failed with %s.",
            event.id,
            event.type,
            type(error).__name__,
        )
        sent = False
    if not sent:
        EmailedEvent.objects.release(event.id)
