import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from .maintenance import daily, queue, snapshot, version


class MaintenanceTests(TestCase):
    def test_retention(self):
        with TemporaryDirectory() as temp:
            data = Path(temp)
            (data / "secret").write_text("example")
            with closing(sqlite3.connect(data / "desk.sqlite3")) as db:
                db.executescript(
                    "CREATE TABLE django_session (id INTEGER); INSERT INTO django_session VALUES (1); CREATE TABLE desk_business(id INTEGER,zone TEXT); INSERT INTO desk_business VALUES(1,'UTC');"
                )
            base = datetime(2030, 1, 1, 3, tzinfo=timezone.utc)
            daily(data, base - timedelta(minutes=1))
            self.assertFalse(list((data / "backups").iterdir()))
            snapshot(data, data / "backups" / "manual-test")
            for i in range(18):
                daily(data, base + timedelta(days=i))
            self.assertEqual(len(list((data / "backups").iterdir())), 15)
            with closing(
                sqlite3.connect(data / "backups" / "daily-2030-01-18" / "desk.sqlite3")
            ) as db:
                self.assertEqual(
                    db.execute("SELECT count(*) FROM django_session").fetchone(), (0,)
                )

    def test_release_request(self):
        self.assertGreater(version("v1.10.0"), version("v1.2.9"))
        for bad in ["main", "v1.2", "v1.2.3-rc", "../v1.2.3"]:
            with self.assertRaises(ValueError):
                version(bad)
        with TemporaryDirectory() as temp:
            queue(Path(temp), {"action": "backup"})
            with self.assertRaises(ValueError):
                queue(Path(temp), {"action": "backup"})
