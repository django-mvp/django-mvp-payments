"""The demo's routes with this package's include removed.

A project that installed the backend and this package but never added the line that mounts
this package's pages (FS-001).
"""

from django.urls import URLResolver

from demo.urls import urlpatterns as demo_urlpatterns

urlpatterns = [
    pattern
    for pattern in demo_urlpatterns
    if not (isinstance(pattern, URLResolver) and pattern.app_name == "payments")
]
