"""The demo's user model."""

from django.contrib.auth.models import AbstractUser
from mvp.models import PreferencesMixin


class User(PreferencesMixin, AbstractUser):
    """The demo's user: Django's own, plus its preferences."""

    class Meta:
        verbose_name = "user"
        verbose_name_plural = "users"
