"""The demo's admin, where the Stripe app's records and the demo's users can be looked at."""

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from demo.models import User

admin.site.register(User, UserAdmin)
