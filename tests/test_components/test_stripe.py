"""Every component renders standalone, from its attributes alone.

No view runs to produce these — ``cotton_render`` builds a bare request and passes each
dataclass straight through as a component attribute, which is exactly the guarantee a project
overriding this page's template, or placing one of these components elsewhere, relies on.
"""

import re

import pytest

from mvp_payments.money import Money
from mvp_payments.namespaces.stripe_records import CurrentSubscription
from tests.dates import PERIOD_END, PERIOD_START, as_displayed


class TestAmount:
    def test_no_amount_renders_nothing(self, cotton_render):
        html = cotton_render("stripe.amount", amount=None)

        assert html.strip() == ""

    def test_renders_the_amount_it_was_given(self, cotton_render):
        html = cotton_render(
            "stripe.amount", amount=Money(minor_units=2000, currency="USD")
        )

        assert "20.00 USD" in html

    def test_a_currencyless_amount_renders_nothing_for_the_figure(self, cotton_render):
        html = cotton_render(
            "stripe.amount", amount=Money(minor_units=2000, currency="")
        )

        assert "2000" not in html
        assert "20.00" not in html


def current_subscription(**overrides):
    fields = {
        "status": "active",
        "name": "Premium monthly",
        "amount": Money(minor_units=2500, currency="USD"),
        "interval": "month",
        "interval_count": 1,
        "period_start": None,
        "period_end": None,
    }
    return CurrentSubscription(**{**fields, **overrides})


class TestSubscription:
    def test_the_plan_names_the_card_as_its_heading(self, cotton_render):
        html = cotton_render("stripe.subscription", subscription=current_subscription())

        assert re.search(r"<h2[^>]*>.*Premium monthly.*</h2>", html, re.DOTALL)

    def test_renders_the_status_name_amount_and_frequency(self, cotton_render):
        html = cotton_render("stripe.subscription", subscription=current_subscription())

        assert "active" in html
        assert "Premium monthly" in html
        assert "25.00 USD" in html
        assert "every month" in html

    def test_renders_a_recorded_period(self, cotton_render):
        subscription = current_subscription(
            period_start=PERIOD_START, period_end=PERIOD_END
        )

        html = cotton_render("stripe.subscription", subscription=subscription)

        assert as_displayed(PERIOD_START) in html
        assert as_displayed(PERIOD_END) in html

    def test_an_unrecognised_status_renders_as_itself_with_no_special_variant(
        self, cotton_render
    ):
        html = cotton_render(
            "stripe.subscription", subscription=current_subscription(status="paused")
        )

        assert "paused" in html

    def test_an_unrecognised_interval_renders_as_itself(self, cotton_render):
        subscription = current_subscription(interval="fortnight")

        html = cotton_render("stripe.subscription", subscription=subscription)

        assert "fortnight_1" in html

    def test_a_price_with_no_fixed_amount_shows_no_figure(self, cotton_render):
        html = cotton_render(
            "stripe.subscription", subscription=current_subscription(amount=None)
        )

        assert "None" not in html
        assert "Premium monthly" in html


class TestPlansLink:
    def test_a_subscriber_is_offered_a_switch_through_the_plan_change_endpoint(
        self, cotton_render
    ):
        html = cotton_render(
            "stripe.plans-link",
            url="/account/billing/plans/",
            subscribed=True,
            switch_endpoint="/api/plan-switch/",
        )

        assert "<button" in html
        assert "data-mvp-payments-portal-link" in html
        assert 'data-endpoint="/api/plan-switch/"' in html
        assert re.search(r'data-csrf-token="[^"]+"', html)
        assert re.search(
            r'<p hidden role="alert" data-mvp-payments-portal-link-failure', html
        )
        assert re.search(
            r'<p hidden role="alert" data-mvp-payments-portal-link-stale[^>]*>\s*'
            r"This page is out of date\. Reload it and try again\.",
            html,
        )
        assert "/account/billing/plans/" not in html

    def test_the_switch_says_it_opens_stripes_site_like_the_portal_control(
        self, cotton_render
    ):
        html = cotton_render(
            "stripe.plans-link", subscribed=True, switch_endpoint="/api/plan-switch/"
        )

        note_id = re.search(r'aria-describedby="([\w-]+)"', html).group(1)
        assert re.search(rf'id="{note_id}"[^>]*>\s*Opens Stripe\'s own site\.', html)

    def test_next_to_the_portal_control_no_id_repeats(self, cotton_render_string):
        html = cotton_render_string(
            '<c-stripe.plans-link subscribed switch_endpoint="/api/switch/" />'
            '<c-stripe.portal-link endpoint="/api/portal/" />'
        )

        ids = re.findall(r'\bid="([^"]+)"', html)
        assert len(ids) == 2
        assert len(set(ids)) == 2

    def test_a_subscriber_with_no_plan_change_endpoint_is_offered_nothing(
        self, cotton_render
    ):
        html = cotton_render(
            "stripe.plans-link", url="/account/billing/plans/", subscribed=True
        )

        assert html.strip() == ""

    def test_somebody_on_no_plan_is_offered_a_choice(self, cotton_render):
        html = cotton_render(
            "stripe.plans-link", url="/account/billing/plans/", subscribed=False
        )

        assert 'href="/account/billing/plans/"' in html
        assert "data-mvp-payments-portal-link" not in html

    def test_given_no_address_it_renders_nothing_at_all(self, cotton_render):
        html = cotton_render("stripe.plans-link", url=None)

        assert html.strip() == ""


