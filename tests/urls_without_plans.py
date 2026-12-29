"""The demo's routes with the plans page's include removed.

A project that mounted the Account Center's pages and never mounted the plans.
"""

from django.urls import URLResolver

from demo.urls import urlpatterns as demo_urlpatterns

urlpatterns = [
    pattern
    for pattern in demo_urlpatterns
    if not (isinstance(pattern, URLResolver) and pattern.app_name == "payments_plans")
]
