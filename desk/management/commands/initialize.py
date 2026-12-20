import os
import secrets

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Create the first-run setup code if the database has no users."

    def handle(self, **kwargs):
        if User.objects.exists():
            return
        key = settings.DATA / "setup-code"
        if not key.exists():
            with os.fdopen(
                os.open(key, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
            ) as f:
                f.write(secrets.token_urlsafe(24) + "\n")
        self.stdout.write(f"Read the one-time setup code at {key}")
