import calendar
import csv
import secrets
from copy import copy
from datetime import date, timedelta
from typing import ClassVar
from urllib.parse import urlencode

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import (
    Count,
    F,
    Min,
    Prefetch,
    Q,
    Sum,
    Value,
)
from django.db.models.functions import Concat, Replace
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from . import operations as op
from .forms import (
    ApplyCreditForm,
    CheckoutForm,
    CheckoutPaymentForm,
    DailyUpdatesForm,
    DaycarePaymentForm,
    DogForm,
    EntryForm,
    HolidayForm,
    LateForm,
    MeetForm,
    OwnerCreditForm,
    OwnerForm,
    Profile,
    ReportingForm,
    SettingsForm,
    StayForm,
    profile_ids,
)
from .models import (
    TASKS,
    Business,
    Care,
    Dashboard,
    DaycarePayment,
    Dog,
    Entry,
    ExpenseReceipt,
    Holiday,
    Invite,
    LateRule,
    Meet,
    Owner,
    OwnerCredit,
    Stay,
)
from .notifications import inbox, summarize
from .reports import (
    booking_forecast,
    cash_report,
    ledger_rows,
    reporting_periods,
    revenue_report,
    service_chart,
)


def page(r, template, title, active, **context):
    return render(
        r,
        template + ".html",
        dict(title=title, active=active, today=timezone.localdate(), **context),
    )


def stays():
    return Stay.objects.prefetch_related("dogs__owner", "entries", "credits")


def current():
    return (
        Dog.objects.filter(stays__status="Checked in")
        .annotate(checkin_day=F("stays__start"))
        .select_related("owner")
        .distinct()
    )


def scheduled_for_task(dog, task, day):
    return task != "am" or dog.checkin_day < day


def care_tasks(business, *, dashboard=False):
    tasks = TASKS.copy()
    if business.daily_updates == "off" or (
        dashboard and business.daily_updates == "manual"
    ):
        del tasks["update"]
    return tasks


def rounds(dogs, day, tasks):
    done = {(x.dog_id, x.task): x.at for x in Care.objects.filter(day=day)}
    groups = []
    for code, label in tasks.items():
        rows = [
            (dog, done.get((dog.pk, code)))
            for dog in dogs
            if scheduled_for_task(dog, code, day)
        ]
        groups.append(
            dict(
                code=code, label=label, rows=rows, count=sum(bool(at) for _, at in rows)
            )
        )
    return groups


class DashboardForm(forms.ModelForm):
    class Meta:
        model = Dashboard
        fields = (
            "rounds",
            "schedule",
            "gallery",
            "arrivals",
            "departures",
            "meetings",
            "collections",
            "payments",
            "calendar",
        )
        labels: ClassVar[dict[str, str]] = {
            "payments": "Financial summary",
            "collections": "Overdue payments",
        }

    def __init__(self, user, widgets, data=None):
        super().__init__(data, instance=widgets)
        if not user.is_superuser:
            for key in ("payments", "collections"):
                self.fields.pop(key)
        self.order_fields(widgets.section_order)

    def save_layout(self):
        widgets = self.save(commit=False)
        order = self.data.getlist("order")
        if sorted(order) == sorted(self.fields):
            widgets.section_order = order
        widgets.compact_care = self.data.get("care_style") == "compact"
        widgets.save()


def dashboard_for(user):
    return getattr(user, "dashboard", None) or Dashboard(user=user)


def customize(r):
    form = DashboardForm(
        r.user, dashboard_for(r.user), r.POST if r.method == "POST" else None
    )
    if r.method == "POST" and form.is_valid():
        form.save_layout()
        return redirect("/")
    return page(r, "customize", "Customize dashboard", "home", form=form)


def today_events(day):
    events = []
    for s in stays().filter(
        Q(start=day, status="Booked") | Q(end=day, status__in=["Booked", "Checked in"])
    ):
        details = (
            s.names + (" · Daycare" if s.service == "Daycare" else ""),
            s.dogs.all()[0],
            f"/stay/{s.id}/",
        )
        if s.start == day and s.status == "Booked":
            events.append((s.arrival, "in", "Check-in", *details))
        if s.end == day:
            events.append((s.departure, "out", "Check-out", *details))
    for m in Meet.objects.filter(day=day, completed=False).select_related("dog__owner"):
        events.append(
            (
                m.time,
                "meet",
                "Meet & greet",
                m.dog.name,
                m.dog,
                f"/meet/{m.pk}/",
            )
        )
    return sorted(events, key=lambda e: e[0])


RANGE_OPTIONS = (3, 7, 14, 30, 60, 90)
UPCOMING_KEYS = ("arrivals", "departures", "meetings")


def upcoming_sections(r, widgets, day):
    def last(key):
        return day + timedelta(days=getattr(widgets, key + "_days"))

    lists = [
        (
            "arrivals",
            "check-ins",
            "Check-in",
            stays()
            .filter(status="Booked", start__gt=day, start__lte=last("arrivals"))
            .order_by("start", "arrival", "pk"),
        ),
        (
            "departures",
            "check-outs",
            "Check-out",
            stays()
            .filter(
                status__in=["Booked", "Checked in"],
                end__gt=day,
                end__lte=last("departures"),
            )
            .order_by("end", "departure", "pk"),
        ),
        (
            "meetings",
            "meet & greets",
            "Meet & greet",
            Meet.objects.filter(completed=False, day__gt=day, day__lte=last("meetings"))
            .select_related("dog__owner")
            .order_by("day", "time", "pk"),
        ),
    ]
    requested = r.headers.get("X-Dashboard-Section")
    for key, label, singular, records in lists:
        if not getattr(widgets, key) or (requested and requested != key):
            continue
        paginator = Paginator(records, 6)
        upcoming = paginator.get_page(r.GET.get(key, 1))
        anchor = "upcoming" if key == "arrivals" else key
        query = r.GET.copy()

        def link(number, query=query, key=key, anchor=anchor):
            query[key] = number
            return f"?{query.urlencode()}#{anchor}"

        numbers = paginator.get_elided_page_range(
            upcoming.number, on_each_side=1, on_ends=1
        )
        yield {
            "key": key,
            "anchor": anchor,
            "days": getattr(widgets, key + "_days"),
            "options": RANGE_OPTIONS,
            "label": label,
            "singular": singular,
            "unit": "meeting" if key == "meetings" else "booking",
            "upcoming": upcoming,
            "previous": link(upcoming.previous_page_number())
            if upcoming.has_previous()
            else None,
            "next": link(upcoming.next_page_number()) if upcoming.has_next() else None,
            "pages": [
                (n, link(n) if n != paginator.ELLIPSIS else None) for n in numbers
            ],
        }


