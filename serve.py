"""Stable supervisor. A release changes the worker directory, never this running process."""

import fcntl
import os
import signal
import sqlite3
import subprocess
import sys
import time
import traceback
from contextlib import closing
from pathlib import Path

from desk import maintenance as ops
from desk import releases

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("BOARD_DATA", ROOT / ".data")).resolve()
STATE = DATA / "release-state"
JOURNAL = DATA / "release-recovery"
BUSY = DATA / "maintenance-busy"
REQUEST = DATA / "maintenance-request"
stop = False
child = None


def current():
    return ops.read(STATE, {"app": str(ROOT)})


def report(message):
    ops.atomic(
        DATA / "maintenance-status", {"message": message, "time": ops.timestamp()[:15]}
    )


def control(app, *args):
    subprocess.run(
        [sys.executable, "manage.py", *args], cwd=app, check=True, timeout=180
    )


def launch():
    global child
    app = Path(current()["app"])
    bind = os.getenv("BOARD_BIND", "127.0.0.1:8787")
    child = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "gunicorn",
            "--bind",
            bind,
            "--workers",
            "2",
            "--no-control-socket",
            "--timeout",
            "45",
            "desk.wsgi",
        ],
        cwd=app,
    )


def halt():
    global child
    if child and child.poll() is None:
        child.terminate()
        child.wait(timeout=50)
    child = None


def restore(folder):
    # All workers must be stopped. The instance secret stays unchanged.
    with (
        closing(sqlite3.connect(folder / "desk.sqlite3")) as snap,
        closing(sqlite3.connect(DATA / "desk.sqlite3")) as live,
    ):
        if not snap.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='desk_business'"
        ).fetchone() or snap.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise RuntimeError("Bad snapshot")
        snap.backup(live)


def recover():
    journal = ops.read(JOURNAL)
    if journal:
        restore(Path(journal["backup"]))
        ops.atomic(STATE, journal["old"])
        JOURNAL.unlink()
        report("Recovered the previous version and database.")


def switch(job):
    old = current()
    if job["action"] == "rollback":
        target = Path(old["previous"])
        if not job.get("restore"):
            raise ValueError("Snapshot restore was not confirmed")
    else:
        target = Path(job["target"])
    halt()
    backup = ops.backup_dir(DATA) / ("before-" + ops.timestamp())
    try:
        ops.snapshot(DATA, backup)
        ops.atomic(JOURNAL, {"old": old, "backup": str(backup)})
        if job["action"] == "rollback":
            restore(Path(old["backup"]))
        control(target, "migrate", "--noinput")
        control(target, "check")
        control(
            target,
            "shell",
            "-c",
            """from django.test import Client
from django.conf import settings
from django.template.loader import get_template
for name in ("home","setup","login","settings","maintenance"):get_template(name+".html")
response=Client().get("/login/",secure=True,HTTP_HOST=settings.ALLOWED_HOSTS[0],REMOTE_ADDR=settings.ALLOWED_HOSTS[0] if settings.LAN else "127.0.0.1")
assert response.status_code in (200,302)""",
        )
        ops.atomic(
            STATE, {"app": str(target), "previous": old["app"], "backup": str(backup)}
        )
        launch()
        time.sleep(3)
        if child.poll() is not None:
            raise RuntimeError("Worker startup failed")
        JOURNAL.unlink()
    except Exception:
        halt()
        recover()
        launch()
        raise


def perform(job):
    action = job["action"]
    if action == "backup":
        ops.snapshot(DATA, ops.backup_dir(DATA) / ("manual-" + ops.timestamp()))
        report("Backup verified.")
        return
    if os.getenv("BOARD_CHECK_ONLY") == "1":
        raise ValueError("This server only checks for updates")
    if action == "install":
        tag = job["tag"]
        installed = "v" + (Path(current()["app"]) / "VERSION").read_text().strip()
        if ops.version(tag) <= ops.version(installed):
            raise ValueError("Invalid update")
        job["target"] = str(releases.stage(ROOT, DATA, job, installed))
    elif action != "rollback":
        raise ValueError("Unknown action")
    switch(job)
    if job.get("offline"):
        (DATA / "uploaded.cpupdate").unlink(missing_ok=True)
    report(
        "Version changed. The prior installation and a verified snapshot were retained."
    )


def stopping(*_):
    global stop
    stop = True


def main():
    os.umask(0o077)
    DATA.mkdir(mode=0o700, exist_ok=True)
    os.environ.update(BOARD_DATA=str(DATA), BOARD_MANAGED="1")
    os.environ["BOARD_UPDATER"] = "1"
    lock = (DATA / "runner.lock").open("w")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    signal.signal(signal.SIGTERM, stopping)
    signal.signal(signal.SIGINT, stopping)
    recover()
    BUSY.unlink(missing_ok=True)
    launch()
    next_backup = 0
    try:
        while not stop:
            if child.poll() is not None:
                raise RuntimeError("Gunicorn exited")
            if (DATA / "reload-workers").exists():
                (DATA / "reload-workers").unlink()
                child.send_signal(signal.SIGHUP)
            if REQUEST.exists():
                REQUEST.rename(BUSY)
                try:
                    perform(ops.read(BUSY))
                except releases.UpdateError as exc:
                    report(str(exc))
                except Exception:
                    traceback.print_exc()
                    report(
                        "Maintenance did not finish. Check the server log and active version."
                    )
                    if JOURNAL.exists():
                        raise
                finally:
                    BUSY.unlink(missing_ok=True)
            if time.monotonic() >= next_backup:
                try:
                    ops.daily(DATA)
                except Exception:
                    traceback.print_exc()
                    report("Daily backup failed. Check disk space and the server log.")
                try:
                    releases.check(DATA)
                except Exception:
                    traceback.print_exc()
                next_backup = time.monotonic() + 900
            time.sleep(1)
    finally:
        halt()


if __name__ == "__main__":
    main()
