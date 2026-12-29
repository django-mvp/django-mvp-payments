"""The demo's user model."""

from django.contrib.auth.models import AbstractUser
from mvp.models import PreferencesMixin


class User(PreferencesMixin, AbstractUser):
    """The demo's user: Django's own, plus the preferences django-mvp keeps on each person."""

    class Meta:
        verbose_name = "user"
        verbose_name_plural = "users"