@require_POST
def save_chart_type(r):
    chart_type = r.POST.get("chart_type")
    if chart_type not in dict(Dashboard.CHART_TYPES):
        return HttpResponse("Choose Bar or Line.", status=400)
    Dashboard.objects.update_or_create(user=r.user, defaults={"chart_type": chart_type})
    return JsonResponse({"chart_type": chart_type})


def financial_metrics(report, revenue):
    amounts = {
        "cash": report["received"],
        "earned": revenue["earned"],
        "projected": revenue["projected"],
        "total": revenue["total_projected"],
    }
    return [
        dict(key=key, label=label, amount=amounts[key])
        for key, label in Business.REPORTS
    ]


def dashboard_cash(r, today):
    # Cash navigation and the embedded calendar have independent query parameters.
    year = r.GET.get("cash") == "year"
    selected = period(r, "cash_date")
    first = selected["first"]
    if year:
        first = first.replace(month=1)
        last = first.replace(month=12, day=31)
        prev = first.replace(year=first.year - 1)
        following = first.replace(year=first.year + 1)
    else:
        last, prev, following = (
            selected["last"],
            selected["prev"],
            selected["following"],
        )
    current = today.replace(day=1, month=1 if year else today.month)
    entries = (
        Entry.objects.filter(day__range=(first, last))
        .select_related("stay")
        .only("day", "amount", "tip", "kind", "category", "method", "stay__service")
    )
    report = cash_report(entries, first, last, year)
    revenue = revenue_report(
        Stay.objects.only(
            "start", "end", "status", "service", "rates", "total", "late", "fee"
        ),
        first,
        last,
        today,
        year,
        "total",
        include_visits=False,
    )
    metrics = financial_metrics(report, revenue)
    method = r.GET.get("summary", "cash")
    selected_metric = next((m for m in metrics if m["key"] == method), metrics[0])
    plot = report["chart"]
    has_data = bool(entries)
    if selected_metric["key"] != "cash":
        plot = service_chart(first, last, year, revenue["revenue_groups"], method)
        has_data = bool(selected_metric["amount"])
    return {
        "first": first,
        "year": year,
        "prev": prev if prev.year >= 1900 else None,
        "following": following if following.year <= 2200 else None,
        "current": first == current,
        **report,
        "metrics": metrics,
        "selected": selected_metric,
        "earned": revenue["earned"],
        "projected": revenue["projected"],
        "has_data": has_data,
        "chart": plot,
    }


def home(r):
    day = timezone.localdate()
    widgets = dashboard_for(r.user)
    if r.method == "POST":
        key = r.POST.get("range")
        days = r.POST.get("days")
        if (
            key not in UPCOMING_KEYS
            or not getattr(widgets, key)
            or days not in map(str, RANGE_OPTIONS)
        ):
            return HttpResponse(status=400)
        widgets, _ = Dashboard.objects.update_or_create(
            user=r.user, defaults={key + "_days": int(days)}
        )
        if r.headers.get("X-Dashboard-Section") != key:
            return redirect("/#" + ("upcoming" if key == "arrivals" else key))
    sections = list(upcoming_sections(r, widgets, day))
    if r.headers.get("X-Dashboard-Section"):
        if not sections:
            return HttpResponse(status=404)
        response = render(
            r,
            "upcoming.html",
            {"section": sections[0], "upcoming": sections[0]["upcoming"]},
        )
        response["X-Dashboard-Section"] = sections[0]["key"]
        return response
    dogs = list(current())
    checklist = op.checklist(dogs, day)
    scheduled_ids = {m.dog_id for m in checklist["medications"]}
    for dog in dogs:
        dog.scheduled_today = dog.pk in scheduled_ids
    form = DashboardForm(r.user, widgets)
    by_key = {section["key"]: section for section in sections}
    layout = [(key, by_key.get(key)) for key in form.fields if getattr(widgets, key)]
    notices, unpaid = inbox(r, day, len(dogs))
    money = {}
    if r.user.is_superuser:
        if widgets.collections:
            money.update(
                unpaid=unpaid[:5],
                unpaid_count=len(unpaid),
                unpaid_total=sum(s.remaining for s in unpaid),
            )
        if widgets.payments:
            money["financial"] = dashboard_cash(r, day)
    return page(
        r,
        "home",
        "Dashboard",
        "home",
        dogs=dogs,
        widgets=widgets,
        events=today_events(day) if widgets.schedule else [],
        groups=rounds(dogs, day, care_tasks(r.biz, dashboard=True))
        if widgets.rounds
        else [],
        sections=sections,
        form=form,
        layout=layout,
        **money,
        **checklist,
        **(calendar_data(r) if widgets.calendar else {}),
        inbox=summarize(
            notices, schedule=widgets.schedule, extra=money.get("unpaid", [])
        ),
    )


def care(r):
    day = timezone.localdate()
    dogs = list(current())
    task = r.headers.get("X-Care-Task") if r.record_dialog else None
    tasks = care_tasks(r.biz)
    labels = {**tasks, "medications": "Medications"}
    if task and task not in labels:
        raise Http404
    groups = [] if task == "medications" else rounds(dogs, day, tasks)
    checklist = op.checklist(dogs, day) if not task or task == "medications" else {}
    if task:
        # Stable sorting keeps the pending checklist in its usual order.
        groups = [group for group in groups if group["code"] == task]
        for group in groups:
            group["rows"].sort(key=lambda row: row[1] is not None)
        if task == "medications":
            checklist["medications"].sort(key=lambda dose: not dose.pending)
    return page(
        r,
        "care",
        labels.get(task, "Daily care"),
        "care",
        dogs=dogs,
        groups=groups,
        task=task,
        **checklist,
    )


