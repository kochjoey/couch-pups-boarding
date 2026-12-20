import base64
import hashlib
import io
import ipaddress
import os
import secrets
import shlex
import time
from datetime import timedelta
from zoneinfo import ZoneInfo

import pyotp
import qrcode
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.forms import PasswordChangeForm, UserCreationForm
from django.contrib.auth.models import User
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Attempt, Business, Factor


class Gate:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, r):
        r.get_host()
        if (
            settings.LAN
            and ipaddress.ip_address(r.META["REMOTE_ADDR"]) not in settings.LAN
        ):
            return HttpResponse("Local network only", status=403)
        if int(r.META.get("CONTENT_LENGTH") or 0) > 10 * 1024 * 1024:
            return HttpResponse("Upload too large", status=413)
        r.biz = Business.objects.filter(pk=1).first() or Business(pk=1)
        with timezone.override(ZoneInfo(r.biz.zone)):
            public = r.path in ("/login/", "/setup/") or r.path.startswith(
                ("/intake/", "/join/")
            )
            if not public and not r.user.is_authenticated:
                response = redirect("/login/")
            else:
                r.can_manage = r.user.is_staff or r.user.is_superuser
                response = self.get_response(r)
        response["Cache-Control"] = "private, no-store"
        response["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        response["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        return response

    def process_view(self, r, view, args, kwargs):
        from . import operations as op
        from . import team
        from . import views as v
        from .notifications import notifications

        # Keep the same permission checks and views for standalone and modal records.
        r.record_dialog = r.headers.get("X-Record-Dialog") == "1" and view in {
            v.stay,
            v.care,
            v.dog,
            v.meeting,
            v.meeting_completion,
            v.transition,
            v.edit,
            v.remove,
            op.record,
        }
        if view in {signin, setup, v.intake, team.join} or r.user.is_superuser:
            return
        if r.user.is_authenticated:
            if view in {
                signout,
                security,
                notifications,
                v.appearance,
                v.home,
                v.customize,
                v.care,
                v.tick,
                op.dose,
                v.schedule,
                v.directory,
                v.dog,
                v.photo,
                v.owner,
                v.stay,
                v.transition,
                v.meeting_completion,
                v.meeting,
                op.health,
            }:
                return
            if r.can_manage:
                if view in {
                    v.booking_dogs,
                    v.booking_vaccines,
                    v.dog_owners,
                    v.create_dog_owner,
                    v.invites,
                    op.record,
                }:
                    return
                if view in {v.edit, v.remove} and kwargs.get("kind") in {
                    "dog",
                    "owner",
                    "meet",
                    "stay",
                }:
                    return
        return HttpResponse("You do not have access to this page.", status=403)


def limited(r, scope):
    ip = r.META.get("REMOTE_ADDR", "")
    if settings.PUBLIC_URL.startswith("https:"):
        ip = r.headers.get("X-Real-IP", ip)
    key = hashlib.sha256(f"{scope}:{ip}".encode()).hexdigest()
    with transaction.atomic():
        Attempt.objects.filter(at__lt=timezone.now() - timedelta(minutes=10)).delete()
        if Attempt.objects.filter(key=key).count() >= 10:
            return True
        Attempt.objects.create(key=key)
    return False


def consume(user, code):
    with transaction.atomic():
        factor = Factor.objects.filter(user=user).first()
        if not factor:
            return True
        counter = int(time.time()) // 30
        if counter <= factor.last or not pyotp.TOTP(factor.secret).verify(code):
            return False
        factor.last = counter
        factor.save()
        return True


def signin(r):
    if r.user.is_authenticated:
        return redirect("/")
    if not User.objects.exists():
        return redirect("/setup/")
    error = ""
    if r.method == "POST":
        if limited(r, "login"):
            error = "Too many attempts. Try again in 10 minutes."
        else:
            user = authenticate(
                r,
                username=r.POST.get("username", "").strip()[:150],
                password=r.POST.get("password", ""),
            )
            if user and consume(user, r.POST.get("code", "").strip()):
                login(r, user)
                return redirect("/")
            error = (
                "Check your credentials and use a fresh code if two-factor is enabled."
            )
    return render(r, "login.html", {"error": error})


def setup(r):
    if User.objects.exists():
        return redirect("/login/")
    key = settings.DATA / "setup-code"
    form = UserCreationForm(r.POST or None)
    form.fields["username"].widget.attrs.pop("autofocus", None)
    form.fields["username"].help_text = ""
    form.fields["password2"].help_text = ""
    from .forms import SettingsForm

    zones = SettingsForm.base_fields["zone"].choices
    if r.method == "POST":
        if limited(r, "setup"):
            return HttpResponse("Try again in ten minutes.", status=429)
        with transaction.atomic():
            if User.objects.exists():
                return redirect("/login/")
            if not key.exists() or not secrets.compare_digest(
                key.read_bytes().strip(), r.POST.get("token", "").strip().encode()
            ):
                form.add_error(None, "Enter the setup code stored on the server.")
            elif r.POST.get("zone") not in dict(zones):
                form.add_error(None, "Select a time zone.")
            elif form.is_valid():
                account = form.save(commit=False)
                account.is_staff = account.is_superuser = True
                account.save()
                r.biz.zone = r.POST["zone"]
                r.biz.save()
                transaction.on_commit(lambda: key.unlink(missing_ok=True))
                login(r, account)
                return redirect("/welcome/1/")
    platform = os.getenv("BOARD_PLATFORM", "").lower()
    docker = platform == "docker"
    command = (
        "docker exec couch-pups cat /data/setup-code"
        if docker
        else "cat " + shlex.quote(str(key))
    )
    return render(
        r,
        "setup.html",
        {
            "form": form,
            "zones": zones,
            "detect": r.biz._state.adding,
            "command": command,
            "docker": docker,
            "proxmox": platform == "proxmox",
        },
    )


@require_POST
def signout(r):
    logout(r)
    return redirect("/login/")


def security(r):
    guided = r.user.is_superuser and r.GET.get("welcome") == "1"
    enabled = Factor.objects.filter(user=r.user).exists()
    password = PasswordChangeForm(
        r.user, r.POST if r.POST.get("action") == "password" else None
    )
    password.fields["new_password2"].help_text = ""
    qr = secret = None
    if not enabled:
        secret = r.session.setdefault("enroll", pyotp.random_base32())
        buf = io.BytesIO()
        qrcode.make(
            pyotp.TOTP(secret).provisioning_uri(
                name=r.user.username, issuer_name="Couch Pups Boarding"
            )
        ).save(buf, format="PNG")
        qr = base64.b64encode(buf.getvalue()).decode()
    if r.method == "POST":
        code = r.POST.get("code", "").strip()
        if limited(r, "security"):
            return HttpResponse("Try again in ten minutes.", status=429)
        if r.POST.get("action") == "password":
            if password.is_valid():
                password.save()
                update_session_auth_hash(r, r.user)
                messages.success(r, "Password updated.")
                return redirect("/security/")
        elif not r.user.check_password(r.POST.get("password", "")):
            messages.error(r, "Check your password.")
        elif enabled and r.POST.get("action") == "disable" and consume(r.user, code):
            Factor.objects.filter(user=r.user).delete()
            messages.success(r, "Two-factor authentication disabled.")
            return redirect("/security/")
        elif (
            not enabled
            and r.POST.get("action") == "enable"
            and pyotp.TOTP(secret).verify(code)
        ):
            Factor.objects.get_or_create(
                user=r.user, defaults=dict(secret=secret, last=int(time.time()) // 30)
            )
            del r.session["enroll"]
            messages.success(
                r, "Two-factor authentication enabled. Use the next code to sign in."
            )
            return redirect("/welcome/6/" if guided else "/security/")
        else:
            messages.error(r, "Use a fresh code from your authenticator.")
    return render(
        r,
        "security.html",
        dict(
            title="Account security",
            active="settings",
            guided=guided,
            enabled=enabled,
            qr=qr,
            secret=secret,
            form=password,
        ),
    )
