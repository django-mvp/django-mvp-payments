"""Payment and subscription UI as Cotton components for django-mvp projects."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("django-mvp-payments")
except PackageNotFoundError:
    # Imported from a source tree that was never installed.
    __version__ = "0+unknown"