@require_POST
@transaction.atomic
def tick(r, pk, task):
    dog = get_object_or_404(current(), pk=pk)
    if task not in care_tasks(r.biz):
        raise Http404
    day = timezone.localdate()
    if r.POST.get("day") != str(day):
        messages.error(r, "The day changed. Check today’s list.")
    elif not scheduled_for_task(dog, task, day):
        messages.error(r, "This dog is not on today’s breakfast list.")
    else:
        args = dict(day=day, dog=dog, task=task)
        if r.POST.get("done") == "1":
            Care.objects.get_or_create(**args)
        else:
            Care.objects.filter(**args).delete()
    return redirect("/care/#" + task)


def full_name(prefix=""):
    return Concat(prefix + "first_name", Value(" "), prefix + "last_name")


@require_POST
def booking_vaccines(r):
    ids = profile_ids(r.POST.getlist("dogs"))
    try:
        # While dates are blank, surface records expiring in the next 30 days.
        # Once dates are provided, only warn if a record will lapse before pickup.
        through = (
            date.fromisoformat(r.POST["through"])
            if r.POST.get("through")
            else timezone.localdate() + timedelta(days=31)
        )
    except ValueError:
        return HttpResponse(status=400)
    dogs = list(Dog.objects.filter(pk__in=ids))
    return JsonResponse({"warnings": op.vaccine_warnings(dogs, through)})


@require_POST
def booking_dogs(r):
    query = r.POST.get("q", "").strip()[:120]
    if not query:
        return JsonResponse({"matches": []})
    selected = profile_ids(r.POST.getlist("dogs"))
    dogs = (
        Dog.objects.select_related("owner")
        .alias(dog_name=full_name(), owner_name=full_name("owner__"))
        .alias(co_owner_name=full_name("co_owner__"))
        .filter(
            Q(dog_name__icontains=query)
            | Q(owner_name__icontains=query)
            | Q(co_owner_name__icontains=query)
        )
    )
    if selected:
        dogs = dogs.filter(owner__dogs__pk=selected[0]).exclude(pk__in=selected)
    return JsonResponse(
        {
            "matches": [
                {"id": d.pk, "name": d.name, "owner": d.owner.name, "breed": d.breed}
                for d in dogs.order_by("first_name", "last_name", "pk")[:12]
            ]
        }
    )


def matching_owners(q):
    phone = "phone"
    for char in "() -":
        phone = Replace(phone, Value(char), Value(""))
    owner_filter = Q(full__icontains=q) | Q(phone__icontains=q) | Q(email__icontains=q)
    digits = "".join(c for c in q if c.isdigit())
    if digits and all(c.isdigit() or c in "+() -." for c in q):
        owner_filter |= Q(
            number__contains=digits[1:]
            if len(digits) == 11 and digits.startswith("1")
            else digits
        )
    return Owner.objects.alias(full=full_name(), number=phone).filter(owner_filter)


def owner_choice(owner):
    return dict(
        id=owner.pk, name=owner.name, phone=owner.phone, surname=owner.last_name
    )


@require_POST
def dog_owners(r):
    q = r.POST.get("q", "").strip()[:120]
    matches = (
        matching_owners(q).order_by("first_name", "last_name", "pk")[:12] if q else []
    )
    return JsonResponse({"matches": [owner_choice(o) for o in matches]})


@require_POST
def create_dog_owner(r):
    form = OwnerForm(r.POST, prefix="new")
    if form.is_valid():
        return JsonResponse(owner_choice(form.save()))
    return JsonResponse({"errors": form.errors.get_json_data()}, status=422)


def directory(r, kind):
    q = r.GET.get("q", "").strip()[:100]
    by_dog = Q(dog_name__icontains=q) | Q(owner_name__icontains=q)
    data = {
        "dogs": Dog.objects.select_related("owner")
        .alias(dog_name=full_name(), owner_name=full_name("owner__"))
        .alias(co_owner_name=full_name("co_owner__"))
        .filter(by_dog | Q(breed__icontains=q) | Q(co_owner_name__icontains=q)),
        "owners": matching_owners(q).prefetch_related("dogs", "shared_dogs"),
        "bookings": stays()
        .alias(dog_name=full_name("dogs__"), owner_name=full_name("dogs__owner__"))
        .filter(by_dog)
        .distinct(),
        "meets": Meet.objects.select_related("dog__owner")
        .alias(dog_name=full_name("dog__"), owner_name=full_name("dog__owner__"))
        .filter(by_dog),
    }
    rows = data[kind]
    mode = r.GET.get("show", "active")
    if kind == "bookings":
        if mode == "active":
            rows = rows.filter(status__in=["Booked", "Checked in"])
        else:
            rows = rows.order_by("-start")
    if kind == "meets":
        if mode == "active":
            rows = rows.filter(completed=False, day__gte=timezone.localdate())
        elif mode == "completed":
            rows = rows.filter(completed=True).order_by("-day", "-time")
    title, button, url = {
        "dogs": ("Dogs", "Add dog", "dog"),
        "owners": ("Owners", "Add owner", "owner"),
        "meets": ("Meet & greets", "New meeting", "meet"),
        "bookings": ("Bookings", "New booking", "stay"),
    }[kind]
    return page(
        r, "directory", title, kind, rows=rows, q=q, mode=mode, button=button, url=url
    )


@require_POST
@transaction.atomic
def issue_credit(r, pk):
    profile = get_object_or_404(Owner.objects.select_for_update(), pk=pk)
    form = OwnerCreditForm(r.POST)
    if form.is_valid():
        data = form.cleaned_data
        amount = data["amount"] if data["action"] == "issue" else -data["amount"]
        if OwnerCredit.objects.filter(request_id=data["request_id"]).exists():
            messages.info(r, "This credit change was already recorded.")
            return redirect("owner", pk=pk)
        if profile.available_credit + amount < 0:
            form.add_error("amount", "You can only reduce the available credit.")
        else:
            profile.credits.create(
                amount=amount,
                note=data["note"],
                recorded_by=r.user,
                request_id=data["request_id"],
            )
            messages.success(r, "Owner credit updated.")
            return redirect("owner", pk=pk)
    return owner(r, pk, credit_form=form)