class TestProviderReturn:
    """``<c-stripe.provider-return>`` — waiting on a payment to arrive."""

    def test_renders_nothing_without_a_state(self, cotton_render):
        assert cotton_render("stripe.provider-return", state=None).strip() == ""

    def test_while_polling_it_says_the_payment_is_being_confirmed(self, cotton_render):
        html = cotton_render(
            "stripe.provider-return",
            state={"attempt": 1, "poll_url": "/billing/?returned=2"},
        )

        assert 'role="status"' in html
        assert "Confirming your payment" in html

    def test_out_of_polls_it_says_to_reload_later(self, cotton_render):
        html = cotton_render(
            "stripe.provider-return",
            state={"attempt": 5, "poll_url": None},
        )

        assert "Reload this page later." in html
        assert "Confirming your payment" not in html


class TestPortalLink:
    def test_given_an_endpoint_it_renders_a_control_carrying_it_and_a_csrf_token(
        self, cotton_render
    ):
        html = cotton_render(
            "stripe.portal-link", endpoint="/api/stripe/customer-portal/"
        )

        assert 'data-endpoint="/api/stripe/customer-portal/"' in html
        assert re.search(r'data-csrf-token="[^"]+"', html)
        assert "<button" in html
        assert re.search(r'aria-describedby="([\w-]+)"', html)
        note_id = re.search(r'aria-describedby="([\w-]+)"', html).group(1)
        assert f'id="{note_id}"' in html
        assert re.search(
            r'<p hidden role="alert" data-mvp-payments-portal-link-failure', html
        )
        assert re.search(
            r'<p hidden role="alert" data-mvp-payments-portal-link-stale', html
        )

    def test_given_no_endpoint_it_states_stripe_manages_it_and_renders_no_control(
        self, cotton_render
    ):
        html = cotton_render("stripe.portal-link", endpoint=None)

        assert "<button" not in html
        assert "managed on Stripe's site" in html
        assert "cannot be reached" in html.lower()

    def test_the_control_says_it_opens_stripes_site(self, cotton_render):
        html = cotton_render("stripe.portal-link", endpoint="/api/portal/")

        note_id = re.search(r'aria-describedby="([\w-]+)"', html).group(1)
        assert re.search(rf'id="{note_id}"[^>]*>\s*Opens Stripe\'s own site\.', html)


class TestTheWordsAVisitorReads:
    """The parts are in the ``stripe`` namespace, so they name Stripe."""

    def test_no_part_calls_stripe_the_provider(self, cotton_render):
        rendered = [
            cotton_render("stripe.portal-link", endpoint="/api/portal/"),
            cotton_render("stripe.portal-link", endpoint=None),
            cotton_render(
                "stripe.plans-link", subscribed=True, switch_endpoint="/api/switch/"
            ),
            cotton_render(
                "stripe.provider-return", state={"attempt": 1, "poll_url": "/b/?r=2"}
            ),
            cotton_render(
                "stripe.provider-return", state={"attempt": 5, "poll_url": None}
            ),
        ]

        for html in rendered:
            assert "provider" not in html.lower()


class TestNoSubscription:
    def test_a_short_heading_and_a_supporting_line_like_the_other_empty_states(
        self, cotton_render
    ):
        html = cotton_render("stripe.no-subscription")

        assert re.search(r"<h\d[^>]*>\s*No subscription\s*</h\d>", html)
        assert "You don't have an active subscription." in html


def plans_on_offer(intervals=("month", "year")):
    """What ``{% stripe_plans %}`` returns, for one plan at each interval given."""
    prices = [
        {
            "id": f"price_{interval}",
            "unit_amount": 1000,
            "currency": "usd",
            "recurring": {"interval": interval, "interval_count": 1},
            "product": {"id": "prod_1", "name": "Team", "marketing_features": []},
            "sign_in_url": "/accounts/login/",
        }
        for interval in intervals
    ]
    return {
        "prices": prices,
        "intervals": [
            {"key": f"{interval}_1", "label": interval.title()}
            for interval in intervals
        ],
        "first_interval": f"{intervals[0]}_1",
        "held": [],
        "ready": "",
        "signed_in": True,
        "login_url": "/accounts/login/",
        "checkout_url": "/checkout/",
        "subscriptions_url": "/account/subscription/",
        "return_to": "/plans/",
        "id_prefix": "mvp-payments",
    }


