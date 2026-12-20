import hashlib
import io
import json
import os
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from . import maintenance as ops
from . import releases
from .models import Business


@override_settings(
    ALLOWED_HOSTS=["testserver"],
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class UpdateTests(TestCase):
    tag = "v99.0.0"
    real_proof = staticmethod(releases.verify_proof)

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.proof = self.enterContext(
            patch.object(releases, "verify_proof", side_effect=self.fake_proof)
        )
        self.enterContext(override_settings(DATA=self.data))
        self.enterContext(
            patch.dict(
                os.environ,
                BOARD_REPOSITORY="example/boarding",
                BOARD_MANAGED="1",
                BOARD_UPDATER="1",
                BOARD_CHECK_ONLY="0",
            )
        )
        self.fake = self.enterContext(patch.object(releases, "fetch"))
        self.header = self.sign(b"archive")
        self.fake.return_value = self.header
        Business.objects.create()
        self.client.force_login(
            User.objects.create_superuser("admin", password="test-only")
        )

    def sign(self, archive):
        digest = hashlib.sha256(archive).hexdigest()
        sig = "test:" + hashlib.sha256(releases.message(self.tag, digest)).hexdigest()
        return json.dumps(dict(version=self.tag, sha256=digest, signature=sig)).encode()

    @staticmethod
    def fake_proof(payload, signature):
        if signature != "test:" + hashlib.sha256(payload).hexdigest():
            raise ValueError

    def test_offline_trust_without_home_directory(self):
        with patch.dict(os.environ, HOME="/dev/null"):
            self.assertIsNotNone(releases.verifier())

    def test_period_and_failures(self):
        data = self.data
        self.assertEqual(releases.check(data, now=1)["tag"], self.tag)
        releases.check(data, now=86400)
        self.fake.assert_called_once_with("update.json", releases.METADATA_LIMIT)
        self.fake.side_effect = releases.UpdateError("Offline")
        failed = releases.check(data, now=86401)
        self.assertEqual(failed["error"], "Offline")
        self.assertFalse(releases.available(failed, "v1.0.0"))
        self.fake.side_effect = None
        self.assertTrue(releases.check(data, now=90000)["error"])
        self.assertFalse(releases.check(data, now=90001)["error"])
        (data / "updates-paused").touch()
        self.assertFalse(releases.check(data, now=180000))
        self.assertEqual(releases.check(data, manual=True)["tag"], self.tag)
        self.assertEqual(self.fake.call_count, 4)

    def test_integrity(self):
        raw = self.header + b"\narchive"
        for bad in [
            raw + b"!",
            raw.replace(b"v99", b"v98"),
            b"{}\narchive",
            b"null\narchive",
        ]:
            with self.assertRaises(releases.UpdateError):
                releases.inspect_bundle(bad, "v1.0.0")
        with self.assertRaises(releases.UpdateError):
            releases.inspect_bundle(raw, self.tag)
        self.proof.side_effect = self.real_proof
        with self.assertRaises(releases.UpdateError):
            releases.verify(self.header)

    def test_stage(self):
        data = self.data
        for path in ("serve.py", "requirements.txt"):
            (data / path).write_text("original")

        def package(extra, supervisor="original"):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                for name in (
                    "manage.py",
                    "desk/settings.py",
                    "desk/wsgi.py",
                    "templates/login.html",
                    extra,
                ):
                    z.writestr(name, "data")
                z.writestr("VERSION", self.tag[1:])
                z.writestr("serve.py", supervisor)
                z.writestr("requirements.txt", "original")
            header = self.sign(buf.getvalue())
            self.fake.return_value = header + b"\n" + buf.getvalue()
            return releases.verify(header)

        for path in (
            "../secret",
            "data/desk.sqlite3",
            "static/invoices.txt",
            "/secret",
            "release-signers",
        ):
            with self.assertRaises(releases.UpdateError):
                releases.stage(data, data, package(path), "v1.0.0")
        with self.assertRaises(releases.UpdateError):
            releases.stage(data, data, package("desk/module.py", "different"), "v1.0.0")
        job = package("desk/module.py")
        with self.assertRaises(releases.UpdateError):
            releases.stage(data, data, {**job, "digest": "0" * 64}, "v1.0.0")
        staged = releases.stage(data, data, job, "v1.0.0")
        self.assertTrue((staged / "desk/module.py").is_file())

    def test_admin_and_preview(self):
        self.client.post("/maintenance/", {"action": "check"})
        self.assertContains(self.client.get("/maintenance/"), "Back up and install")
        with patch.dict(os.environ, BOARD_CHECK_ONLY="1"):
            self.assertNotContains(
                self.client.get("/maintenance/"), "Back up and install"
            )
            self.client.post(
                "/maintenance/",
                {
                    "action": "install",
                    "password": "test-only",
                    **releases.status(self.data),
                },
            )
            self.assertFalse((self.data / "maintenance-request").exists())
        self.client.force_login(User.objects.create_user("staff", is_staff=True))
        self.assertEqual(
            self.client.post("/maintenance/", {"action": "check"}).status_code, 403
        )
        self.fake.assert_called_once()

    def test_upload_and_reauthenticate(self):
        raw = self.header + b"\narchive"
        self.client.post(
            "/maintenance/",
            {"action": "upload", "update": SimpleUploadedFile(releases.BUNDLE, raw)},
        )
        self.assertContains(self.client.get("/maintenance/"), "Uploaded package")
        payload = dict(
            action="install",
            source="upload",
            **releases.verify(self.header),
        )
        pending = self.data / "maintenance-request"
        self.client.post("/maintenance/", payload)
        self.assertFalse(pending.exists())
        self.client.post("/maintenance/", dict(payload, password="test-only"))
        self.assertTrue(ops.read(pending)["offline"])
        self.fake.assert_not_called()