def owner(r, pk, credit_form=None):
    profiles = (
        Owner.objects.prefetch_related("credits__recorded_by")
        if r.user.is_superuser
        else Owner.objects.all()
    )
    profile = get_object_or_404(profiles, pk=pk)
    bookings = list(stays().filter(dogs__owner=profile).distinct())
    active = [s for s in bookings if s.status in ("Checked in", "Booked")]
    history = [s for s in reversed(bookings) if s.status in ("Completed", "Cancelled")]
    return page(
        r,
        "owner",
        profile.name,
        "owners",
        owner=profile,
        daycare_invoices=DaycarePayment.objects.filter(
            owner=profile, entries__isnull=False
        )
        .annotate(
            visit_count=Count("entries"),
            paid_on=Min("entries__day"),
            received=Sum("entries__amount") + Sum("entries__tip"),
        )
        .order_by("-paid_on", "-pk")
        if r.user.is_superuser
        else None,
        credit_form=(credit_form or OwnerCreditForm()) if r.user.is_superuser else None,
        tips=sum(s.tips for s in bookings) if r.user.is_superuser else None,
        dogs=Dog.objects.filter(Q(owner=profile) | Q(co_owner=profile)).select_related(
            "owner"
        ),
        upcoming=active,
        history=history,
        meetings=Meet.objects.filter(
            Q(dog__owner=profile) | Q(dog__co_owner=profile),
            completed=False,
            day__gte=timezone.localdate(),
        ).select_related("dog"),
        **(balances(bookings) if r.can_manage else {}),
    )


def dog(r, pk):
    d = get_object_or_404(Dog, pk=pk)
    return page(
        r,
        "dog",
        d.name,
        "dogs",
        dog=d,
        visit=d.stays.filter(status="Checked in").first() if r.record_dialog else None,
        history=op.Dose.objects.filter(medication__dog=d).select_related("user")[:40],
        bookings=stays().filter(dogs=d).order_by("-start"),
    )


def photo(r, pk):
    d = get_object_or_404(Dog, pk=pk)
    if not d.photo:
        raise Http404
    return HttpResponse(bytes(d.photo), content_type="image/jpeg")


def stay(r, pk):
    s = get_object_or_404(stays(), pk=pk)
    warnings = op.booking_alerts(r.biz, s, list(s.dogs.all()))
    return page(
        r,
        "stay",
        s.names,
        "bookings",
        s=s,
        warnings=warnings,
        checkout=CheckoutForm(
            initial={"pickup": s.departure}, business=r.biz, service=s.service
        ),
    )


def checkout_review(r, s):
    # Called inside transition's transaction, after recalculating the actual pickup fee.
    confirm = r.POST.get("checkout") == "confirm"
    recording = confirm and r.POST.get("record") == "1"
    applying = confirm and r.POST.get("use_credit") == "1"
    # Derive the account from the booking, never from a submitted owner ID.
    owner_ids = set(s.dogs.values_list("owner_id", flat=True))
    profile = (
        Owner.objects.select_for_update().get(pk=owner_ids.pop())
        if len(owner_ids) == 1
        else None
    )
    available = profile.available_credit if profile else 0
    limit = max(0, min(available, s.balance))
    credit_form = ApplyCreditForm(
        r.POST if applying else None,
        initial={"credit_amount": limit},
        use_required_attribute=False,
    )
    used = 0
    if applying and credit_form.is_valid():
        value = credit_form.cleaned_data["credit_amount"]
        if not profile or r.POST.get("credit_owner") != str(profile.pk):
            credit_form.add_error(
                "credit_amount", "Review the owner before using credit."
            )
        elif value > limit:
            credit_form.add_error(
                "credit_amount", f"You can apply up to ${limit:,.2f} to this booking."
            )
        else:
            used = value
    payment = CheckoutPaymentForm(
        r.POST if recording else None,
        stay=s,
        credit_used=used,
        instance=Entry(kind="Payment", category=s.service),
        initial={"amount": max(0, s.balance - used)},
        use_required_attribute=False,
    )
    if confirm:
        if r.POST.get("balance") != str(s.balance):
            messages.warning(
                r, "The balance changed. Review it before confirming checkout."
            )
        elif (not applying or credit_form.is_valid()) and (
            not recording or payment.is_valid()
        ):
            if used:
                profile.credits.create(stay=s, amount=-used, recorded_by=r.user)
                messages.success(r, f"Applied ${used:,.2f} of owner credit.")
            if recording:
                payment.save()
                messages.success(r, "Payment recorded.")
            return None
    return page(
        r,
        "checkout",
        "Check out",
        "bookings",
        s=s,
        form=payment,
        recording=recording,
        credit=-s.balance,
        credit_form=credit_form,
        credit_owner=profile,
        available=available,
        applying=applying,
        limit=limit,
        after_credit=s.balance - used,
    )


@require_POST
@transaction.atomic
def transition(r, pk, state):
    if state == "Checked-in":
        state = "Checked in"
    s = get_object_or_404(Stay, pk=pk)
    if not r.user.is_superuser and (
        "checkout" in r.POST
        or "use_credit" in r.POST
        or (s.status == "Completed" and s.credit_applied)
    ):
        return HttpResponse("Only administrators can record payments.", status=403)
    if state == "Completed" and s.status == "Completed":
        messages.info(r, "This booking is already checked out.")
        return redirect("stay", pk=pk)
    if not r.can_manage and (s.status, state) not in {
        ("Booked", "Checked in"),
        ("Checked in", "Completed"),
    }:
        return HttpResponse("Only check-in and checkout are allowed.", status=403)
    if state not in {
        "Booked": ["Checked in", "Cancelled"],
        "Checked in": ["Completed", "Booked"],
        "Completed": ["Checked in"],
    }.get(s.status, []):
        raise Http404
    if state == "Checked in" and current().filter(pk__in=s.dogs.values("pk")).exists():
        messages.error(r, "Check out the previous stay first.")
    else:
        if state == "Completed":
            form = CheckoutForm(r.POST)
            if not form.is_valid():
                messages.error(r, "Enter the actual pickup time.")
                return redirect("stay", pk=pk)
            s.actual = form.cleaned_data["pickup"]
            if s.service == "Daycare" and s.actual <= s.arrival:
                messages.error(r, "Pickup must follow drop-off.")
                return redirect("stay", pk=pk)
        else:
            s.actual = None
        s.price(r.biz, s.dogs.count(), False)
        if state == "Completed":
            if "checkout" in r.POST:
                review = checkout_review(r, s)
                if review is not None:
                    return review
            if r.biz.outside_hours(s.actual, pickup=True, service=s.service):
                messages.warning(
                    r,
                    r.biz.hours_warning(pickup=True, service=s.service)
                    + " Checkout saved.",
                )
        if s.status == "Completed" and state == "Checked in" and s.credit_applied:
            # Only undo noncash credit. Actual payments stay in the ledger.
            original = s.credits.filter(amount__lt=0).first()
            s.credits.create(
                owner_id=original.owner_id, amount=s.credit_applied, recorded_by=r.user
            )
            messages.info(r, "Owner credit restored. Recorded payments are unchanged.")
        s.status = state
        s.save()
    return redirect("stay", pk=pk)