class TestPlans:
    def test_two_on_one_page_share_no_id_and_no_radio_group(self, cotton_render_string):
        html = cotton_render_string(
            '<c-stripe.plans :plans="plans" />'
            '<c-stripe.plans :plans="plans" prefix="compare" />',
            context={"plans": plans_on_offer()},
        )

        ids = re.findall(r'\bid="([^"]+)"', html)
        assert ids
        assert len(ids) == len(set(ids))
        assert set(re.findall(r'name="([^"]+-interval)"', html)) == {
            "mvp-payments-interval",
            "compare-interval",
        }
        for described in re.findall(r'aria-describedby="([^"]+)"', html):
            assert ids.count(described) == 1

    def test_each_card_is_anchored_by_its_prefix_and_its_price(self, cotton_render):
        html = cotton_render("stripe.plans", plans=plans_on_offer(), prefix="compare")

        assert 'id="compare-price_month"' in html
        assert 'id="compare-price_year"' in html

    def test_under_frequency_headings_the_plans_are_one_level_below(
        self, cotton_render
    ):
        html = cotton_render("stripe.plans", plans=plans_on_offer())

        assert re.findall(r"<h2[^>]*>\s*([^<]+?)\s*</h2>", html) == ["Month", "Year"]
        assert len(re.findall(r"<h3[^>]*>", html)) == 2

    def test_with_one_frequency_the_plans_are_the_first_level_below_the_page(
        self, cotton_render
    ):
        html = cotton_render("stripe.plans", plans=plans_on_offer(("month",)))

        assert len(re.findall(r"<h2[^>]*>", html)) == 1
        assert "<h3" not in html

    def test_the_switch_is_hidden_until_alpine_shows_it(self, cotton_render):
        html = cotton_render("stripe.plans", plans=plans_on_offer())

        switch = re.search(r'<[^>]*role="radiogroup"[^>]*>', html).group(0)
        assert re.search(r"\shidden(\s|>)", switch)
        assert 'x-bind:hidden="false"' in switch

    def test_a_plan_the_reader_has_says_so_in_words_not_a_tooltip(self, cotton_render):
        plans = {**plans_on_offer(("month",)), "held": ["price_month"]}

        html = cotton_render("stripe.plans", plans=plans)

        assert "You already have this plan." in html
        assert "subscribed" not in html.lower()
        assert "title=" not in html


class TestPlansUnavailable:
    def test_renders_its_sentence_given_nothing(self, cotton_render):
        html = cotton_render("stripe.plans-unavailable")

        assert "mvp-list-empty" in html


class TestStandalone:
    def test_amount_renders_inside_an_unrelated_template(self, cotton_render_string):
        html = cotton_render_string(
            '<article><h2>Order summary</h2><c-stripe.amount :amount="amount" /></article>',
            context={"amount": Money(minor_units=2000, currency="USD")},
        )

        assert "Order summary" in html
        assert "20.00 USD" in html

    def test_subscription_renders_inside_an_unrelated_template(
        self, cotton_render_string
    ):
        subscription = current_subscription()

        html = cotton_render_string(
            "<aside><h3>Dashboard widget</h3>"
            '<c-stripe.subscription :subscription="subscription" /></aside>',
            context={"subscription": subscription},
        )

        assert "Dashboard widget" in html
        assert "active" in html

    def test_portal_link_renders_inside_an_unrelated_template(
        self, cotton_render_string
    ):
        html = cotton_render_string(
            '<nav><span>Account</span><c-stripe.portal-link :endpoint="endpoint" /></nav>',
            context={"endpoint": "/api/stripe/customer-portal/"},
        )

        assert "Account" in html
        assert 'data-endpoint="/api/stripe/customer-portal/"' in html
        assert re.search(r'data-csrf-token="[^"]+"', html)

    def test_no_subscription_renders_inside_an_unrelated_template(
        self, cotton_render_string
    ):
        html = cotton_render_string(
            "<main><h1>Welcome</h1><c-stripe.no-subscription /></main>"
        )

        assert "Welcome" in html
        assert "You don't have an active subscription." in html


@pytest.mark.django_db
class TestEmailSummary:
    def test_each_row_shows_its_label_detail_and_value(self, cotton_render):
        html = cotton_render(
            "stripe.email.summary-row",
            label="Premium",
            detail="1 Jan to 31 Jan",
            value="20.00 USD",
        )

        assert "Premium" in html
        assert "1 Jan to 31 Jan" in html
        assert "20.00 USD" in html

    def test_a_row_without_detail_has_no_muted_line(self, cotton_render):
        html = cotton_render("stripe.email.summary-row", label="Paid on", value="1 Jan")

        assert "mvp-email-muted" not in html

    def test_the_total_row_is_marked(self, cotton_render):
        plain = cotton_render("stripe.email.summary-row", label="Tax", value="1.00")
        total = cotton_render(
            "stripe.email.summary-row", label="Total paid", value="21.00", total=True
        )

        assert "font-weight:700" not in plain
        assert "font-weight:700" in total
