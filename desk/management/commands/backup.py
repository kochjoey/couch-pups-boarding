from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from desk.maintenance import snapshot


class Command(BaseCommand):
    help = "Take a verified snapshot outside the source tree."

    def add_arguments(self, parser):
        parser.add_argument("directory")

    def handle(self, directory, **options):
        dest = Path(directory).resolve()
        if dest.exists() or dest.is_relative_to(settings.BASE):
            raise CommandError("Choose a new folder outside the source tree.")
        snapshot(settings.DATA, dest)
        self.stdout.write("Backup verified. Protect it like the live database.")
