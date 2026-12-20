import hashlib
from dataclasses import dataclass
from datetime import date

from django.db import transaction
from django.db.models import Prefetch, Q, prefetch_related_objects
from django.http import HttpResponseBadRequest, JsonResponse
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from . import operations
from .models import Dog, Entry, NotificationState, OwnerCredit, Stay
from .versioning import update_notice

PAGE_SIZE = 25


@dataclass
class Notice:
    key: str
    kind: str
    title: str
    day: date
    stay: Stay | None = None
    detail: str = ""
    state: str = "unread"


def unpaid_checkouts():
    rows = (
        Stay.objects.filter(status="Completed")
        .only("status", "total", "end", "service")
        .prefetch_related(
            Prefetch("entries", queryset=Entry.objects.only("stay", "kind", "amount")),
            Prefetch("credits", queryset=OwnerCredit.objects.only("stay", "amount")),
        )
        .order_by("end", "pk")
    )
    unpaid = []
    for stay in rows:
        if (balance := stay.balance) > 0:
            stay.remaining = balance
            unpaid.append(stay)
    return unpaid


def inbox(request, today, checked_in=None):
    notices = []
    if request.user.is_superuser and (tag := update_notice()):
        notices.append(
            Notice(
                f"release:{tag}",
                "release",
                f"App update available · {tag}",
                today,
                detail="Review in Backups & updates",
            )
        )
    limit = request.biz.capacity
    if limit:
        if checked_in is None:
            checked_in = (
                Dog.objects.filter(stays__status="Checked in").distinct().count()
            )
        peak = max(checked_in, operations.peaks(today, today)[today])
        if peak > limit:
            notices.append(
                Notice(
                    f"capacity:{today}:{limit}:{peak}",
                    "capacity",
                    "Over capacity today",
                    today,
                    detail=f"Peak of {peak} dogs · Limit {limit}",
                )
            )
    missed = Stay.objects.filter(
        Q(status="Booked", start__lt=today) | Q(status="Checked in", end__lt=today)
    ).only("status", "start", "end", "arrival", "departure")
    confirmations = []
    for stay in missed:
        arrival = stay.status == "Booked"
        kind = "arrival" if arrival else "departure"
        day = stay.start if arrival else stay.end
        at = stay.arrival if arrival else stay.departure
        confirmations.append(
            Notice(f"{kind}:{stay.pk}:{day}:{at}", kind, f"Confirm {kind}", day, stay)
        )
    notices.extend(sorted(confirmations, key=lambda n: (n.day, n.stay.pk)))

    # Apply finance permissions before computing balances or accepting any action.
    unpaid = unpaid_checkouts() if request.user.is_superuser else []
    for stay in unpaid:
        notices.append(
            Notice(
                f"payment:{stay.pk}:{stay.end}:{stay.remaining:.2f}",
                "payment",
                "Payment overdue",
                stay.end,
                stay,
            )
        )
    states = dict(
        NotificationState.objects.filter(user=request.user).values_list(
            "key", "cleared"
        )
    )
    for item in notices:
        if item.key in states:
            item.state = "cleared" if states[item.key] else "read"
    return notices, unpaid


def snapshot(items):
    # Changing read status does not invalidate pagination. Changing membership does.
    return hashlib.sha256("\n".join(n.key for n in items).encode()).hexdigest()


def summarize(notices, *, schedule=False, extra=(), offset=0):
    active = [n for n in notices if n.state != "cleared"]
    page = active[offset : offset + PAGE_SIZE]
    confirmations = [n for n in active if n.kind in ("arrival", "departure")]
    # Load photos and names just for this batch and any visible dashboard widgets.
    stays = {stay.pk: stay for stay in extra}
    for item in page + (confirmations if schedule else []):
        if item.stay:
            stays[item.stay.pk] = item.stay
    prefetch_related_objects(list(stays.values()), "dogs__owner")
    return {
        "items": page,
        "total": len(active),
        "snapshot": snapshot(active),
        "unread": sum(n.state == "unread" for n in active),
        "confirmations": confirmations,
    }


@transaction.atomic
def change(user, notices, action, keys):
    # Only touch this user's authorized reminders from the submitted snapshot.
    selected = [n for n in notices if n.key in keys]
    if not selected or action not in {"read", "clear", "delete-all"}:
        return False
    if action == "clear" and len(keys) != 1:
        return False
    if action == "read":
        # A delayed visibility update must never undo a deletion in another tab.
        NotificationState.objects.bulk_create(
            [
                NotificationState(user=user, key=n.key)
                for n in selected
                if n.state == "unread"
            ],
            ignore_conflicts=True,
        )
        for item in selected:
            if item.state == "unread":
                item.state = "read"
    else:
        NotificationState.objects.bulk_create(
            [NotificationState(user=user, key=n.key, cleared=True) for n in selected],
            update_conflicts=True,
            unique_fields=["user", "key"],
            update_fields=["cleared"],
        )
        for item in selected:
            item.state = "cleared"
    return True


@require_http_methods(["GET", "POST"])
def notifications(request):
    notices, _ = inbox(request, timezone.localdate())
    previous = request.GET.get("snapshot")
    active = [n for n in notices if n.state != "cleared"]
    current = snapshot(active)
    offset = 0
    conflict = False
    removed = None
    if request.method == "POST":
        action = request.POST.get("action")
        keys = set(request.POST.getlist("key"))
        if action == "delete-all" and previous:
            # Cover unloaded pages too. Never delete reminders that arrived since opening.
            conflict = previous != current
            keys = {n.key for n in active}
        if not conflict and not change(request.user, notices, action, keys):
            return HttpResponseBadRequest("Refresh your notifications and try again.")
        if action == "read":
            return JsonResponse(
                {
                    "unread": sum(n.state == "unread" for n in notices),
                    "read": [
                        n.key for n in notices if n.key in keys and n.state == "read"
                    ],
                    "count": sum(n.kind in ("arrival", "departure") for n in active),
                }
            )
        if action == "clear" and previous == current:
            removed = next(iter(keys))
    elif previous == current:
        try:
            offset = int(request.GET.get("offset", 0))
        except ValueError:
            return HttpResponseBadRequest("Invalid notification position.")
        if not 0 <= offset <= len(active):
            return HttpResponseBadRequest("Invalid notification position.")

    schedule = (
        request.GET.get("schedule") == "1"
        and not offset
        and (request.method == "POST" or previous != current)
    )
    summary = summarize(notices, schedule=schedule, offset=offset)
    result = {
        "unread": summary["unread"],
        "snapshot": summary["snapshot"],
        "total": summary["total"],
        "offset": offset,
        "page_size": PAGE_SIZE,
        "conflict": conflict,
        "removed": removed,
        "panel": render_to_string("notifications.html", {"inbox": summary}),
        "count": len(summary["confirmations"]),
    }
    if schedule:
        result["confirmations"] = render_to_string(
            "confirmations.html", {"inbox": summary}
        )
    return JsonResponse(result)