MODELS = {
    "late": (LateRule, LateForm, "late pickup rule", "settings"),
    "dog": (Dog, DogForm, "dog", "dogs"),
    "owner": (Owner, OwnerForm, "owner", "owners"),
    "stay": (Stay, StayForm, "booking", "bookings"),
    "meet": (Meet, MeetForm, "meet & greet", "meets"),
    "holiday": (Holiday, HolidayForm, "holiday", "settings"),
    "entry": (Entry, EntryForm, "transaction", "finance"),
}


@transaction.atomic
def edit(r, kind, pk=None, stay_id=None):
    model, formtype, label, active = MODELS[kind]
    obj = get_object_or_404(model, pk=pk) if pk else None
    initial = {}
    if r.GET.get("service") == "Daycare":
        initial["service"] = "Daycare"
    for key in ["owner", "dog", "start", "end", "day"]:
        if key in r.GET:
            initial[key] = r.GET[key]
    if "dog" in initial:
        initial["dogs"] = [initial["dog"]]
    if kind == "entry":
        if obj and obj.batch_id:
            return redirect("daycare-receipt", pk=obj.batch_id)
        s = (
            obj.stay
            if obj
            else get_object_or_404(stays(), pk=stay_id)
            if stay_id
            else None
        )
        if s and not obj:
            initial.update(
                amount=max(0, s.deposit_left or s.balance),
                category="Deposit" if s.deposit_left else s.service,
            )
        if s:
            label = "payment"
            if not obj and s.balance < 0:
                initial.update(kind="Refund", amount=-s.balance, category="Refund")
                label = "refund"
        elif not obj:
            initial["kind"] = (
                "Other income" if r.GET.get("type") == "income" else "Expense"
            )
    else:
        s = None
    if kind == "stay" and obj:
        if obj.status == "Cancelled":
            return redirect("stay", pk=pk)
        was = (obj.service, obj.start, obj.end, set(obj.dogs.all()))
    form = formtype(
        r.POST if r.method == "POST" else None,
        r.FILES or None,
        instance=obj,
        initial=initial,
        **(
            {"stay": s}
            if kind == "entry"
            else {"business": r.biz}
            if kind == "stay"
            else {}
        ),
    )
    if r.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        if kind == "stay":
            dogs = form.cleaned_data["dogs"]
            refresh = (
                not pk
                or was != (item.service, item.start, item.end, set(dogs))
                or r.POST.get("refresh")
            )
            item.price(r.biz, len(dogs), refresh)
            if pk and item.total < item.credit_applied:
                form.add_error(
                    None,
                    "Undo checkout to restore owner credit before reducing the total below the credit used.",
                )
                return page(
                    r, "edit", "Booking", active, form=form, obj=obj, kind=kind, s=s
                )
            if item.subtotal == 0:
                form.add_error(None, "Set your rates in Settings before booking.")
                return page(
                    r, "edit", "Booking", active, form=form, obj=obj, kind=kind, s=s
                )
            if max(item.total, item.subtotal) >= 100000000:
                form.add_error("fee", "Total exceeds the allowed amount.")
                return page(
                    r, "edit", "Booking", active, form=form, obj=obj, kind=kind, s=s
                )
            # All dates share the same daycare quote. Each visit gets its own
            # saved snapshot, booking status and ledger inside this transaction.
            visits = [item]
            for day in form.cleaned_data.get("extra_dates", []):
                visit = copy(item)
                visit.start = visit.end = day
                visits.append(visit)
            visits.sort(key=lambda visit: visit.start)
            preview = r.POST.get("preview")
            warnings = op.booking_alerts(
                r.biz, item, list(dogs), visits=visits, include_vaccines=not preview
            )
            if preview:
                return page(
                    r,
                    "edit",
                    "Review booking",
                    active,
                    form=form,
                    obj=obj,
                    kind=kind,
                    s=s,
                    quote=item,
                    visits=visits,
                    combined_total=item.total * len(visits),
                    combined_deposit=item.due * len(visits),
                    vaccine_alerts=op.vaccine_warnings(list(dogs), visits[-1].end)
                    if item.status != "Completed"
                    else [],
                    warnings=warnings,
                )
            if len(visits) > 1:
                for visit in visits:
                    visit.save()
                    visit.dogs.set(dogs)
                messages.success(
                    r,
                    f"Saved {len(visits)} daycare bookings for ${item.total * len(visits):,.2f} total.",
                )
                for warning in warnings:
                    messages.warning(r, warning)
                return redirect(f"/calendar/?month={visits[0].start:%Y-%m}")
        if kind == "meet" and "completion" in r.POST:
            item.completed = r.POST["completion"] == "1"
        item.save()
        form.save_m2m()
        if kind == "entry" and not s:
            if removed := form.cleaned_data.get("remove_receipts"):
                item.receipts.filter(pk__in=removed).delete()
            if receipt := form.cleaned_data.get("receipt"):
                item.receipts.create(**receipt)
        messages.success(r, label.capitalize() + " saved.")
        if kind == "meet" and r.record_dialog:
            return redirect("meet", pk=item.pk)
        if kind in ("stay", "dog", "owner"):
            return redirect(kind, pk=item.pk)
        if s:
            return redirect("stay", pk=s.pk)
        return redirect("/" + active + "/")
    return page(
        r,
        "edit",
        ("Edit " if pk else "New ") + label,
        active,
        form=form,
        obj=obj,
        kind=kind,
        owner_form=OwnerForm(prefix="new") if kind == "dog" and not obj else None,
        s=s,
    )


