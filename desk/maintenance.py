"""Private snapshots and maintenance jobs. Also used by the process supervisor."""

import json
import os
import re
import shutil
import sqlite3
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
