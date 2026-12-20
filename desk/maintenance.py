"""Private snapshots and signed version staging. Also used by the process supervisor."""

import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TAG = re.compile(r"v(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})")


def version(tag):
    match = TAG.fullmatch(tag)
    if not match:
        raise ValueError("Expected vMAJOR.MINOR.PATCH")
    return tuple(map(int, match.groups()))


def repository():
    slug = os.getenv("BOARD_REPOSITORY", "")
    if not re.fullmatch(r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_-][a-zA-Z0-9._-]*", slug):
        return ""
    return "https://github.com/" + slug + ".git"


def read(path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text())


def atomic(path, content):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        json.dump(content, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def snapshot(data, target):
    source = data / "desk.sqlite3"
    if not source.is_file() or target.exists():
        raise ValueError("Check source and destination")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / "snapshot"
        stage.mkdir(mode=0o700)
        with (
            closing(sqlite3.connect(source)) as live,
            closing(sqlite3.connect(stage / "desk.sqlite3")) as snap,
        ):
            live.backup(snap)
            snap.execute("DELETE FROM django_session")
            snap.commit()
            if snap.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError("Backup validation failed")
        shutil.copy2(data / "secret", stage)
        stage.rename(target)


def backup_dir(data):
    root = data / "backups"
    root.mkdir(mode=0o700, exist_ok=True)
    return root


def daily(data, now=None):
    root = backup_dir(data)
    with closing(sqlite3.connect(data / "desk.sqlite3")) as db:
        row = db.execute("SELECT zone FROM desk_business WHERE id=1").fetchone()
    if not row:
        return
    local = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo(row[0]))
    if local.hour < 3:
        return
    target = root / ("daily-" + local.date().isoformat())
    if not target.exists():
        snapshot(data, target)
    for old in sorted(root.glob("daily-????-??-??"))[:-14]:
        if (
            re.fullmatch(r"daily-\d{4}-\d\d-\d\d", old.name)
            and old.is_dir()
            and not old.is_symlink()
        ):
            shutil.rmtree(old)


def git(folder, *args, timeout=45):
    return subprocess.run(
        [
            "git",
            "-c",
            "credential.helper=",
            "-c",
            "http.followRedirects=false",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        cwd=folder,
        timeout=timeout,
        env={
            **os.environ,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        },
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def latest():
    url = repository()
    if not url:
        raise ValueError("No repository configured")
    lines = git(None, "ls-remote", "--tags", "--refs", url, "refs/tags/v*", timeout=12)
    tags = [line.split("/")[-1] for line in lines.splitlines()]
    return max((t for t in tags if TAG.fullmatch(t)), key=version, default="")


def stage_release(root, data, url, tag):
    """Fetch only a fixed repository and check the signed, annotated tag before checkout."""
    version(tag)
    signers = data / "release-signers"
    if not signers.is_file():
        raise ValueError("No trusted signer")
    releases = data / "releases"
    releases.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=releases) as tmp:
        work = Path(tmp)
        git(work, "init", "-q")
        ref = "refs/tags/" + tag
        git(work, "fetch", "--no-tags", "--depth=1", url, ref + ":" + ref, timeout=120)
        git(
            work,
            "-c",
            "gpg.format=ssh",
            "-c",
            "gpg.ssh.allowedSignersFile=" + str(signers),
            "-c",
            "gpg.minTrustLevel=fully",
            "verify-tag",
            ref,
        )
        metadata = git(work, "cat-file", "tag", ref)
        if (
            metadata.splitlines()[2] != "tag " + tag
            or "-----BEGIN SSH SIGNATURE-----" not in metadata
        ):
            raise ValueError("Unexpected signed tag")
        git(work, "checkout", "--detach", "-q", ref)
        shutil.rmtree(work / ".git")
        if any(x.is_symlink() for x in work.rglob("*")):
            raise ValueError("Unexpected symbolic link")
        if (work / "VERSION").read_text().strip() != tag[1:]:
            raise ValueError("Mismatched version")
        if (work / "requirements.txt").read_bytes() != (
            root / "requirements.txt"
        ).read_bytes():
            raise ValueError("Dependency changes require a managed environment upgrade")
        dest = releases / (tag + "-" + uuid.uuid4().hex[:10])
        work.rename(dest)
        return dest


def queue(data, request):
    path = data / "maintenance-request"
    if path.exists() or (data / "maintenance-busy").exists():
        raise ValueError("A job is already pending")
    tmp = data / ("request-" + uuid.uuid4().hex)
    atomic(tmp, request)
    try:
        os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def timestamp():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