def meeting(r, pk):
    m = get_object_or_404(Meet.objects.select_related("dog__owner"), pk=pk)
    return page(r, "meeting", "Meet & greet", "meets", meeting=m)


@require_POST
def meeting_completion(r, pk):
    value = r.POST.get("completion")
    if value not in ("0", "1"):
        raise Http404
    meeting = get_object_or_404(Meet, pk=pk)
    meeting.completed = value == "1"
    meeting.save(update_fields=["completed"])
    messages.success(
        r, "Meet & greet completed." if meeting.completed else "Meet & greet reopened."
    )
    if r.record_dialog:
        return redirect("meet", pk=pk)
    if r.POST.get("source") == "home":
        return redirect("/")
    if r.POST.get("source") == "calendar":
        params = {key: r.POST[key] for key in ("month", "show") if r.POST.get(key)}
        return redirect("/calendar/?" + urlencode(params))
    filters = {key: r.POST[key] for key in ("show", "q") if r.POST.get(key)}
    return redirect("/meets/?" + urlencode(filters) if filters else "/meets/")


@require_POST
@transaction.atomic
def remove(r, kind, pk):
    if kind not in ("meet", "holiday", "entry", "late"):
        raise Http404
    model, _, _, active = MODELS[kind]
    item = get_object_or_404(model, pk=pk)
    if kind == "entry" and item.batch_id:
        return redirect("daycare-receipt", pk=item.batch_id)
    if (
        kind == "entry"
        and item.stay
        and (item.stay.paid - item.signed < 0 or item.stay.tips - item.signed_tip < 0)
    ):
        messages.error(r, "Adjust the refund first.")
    else:
        item.delete()
    if kind == "entry" and item.stay_id:
        return redirect("stay", pk=item.stay_id)
    if kind == "meet" and r.record_dialog:
        return HttpResponse(status=204)
    return redirect("/" + active + "/")


def appearance(r):
    if r.method == "POST":
        theme = r.POST.get("theme")
        if theme not in dict(Dashboard.THEMES):
            return HttpResponse("Choose a valid appearance.", status=400)
        Dashboard.objects.update_or_create(user=r.user, defaults={"theme": theme})
        if r.headers.get("Accept") == "application/json":
            return JsonResponse({"theme": theme})
        messages.success(r, "Appearance saved.")
    if r.user.is_superuser:
        return redirect("/settings/#appearance")
    if r.method == "POST":
        return redirect("/settings/appearance/")
    return page(r, "personal_settings", "Settings", "settings")


def preferences(r):
    updates = "daily_updates" in r.POST
    reporting = "reporting_method" in r.POST and not updates
    updates_form = DailyUpdatesForm(r.POST if updates else None, instance=r.biz)
    report_form = ReportingForm(r.POST if reporting else None, instance=r.biz)
    form = SettingsForm(
        None if reporting or updates else r.POST or None, instance=r.biz
    )
    if updates and updates_form.is_valid():
        r.biz.save(update_fields=["daily_updates"])
        messages.success(r, "Daily update preference saved for your team.")
        return redirect("/settings/#daily-updates")
    if reporting and report_form.is_valid():
        r.biz.save(update_fields=["reporting_method"])
        messages.success(r, "Reporting preference saved.")
        return redirect("/settings/#reporting")
    if form.is_valid():
        form.save()
        messages.success(r, "Settings saved.")
        return redirect("/settings/")
    return page(
        r,
        "settings",
        "Settings",
        "settings",
        form=form,
        report_form=report_form,
        updates_form=updates_form,
        holidays=Holiday.objects.all(),
        rules=LateRule.objects.all(),
    )


def invites(r):
    if r.method == "POST":
        if r.POST.get("revoke"):
            Invite.objects.filter(pk=r.POST["revoke"]).delete()
        else:
            Invite.objects.create(nonce=secrets.token_urlsafe(32))
        return redirect("/invites/")
    links = Invite.objects.filter(
        created__gte=timezone.now() - timedelta(days=7), used=False
    ).order_by("-id")
    return page(
        r,
        "invites",
        "Client intake",
        "invites",
        links=links,
        origin=settings.PUBLIC_URL,
    )


@transaction.atomic
def intake(r, token):
    invite = get_object_or_404(
        Invite, nonce=token, used=False, created__gte=timezone.now() - timedelta(days=7)
    )
    owner = OwnerForm(r.POST or None, prefix="owner")
    owner.fields.pop("address")  # Keep street addresses off the public intake form.
    dogform = Profile(r.POST or None, r.FILES or None, prefix="dog")
    if r.method == "POST" and all([owner.is_valid(), dogform.is_valid()]):
        invite.owner = owner.save()
        dogform.instance.owner = invite.owner
        dogform.save()
        invite.used = True
        invite.save()
        return render(r, "intake.html", {"complete": True})
    return render(r, "intake.html", dict(owner=owner, dogform=dogform))


def period(r, key="month"):
    try:
        first = date.fromisoformat(r.GET[key] + "-01")
        if not 1900 <= first.year <= 2200:
            raise ValueError
    except (KeyError, ValueError):
        first = timezone.localdate().replace(day=1)
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    return dict(
        first=first,
        last=last,
        prev=first - timedelta(days=1),
        following=last + timedelta(days=1),
    )


def schedule(r):
    return page(r, "calendar", "Calendar", "calendar", **calendar_data(r))


CALENDAR_VISIBLE_ROWS = 6


def compact_week(week):
    """Mirror the calendar's dense grid, keeping each multi-day bar intact."""
    rows = [set() for _ in range(CALENDAR_VISIBLE_ROWS)]
    hidden = [0] * 7
    for bar in week["bars"]:
        start = bar["column"] - 1
        days = range(start, start + bar["span"])
        for row in rows:
            if row.isdisjoint(days):
                row.update(days)
                break
        else:
            bar["overflow"] = True
            for index in days:
                hidden[index] += 1
    week["more"] = [
        (i + 1, week["days"][i][0], count) for i, count in enumerate(hidden) if count
    ]


