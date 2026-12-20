"""Signed application downloads. The running supervisor supplies the trust anchor."""

import fcntl
import hashlib
import http.client
import io
import json
import re
import stat
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

from . import maintenance as ops

PRODUCT = "couch-pups-boarding"
LIMIT = 8 * 1024 * 1024
METADATA_LIMIT = 64 * 1024
BUNDLE = PRODUCT + ".cpupdate"
DAY = 86400


class UpdateError(ValueError):
    pass


# The immutable signer only signs a version and digest manually approved by
# the owner. Changing the trust policy requires a host-side upgrade.
SIGNER_REVISION = "73cd6395b10dcd89d0d9e91123da9439536deda0"
REPOSITORY = "https://github.com/kochjoey/couch-pups-boarding"


def fetch(name, limit):
    repo = ops.repository()
    if not repo or name not in ("update.json", BUNDLE):
        raise UpdateError("No update source configured.")
    slug = repo.removeprefix("https://github.com/").removesuffix(".git")
    conn = http.client.HTTPSConnection("raw.githubusercontent.com", timeout=12)
    try:
        conn.request(
            "GET", f"/{slug}/main/downloads/{name}", headers={"User-Agent": PRODUCT}
        )
        response = conn.getresponse()
        if response.status == 404:
            raise UpdateError("No published update found. Try again later.")
        if response.status != 200:
            raise UpdateError("GitHub did not return the update. Try again later.")
        content = response.read(limit + 1)
        if not content or len(content) > limit:
            raise UpdateError("Unexpected update size.")
        return content
    except (OSError, http.client.HTTPException):
        raise UpdateError(
            "Could not reach GitHub. Check your connection and try again."
        ) from None
    finally:
        conn.close()


def message(tag, digest):
    return f"{PRODUCT} {tag} {digest}\n".encode("ascii")


def verifier():
    # Use the trust roots shipped in the pinned dependency. The system user
    # may have no writable home directory or access to the internet.
    from importlib.resources import files

    from sigstore.models import TrustedRoot
    from sigstore.verify import Verifier

    root = files("sigstore").joinpath(
        "_store", "https%3A%2F%2Ftuf-repo-cdn.sigstore.dev", "trusted_root.json"
    )
    return Verifier(trusted_root=TrustedRoot.from_file(str(root)))


def verify_proof(payload, signature):
    from sigstore.models import Bundle
    from sigstore.verify import policy

    identity = f"{REPOSITORY}/.github/workflows/sign.yml@{SIGNER_REVISION}"
    expected = policy.AllOf(
        [
            policy.Identity(
                identity=identity, issuer="https://token.actions.githubusercontent.com"
            ),
            policy.OIDCBuildSignerDigest(SIGNER_REVISION),
            policy.OIDCSourceRepositoryIdentifier("1503777359"),
            policy.OIDCSourceRepositoryOwnerIdentifier("143845177"),
            policy.OIDCSourceRepositoryRef("refs/heads/main"),
            policy.OIDCBuildTrigger("workflow_dispatch"),
            policy.OIDCRunnerEnvironment("github-hosted"),
        ]
    )
    proof = Bundle.from_json(signature)
    verifier().verify_artifact(payload, proof, expected)


def verify(raw):
    try:
        if len(raw) > METADATA_LIMIT:
            raise ValueError
        doc = json.loads(raw)
        tag, digest, signature = doc["version"], doc["sha256"], doc["signature"]
        ops.version(tag)
        if not re.fullmatch("[0-9a-f]{64}", digest) or not isinstance(signature, str):
            raise ValueError
        payload = message(tag, digest)
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        raise UpdateError("Invalid update information.") from None
    try:
        verify_proof(payload, signature)
    except Exception as exc:
        # Do not display remote data or verifier internals to users.
        raise UpdateError(
            "Could not verify the GitHub release signature. Installation blocked."
        ) from exc
    return {"tag": tag, "digest": digest}


