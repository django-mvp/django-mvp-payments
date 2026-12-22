"""A billing period, and its dates as a page prints them.

A test that looks for a period on a page asserts on the dates as Django's ``date``
filter prints them, never on the year alone: four digits can turn up anywhere in a
rendered page, inside a generated element id or a token.
"""

from datetime import UTC, datetime

from django.template.defaultfilters import date
from django.utils import timezone

PERIOD_START = datetime(2019, 3, 14, 12, tzinfo=UTC)
PERIOD_END = datetime(2019, 4, 14, 12, tzinfo=UTC)


def as_displayed(value: datetime) -> str:
    """The date as ``{{ value|date }}`` prints it in the current time zone."""
    return date(timezone.localtime(value))
