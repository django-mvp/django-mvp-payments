"""The demo's admin: the Stripe app's records and the demo's users."""

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from demo.models import User

admin.site.register(User, UserAdmin)