def calendar_data(r):
    p = period(r)
    mode = r.GET.get("show")
    if mode not in ("bookings", "meets"):
        mode = "all"
    month = calendar.Calendar(firstweekday=6).monthdatescalendar(
        p["first"].year, p["first"].month
    )
    first, last = month[0][0], month[-1][-1]
    loads = op.peaks(first, last) if mode != "meets" else {}
    weeks = [
        {"days": [(day, loads.get(day)) for day in week], "bars": []} for week in month
    ]

    if mode != "meets":
        bookings = (
            Stay.objects.filter(start__lte=last, end__gte=first)
            .exclude(status="Cancelled")
            .order_by("start", "-end", "arrival", "pk")
            .prefetch_related("dogs")
        )
        for stay in bookings:
            # Include pickup day and clip at the visible edges before splitting by week.
            start = (max(first, stay.start) - first).days
            end = (min(last, stay.end) - first).days
            status = "Checked out" if stay.status == "Completed" else stay.status
            for i in range(start // 7, end // 7 + 1):
                left, right = max(start, i * 7), min(end, i * 7 + 6)
                weeks[i]["bars"].extend(
                    {
                        "stay": stay,
                        "status": status,
                        "dog": dog,
                        "column": left % 7 + 1,
                        "span": right - left + 1,
                        "continued": stay.start < month[i][0],
                        "continues": stay.end > month[i][-1],
                    }
                    for dog in stay.dogs.all()
                )
    if mode != "bookings":
        for meeting in Meet.objects.filter(day__range=(first, last)).select_related(
            "dog"
        ):
            week, col = divmod((meeting.day - first).days, 7)
            weeks[week]["bars"].append(
                {"meeting": meeting, "column": col + 1, "span": 1}
            )
    for week in weeks:
        compact_week(week)
    return dict(weeks=weeks, mode=mode, crowded=any(w["more"] for w in weeks), **p)


def balances(rows):
    return dict(
        outstanding=sum(s.balance for s in rows if s.balance > 0),
        deposits=sum(s.deposit_left for s in rows),
        credits=-sum(s.balance for s in rows if s.balance < 0),
    )


def payments(r):
    bookings = list(stays().order_by("-start", "-pk"))
    for s in bookings:
        s.remaining = s.balance
        s.deposit_open = s.deposit_left
        s.credit = max(0, -s.remaining)
    open_rows = [s for s in bookings if s.remaining]
    deposit_rows = [s for s in open_rows if s.deposit_open]
    credits = [s for s in open_rows if s.credit]
    # Put finished stays first, then bookings in progress and upcoming arrivals.
    priority = {"Completed": 0, "Checked in": 1, "Booked": 2}
    open_rows.sort(key=lambda s: (bool(s.credit), priority.get(s.status, 3), s.end))
    groups = {
        "open": open_rows,
        "completed": [
            s for s in open_rows if s.status == "Completed" and s.remaining > 0
        ],
        "deposits": deposit_rows,
        "credits": credits,
        "all": bookings,
    }
    mode = r.GET.get("show", "open")
    if mode not in groups:
        mode = "open"
    return page(
        r,
        "payments",
        "Payments",
        "payments",
        credit_owners=[
            o
            for o in Owner.objects.filter(credits__isnull=False)
            .distinct()
            .prefetch_related("credits")
            if o.available_credit > 0
        ],
        rows=groups[mode],
        mode=mode,
        owed_count=len(open_rows) - len(credits),
        deposit_count=len(deposit_rows),
        credit_count=len(credits),
        **balances(open_rows),
    )


def boarding_payment(r, pk=None):
    profile = get_object_or_404(Owner, pk=pk) if pk else None
    bookings = stays().filter(service="Boarding").exclude(status="Cancelled")
    if profile:
        bookings = bookings.filter(dogs__owner=profile).distinct()
    return page(
        r,
        "boarding_payment",
        "Boarding payment",
        "payments",
        owner=profile,
        rows=[s for s in bookings.order_by("start", "arrival", "pk") if s.balance > 0],
    )


@transaction.atomic
def daycare_payment(r, pk=None):
    profile = get_object_or_404(Owner, pk=pk) if pk else None
    bookings = (
        stays()
        .filter(service="Daycare")
        .exclude(status="Cancelled")
        .order_by("start", "arrival", "pk")
    )
    if profile:
        bookings = bookings.filter(dogs__owner=profile).distinct()
    accounts = {}
    visits = []
    for stay in bookings:
        dogs = list(stay.dogs.all())
        stay.remaining = stay.balance
        if stay.remaining <= 0 or len({dog.owner_id for dog in dogs}) != 1:
            continue
        account = dogs[0].owner
        if not profile:
            if account.pk not in accounts:
                account.count = 0
                account.due = 0
                accounts[account.pk] = account
            accounts[account.pk].count += 1
            accounts[account.pk].due += stay.remaining
            continue
        stay.week = stay.start - timedelta(days=(stay.start.weekday() + 1) % 7)
        stay.choice = f"{stay.pk}:{stay.remaining:.2f}"
        visits.append(stay)
    if not profile:
        return page(
            r,
            "daycare_accounts",
            "Daycare payment",
            "payments",
            accounts=sorted(accounts.values(), key=lambda o: o.name.casefold()),
        )

    form = DaycarePaymentForm(
        r.POST if r.method == "POST" else None, use_required_attribute=False
    )
    if r.method == "POST":
        choices = set(r.POST.getlist("visits"))
        selected = [s for s in visits if s.choice in choices]
        for visit in selected:
            visit.selected = True
        valid = form.is_valid()
        key = form.cleaned_data.get("request_id")
        previous = (
            DaycarePayment.objects.filter(request_id=key).first() if key else None
        )
        if previous:
            if previous.owner_id != profile.pk:
                raise Http404
            return redirect("daycare-receipt", pk=previous.pk)
        if not choices:
            form.add_error(None, "Select at least one daycare visit.")
        elif len(choices) != len(selected):
            form.add_error(
                None,
                "A visit or balance changed. Review the selected visits before saving.",
            )
        elif valid:
            fields = form.cleaned_data
            remaining = fields["amount"]
            if not 0 < remaining <= sum(s.remaining for s in selected):
                form.add_error(
                    "amount",
                    "Enter a positive payment up to the selected balance. Enter tips separately.",
                )
            else:
                batch = DaycarePayment.objects.create(
                    owner=profile, recorded_by=r.user, request_id=key
                )
                allocations = []
                for stay in selected:
                    applied = min(stay.remaining, remaining)
                    allocations.append(
                        Entry(
                            stay=stay,
                            batch=batch,
                            day=fields["day"],
                            amount=applied,
                            tip=fields["tip"] if not allocations else 0,
                            kind="Payment",
                            category="Daycare",
                            notes=fields["notes"],
                            method=fields["method"],
                        )
                    )
                    remaining -= applied
                    if remaining == 0:
                        break
                Entry.objects.bulk_create(allocations)
                messages.success(r, "Daycare payment recorded.")
                return redirect("daycare-receipt", pk=batch.pk)
    return page(
        r,
        "daycare_payment",
        "Daycare payment",
        "payments",
        owner=profile,
        visits=visits,
        form=form,
    )


@transaction.atomic
def daycare_receipt(r, pk):
    batch = get_object_or_404(DaycarePayment.objects.select_related("owner"), pk=pk)
    lines = list(
        batch.entries.select_related("stay")
        .prefetch_related("stay__dogs", "stay__entries")
        .order_by("id")
    )
    if r.method == "POST" and r.POST.get("undo") == "1" and lines:
        if any(e.stay.paid < e.amount or e.stay.tips < e.tip for e in lines):
            messages.error(r, "Adjust the related refunds before undoing this payment.")
        else:
            batch.entries.all().delete()
            messages.success(r, "Payment record removed from all included visits.")
            return redirect("owner", pk=batch.owner_id)
    return page(
        r,
        "daycare_receipt",
        "Daycare payment",
        "payments",
        batch=batch,
        lines=lines,
        total=sum(e.cash_flow for e in lines),
        tip=sum(e.tip for e in lines),
    )


@require_safe
def daycare_invoice(r, pk):
    batch = get_object_or_404(DaycarePayment.objects.select_related("owner"), pk=pk)
    lines = list(
        batch.entries.select_related("stay")
        .prefetch_related("stay__dogs", "stay__entries", "stay__credits")
        .order_by("stay__start", "stay__arrival", "id")
    )
    if not lines:
        # Undo keeps the batch for duplicate submission detection.
        raise Http404
    for line in lines:
        visit = line.stay
        if not visit or {dog.owner_id for dog in visit.dogs.all()} != {batch.owner_id}:
            raise Http404
        line.charge = 0 if visit.status == "Cancelled" else visit.total
        line.remaining = visit.balance

    applied = sum(line.amount for line in lines)
    tip = sum(line.tip for line in lines)
    number = f"DC-{batch.pk:06d}"
    return render(
        r,
        "daycare_invoice.html",
        dict(
            title=f"Daycare invoice {number}",
            number=number,
            batch=batch,
            lines=lines,
            today=timezone.localdate(),
            charges=sum(line.charge for line in lines),
            applied=applied,
            tip=tip,
            received=applied + tip,
            other=sum(line.stay.paid for line in lines) - applied,
            credits=sum(line.stay.credit_applied for line in lines),
            due=sum(max(0, line.remaining) for line in lines),
            refund=sum(max(0, -line.remaining) for line in lines),
        ),
    )


def clean_cell(value):
    value = str(value)
    return (
        "'" + value
        if value.lstrip().startswith(("=", "+", "-", "@"))
        or value.startswith(("\r", "\t", "\n"))
        else value
    )


@require_safe
def expense_receipt(r, pk):
    receipt = get_object_or_404(
        ExpenseReceipt, pk=pk, entry__kind="Expense", entry__stay=None
    )
    if receipt.is_pdf:
        disposition, ext, mime = "attachment", "pdf", "application/pdf"
    else:
        disposition, ext, mime = "inline", "jpg", "image/jpeg"
    response = HttpResponse(receipt.content, content_type=mime)
    response["Content-Disposition"] = (
        f'{disposition}; filename="expense-{receipt.entry_id}-receipt-{pk}.{ext}"'
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response


def finance(r):
    p = period(r)
    year = r.GET.get("range") == "year"
    lo, hi = (
        (p["first"].replace(month=1), p["first"].replace(month=12, day=31))
        if year
        else (p["first"], p["last"])
    )
    rows = (
        Entry.objects.filter(day__range=(lo, hi))
        .select_related("stay")
        .prefetch_related("stay__dogs__owner")
    )
    if "csv" in r.GET:
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="ledger-{lo}-{hi}.csv"'
        out = csv.writer(response)
        out.writerow(
            [
                "Date",
                "Type",
                "Booking ID",
                "Category",
                "Method",
                "Description",
                "Amount USD",
                "Tip included USD",
                "Daycare payment ID",
            ]
        )
        for e in rows:
            out.writerow(
                [
                    e.day,
                    e.kind,
                    e.stay_id or "",
                    clean_cell(e.category),
                    clean_cell(e.method),
                    clean_cell(e.notes),
                    e.cash_flow,
                    e.signed_tip,
                    e.batch_id or "",
                ]
            )
        return response
    entries = list(
        rows.prefetch_related(
            Prefetch("receipts", queryset=ExpenseReceipt.objects.defer("content"))
        )
    )
    report = cash_report(entries, lo, hi, year)
    periods = list(
        Entry.objects.dates("day", "year" if year else "month", order="DESC")
    )
    latest = periods[0] if periods else None
    today = timezone.localdate()
    periods = reporting_periods(Stay.objects, [lo, *periods], year)
    method = r.GET.get("view")
    if method not in dict(Business.REPORTS):
        method = r.biz.reporting_method
    revenue = revenue_report(
        Stay.objects.prefetch_related("dogs"), lo, hi, today, year, method
    )
    metrics = financial_metrics(report, revenue)
    if year:
        p["prev"] = p["first"].replace(year=lo.year - 1)
        p["following"] = p["first"].replace(year=lo.year + 1)
    return page(
        r,
        "finance",
        "Finances",
        "finance",
        rows=ledger_rows(entries),
        year=year,
        latest=latest,
        periods=periods,
        selected_period=lo,
        method=method,
        metrics=metrics,
        report_label=dict(Business.REPORTS)[method],
        **revenue,
        forecast=booking_forecast(stays(), today),
        current=lo <= today <= hi,
        **report,
        **p,
    )
