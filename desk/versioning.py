import os
from pathlib import Path
from subprocess import SubprocessError

from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils import timezone

from . import maintenance as ops
from .access import consume, limited


def maintenance(r):
    data = settings.DATA
    managed = os.getenv("BOARD_MANAGED") == "1"
    signed = (data / "release-signers").is_file()
    repo = ops.repository()
    installed = "v" + (settings.BASE / "VERSION").read_text().strip()
    state = ops.read(data / "release-state", {})
    previous = state.get("previous")
    available = r.session.get("release", "")
    if r.method == "POST":
        action = r.POST.get("action")
        try:
            if action == "check":
                newest = ops.latest()
                r.session["release"] = newest
                if not newest:
                    messages.info(r, "No versioned release tags published.")
                elif ops.version(newest) <= ops.version(installed):
                    messages.info(r, "No newer version available.")
                else:
                    messages.info(
                        r,
                        f"{newest} is available. Review the release before installing.",
                    )
            elif managed and action == "backup":
                ops.queue(data, {"action": action})
            elif managed and action in ("install", "rollback"):
                if (
                    limited(r, "security")
                    or not r.user.check_password(r.POST.get("password", ""))
                    or not consume(r.user, r.POST.get("code", "").strip())
                ):
                    raise ValueError(
                        "Check your password and use a fresh authenticator code if enabled."
                    )
                if action == "install":
                    if (
                        not signed
                        or not available
                        or available != r.POST.get("tag")
                        or ops.version(available) <= ops.version(installed)
                    ):
                        raise ValueError(
                            "Check for a newer release and configure a trusted signer first."
                        )
                    ops.queue(data, {"action": action, "tag": available})
                elif previous and r.POST.get("restore") == "yes":
                    ops.queue(data, {"action": action, "restore": True})
                else:
                    raise ValueError("Confirm restoring the pre-update data.")
        except (OSError, SubprocessError):
            messages.error(
                r, "Operation unavailable. Check server connectivity and configuration."
            )
        except ValueError as exc:
            messages.error(r, str(exc))
        return redirect("/maintenance/")
    backups = sorted(
        (x for x in (data / "backups").glob("*") if (x / "desk.sqlite3").is_file()),
        key=lambda x: x.stat().st_mtime,
        reverse=True,
    )
    return render(
        r,
        "maintenance.html",
        dict(
            title="Backups & updates",
            active="settings",
            installed=installed,
            managed=managed,
            signed=signed,
            repo=repo.removesuffix(".git"),
            previous=(
                "v" + (Path(previous) / "VERSION").read_text().strip()
                if previous
                else ""
            ),
            available=available
            if available and ops.version(available) > ops.version(installed)
            else "",
            pending=any(
                (data / x).exists() for x in ["maintenance-request", "maintenance-busy"]
            ),
            status=ops.read(data / "maintenance-status", {}),
            backups=[
                (
                    x.name,
                    timezone.datetime.fromtimestamp(
                        x.stat().st_mtime, timezone.get_current_timezone()
                    ),
                    (x / "desk.sqlite3").stat().st_size,
                )
                for x in backups[:12]
            ],
        ),
    )