def inspect_bundle(raw, installed):
    header, sep, archive = raw.partition(b"\n")
    if not sep or not archive or len(raw) > LIMIT:
        raise UpdateError("Choose a signed Boarding .cpupdate file.")
    release = verify(header)
    if hashlib.sha256(archive).hexdigest() != release["digest"]:
        raise UpdateError("Update contents do not match the signature.")
    if ops.version(release["tag"]) <= ops.version(installed):
        raise UpdateError("Only newer versions can be installed.")
    return release, archive


def allowed(path):
    return path in {
        "VERSION",
        "serve.py",
        "manage.py",
        "requirements.txt",
        "static/DM-Sans-LICENSE.txt",
        "static/Lucide-LICENSE.txt",
    } or bool(
        re.fullmatch(
            r"desk/(?:[a-zA-Z0-9_]+/)*[a-zA-Z0-9_]+\.py|templates/[\w-]+\.html|static/[\w-]+\.(?:js|css|woff2|svg)",
            path,
        )
    )


def extract(archive, target, tag, root):
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as package:
            files = package.infolist()
            if len(files) > 2000 or sum(f.file_size for f in files) > 32 * 1024 * 1024:
                raise UpdateError("Update exceeds the unpacked size limit.")
            for f in files:
                if not allowed(f.filename) or stat.S_ISLNK(f.external_attr >> 16):
                    raise UpdateError("Unexpected path in update.")
                dest = target / f.filename
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("xb") as stream:
                    stream.write(package.read(f))
        if (target / "VERSION").read_text().strip() != tag[1:]:
            raise UpdateError("Update version mismatch.")
        for name in ("serve.py", "requirements.txt"):
            if (target / name).read_bytes() != (root / name).read_bytes():
                raise UpdateError(
                    "This version needs a host upgrade. The running app was left unchanged."
                )
        for name in (
            "manage.py",
            "desk/wsgi.py",
            "desk/settings.py",
            "templates/login.html",
        ):
            if not (target / name).is_file():
                raise UpdateError("Incomplete application package.")
    except (zipfile.BadZipFile, FileNotFoundError, FileExistsError, UnicodeError):
        raise UpdateError("Invalid application package.") from None


def stage(root, data, job, installed):
    if job.get("offline"):
        raw = (data / "uploaded.cpupdate").read_bytes()
    else:
        raw = fetch(BUNDLE, LIMIT)
    release, archive = inspect_bundle(raw, installed)
    if release["tag"] != job["tag"] or release["digest"] != job["digest"]:
        raise UpdateError("The release changed. Check the version again.")
    folder = data / "releases"
    folder.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        target = Path(tmp) / "app"
        target.mkdir(mode=0o700)
        extract(archive, target, release["tag"], root)
        dest = folder / (release["tag"] + "-" + uuid.uuid4().hex[:10])
        target.rename(dest)
    return dest


def status(data):
    state = ops.read(data / "update-check", {})
    if state.get("repository") != ops.repository():
        return {}
    return state


def available(state, installed):
    tag = state.get("tag")
    return (
        tag
        if tag and not state.get("error") and ops.version(tag) > ops.version(installed)
        else ""
    )


def check(data, *, manual=False, now=None):
    if not ops.repository() or (not manual and (data / "updates-paused").exists()):
        return {}
    with (data / "update-check.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if manual:
                raise UpdateError("A check is already running.")
            return {}
        now = int(time.time() if now is None else now)
        state = status(data)
        delay = 3600 if state.get("error") else DAY
        if not manual and "attempt" in state and 0 <= now - state["attempt"] < delay:
            return state
        state.update(repository=ops.repository(), attempt=now)
        try:
            result = verify(fetch("update.json", METADATA_LIMIT))
        except UpdateError as exc:
            state["error"] = str(exc)
        else:
            state.update(result, checked=now, error="")
        ops.atomic(data / "update-check", state)
        return state
