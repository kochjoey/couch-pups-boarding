import os
import tempfile
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils import timezone

from . import maintenance as ops
from . import releases
from .access import consume, limited


def installed_version():
    return "v" + (settings.BASE / "VERSION").read_text().strip()


def update_notice():
    if not ops.repository():
        return ""
    return releases.available(releases.status(settings.DATA), installed_version())


def maintenance(r):
    data = settings.DATA
    managed = os.getenv("BOARD_MANAGED") == "1"
    updater = managed and os.getenv("BOARD_UPDATER") == "1"
    preview = os.getenv("BOARD_CHECK_ONLY") == "1"
    repo = ops.repository()
    installed = installed_version()
    previous = ops.read(data / "release-state", {}).get("previous")
    state = releases.status(data)
    upload = r.session.get("uploaded", {})
    if not (data / "uploaded.cpupdate").is_file() or not releases.available(
        upload, installed
    ):
        upload = {}
    available = releases.available(state, installed)
    if r.method == "POST":
        action = r.POST.get("action")
        try:
            if action == "check":
                result = releases.check(data, manual=True)
                if not result:
                    raise ValueError("No update source configured.")
                if not result.get("error"):
                    newest = releases.available(result, installed)
                    messages.info(
                        r, f"{newest} is available." if newest else "You’re up to date."
                    )
            elif updater and repo and action in ("pause", "resume"):
                if action == "pause":
                    (data / "updates-paused").touch(mode=0o600)
                else:
                    (data / "updates-paused").unlink(missing_ok=True)
                    releases.check(data)
            elif managed and action == "backup":
                ops.queue(data, {"action": action})
            elif action == "upload" and updater and not preview:
                file = r.FILES.get("update")
                if not file or file.size > releases.LIMIT:
                    raise ValueError("Choose a signed .cpupdate file up to 8 MB.")
                raw = file.read()
                release, _ = releases.inspect_bundle(raw, installed)
                with tempfile.NamedTemporaryFile(dir=data, delete=False) as tmp:
                    tmp.write(raw)
                os.replace(tmp.name, data / "uploaded.cpupdate")
                r.session["uploaded"] = release
                messages.info(
                    r,
                    "Verified the uploaded package. Review the version before installing.",
                )
            elif managed and not preview and action in ("install", "rollback"):
                if (
                    limited(r, "security")
                    or not r.user.check_password(r.POST.get("password", ""))
                    or not consume(r.user, r.POST.get("code", "").strip())
                ):
                    raise ValueError(
                        "Check your password and use a fresh authenticator code if enabled."
                    )
                if action == "install":
                    offline = r.POST.get("source") == "upload"
                    release = upload if offline else state
                    tag = releases.available(release, installed)
                    if (
                        not updater
                        or not tag
                        or tag != r.POST.get("tag")
                        or release["digest"] != r.POST.get("digest")
                        or (not offline and (not repo or state.get("error")))
                    ):
                        raise ValueError("Check the release again before installing.")
                    ops.queue(
                        data,
                        {
                            "action": action,
                            "tag": tag,
                            "digest": release["digest"],
                            "offline": offline,
                        },
                    )
                elif previous and r.POST.get("restore") == "yes":
                    ops.queue(data, {"action": action, "restore": True})
                else:
                    raise ValueError("Confirm restoring the pre-update data.")
            else:
                raise ValueError("This action is unavailable on this installation.")
        except OSError:
            messages.error(r, "Operation unavailable. Check server configuration.")
        except ValueError as exc:
            messages.error(r, str(exc))
        return redirect("/maintenance/")
    backups = sorted(
        (x for x in (data / "backups").glob("*") if (x / "desk.sqlite3").is_file()),
        key=lambda x: x.stat().st_mtime,
        reverse=True,
    )

    def local(stamp):
        if stamp:
            return timezone.datetime.fromtimestamp(
                stamp, timezone.get_current_timezone()
            )

    return render(
        r,
        "maintenance.html",
        dict(
            title="Backups & updates",
            active="settings",
            installed=installed,
            managed=managed,
            updater=updater,
            preview=preview,
            repo=repo.removesuffix(".git"),
            previous="v" + (Path(previous) / "VERSION").read_text().strip()
            if previous
            else "",
            available=available,
            release=state,
            upload=upload,
            checked=local(state.get("checked")),
            attempted=local(state.get("attempt")),
            paused=(data / "updates-paused").exists(),
            pending=any(
                (data / x).exists() for x in ["maintenance-request", "maintenance-busy"]
            ),
            status=ops.read(data / "maintenance-status", {}),
            backups=[
                (x.name, local(x.stat().st_mtime), (x / "desk.sqlite3").stat().st_size)
                for x in backups[:12]
            ],
        ),
    )
