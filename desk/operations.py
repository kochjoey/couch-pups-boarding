from collections import defaultdict
from datetime import datetime, time, timedelta

from django import forms
from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q, prefetch_related_objects
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import ModelForm
from .models import Dog, Dose, Medication, Stay, Vaccine


def peaks(first, last, proposed=None, count=0):
    """Maximum concurrent dogs on each local date, using half-open time ranges."""
    start = datetime.combine(first, time.min)
    end = datetime.combine(last, time.max)
    query = Stay.objects.filter(start__lte=last, end__gte=first).exclude(
        status="Cancelled"
    )
    if proposed:
        start = datetime.combine(first, proposed.arrival)
        end = datetime.combine(last, proposed.departure)
        query = query.exclude(pk=proposed.pk)
    events = defaultdict(int)
    for stay in query.annotate(size=Count("dogs")):
        a = max(start, datetime.combine(stay.start, stay.arrival))
        b = min(end, datetime.combine(stay.end, stay.actual or stay.departure))
        if a < b:
            events[a] += stay.size
            events[b] -= stay.size
    # Add a midnight boundary so stays spanning a day with no events still count.
    for i in range((last - first).days + 1):
        events[datetime.combine(first + timedelta(days=i), time.min)] += 0
    result = defaultdict(int)
    load = count
    for at, change in sorted(events.items()):
        load += change
        result[at.date()] = max(result[at.date()], load)
    return result


def booking_alerts(biz, stay, dogs, *, visits=None, include_vaccines=True):
    if stay.status in ("Completed", "Cancelled"):
        return []
    alerts = []
    if biz.outside_hours(stay.arrival, service=stay.service):
        alerts.append(biz.hours_warning(service=stay.service))
    if biz.outside_hours(stay.departure, pickup=True, service=stay.service):
        alerts.append(biz.hours_warning(pickup=True, service=stay.service))
    # Same dogs and times for each daycare visit, but capacity varies by date.
    visits = visits or [stay]
    if biz.capacity:
        for visit in visits:
            peak = peaks(visit.start, visit.end, visit, len(dogs))
            worst = max(peak, key=peak.get)
            if peak[worst] > biz.capacity:
                alerts.append(
                    f"Over capacity on {worst:%b %d, %Y} · {peak[worst]} dogs overlap (limit {biz.capacity})."
                )
    if include_vaccines:
        alerts.extend(vaccine_warnings(dogs, max(v.end for v in visits)))
    return alerts


def vaccine_warnings(dogs, through):
    alerts = []
    missing = []
    prefetch_related_objects(dogs, "vaccines")
    for dog in dogs:
        records = dog.vaccines.all()
        if not records:
            missing.append(dog.name)
        for vaccine in records:
            if vaccine.expires < through:
                alerts.append(
                    f"{dog.name} · {vaccine.name} valid through {vaccine.expires:%b %d, %Y}. Review before arrival."
                )
    if missing:
        alerts.append("No vaccination records for " + ", ".join(missing) + ".")
    return alerts


class VaccineForm(ModelForm):
    class Meta:
        model = Vaccine
        fields = ["name", "expires", "notes"]

    def clean_name(self):
        name = self.cleaned_data["name"]
        if (
            self.instance.dog.vaccines.filter(name__iexact=name)
            .exclude(pk=self.instance.pk)
            .exists()
        ):
            raise forms.ValidationError("Update the existing vaccine record.")
        return name


class MedicationForm(ModelForm):
    class Meta:
        model = Medication
        fields = ["name", "instructions", "scheduled", "begins", "ends", "active"]

    def clean(self):
        c = super().clean()
        if c.get("begins") and c.get("ends") and c["ends"] < c["begins"]:
            self.add_error("ends", "Last day must be on or after the first day.")
        if c.get("active") and c.get("begins") and c.get("scheduled") and c.get("name"):
            conflicts = (
                self.instance.dog.schedule.filter(
                    active=True, name__iexact=c["name"], scheduled=c["scheduled"]
                )
                .exclude(pk=self.instance.pk)
                .filter(Q(ends__isnull=True) | Q(ends__gte=c["begins"]))
            )
            if c.get("ends"):
                conflicts = conflicts.filter(begins__lte=c["ends"])
            if conflicts.exists():
                self.add_error(
                    "scheduled",
                    "An overlapping schedule already exists for this medication and time.",
                )
        if (
            all(c.get(k) for k in ("name", "scheduled", "begins"))
            and self.instance.dog.schedule.filter(
                name=c["name"], scheduled=c["scheduled"], begins=c["begins"]
            )
            .exclude(pk=self.instance.pk)
            .exists()
        ):
            self.add_error("name", "Edit the existing schedule.")
        return c


@transaction.atomic
def record(r, dog_id, kind, pk=None):
    dog = get_object_or_404(Dog, pk=dog_id)
    model, formtype = (
        (Vaccine, VaccineForm) if kind == "vaccine" else (Medication, MedicationForm)
    )
    item = get_object_or_404(model, pk=pk, dog=dog) if pk else model(dog=dog)
    if r.method == "POST" and pk and r.POST.get("remove"):
        if model is Medication:
            item.active = False
            item.save()
        else:
            item.delete()
        return redirect("dog", pk=dog.pk)
    form = formtype(r.POST or None, instance=item)
    if r.method == "POST" and form.is_valid():
        form.save()
        return redirect("dog", pk=dog.pk)
    return render(
        r,
        "record.html",
        dict(
            title=dog.name + " · " + kind,
            active="dogs",
            dog=dog,
            kind=kind,
            form=form,
            pk=pk,
        ),
    )


def health(r):
    today = timezone.localdate()
    records = Vaccine.objects.select_related("dog__owner")
    return render(
        r,
        "health.html",
        dict(
            title="Vaccinations",
            active="health",
            records=records,
            missing=Dog.objects.filter(vaccines__isnull=True),
            soon=records.filter(
                expires__range=(today, today + timedelta(days=30))
            ).count(),
            expired=records.filter(expires__lt=today).count(),
        ),
    )


def scheduled(dogs, day):
    return (
        Medication.objects.select_related("dog")
        .filter(dog__in=dogs, active=True, begins__lte=day)
        .filter(Q(ends__isnull=True) | Q(ends__gte=day))
    )


def checklist(dogs, day):
    latest = {}
    for log in Dose.objects.filter(day=day, medication__dog__in=dogs).select_related(
        "user"
    ):
        latest.setdefault(log.medication_id, log)
    now = timezone.localtime()
    rows = list(scheduled(dogs, day))
    pending = upcoming = 0
    refresh = None
    for med in rows:
        med.latest = latest.get(med.pk)
        med.pending = not med.latest or med.latest.action == "Corrected"
        med.upcoming = med.pending and med.scheduled > now.time()
        if med.upcoming:
            upcoming += 1
            if refresh is None:  # Schedules are ordered by time.
                due = datetime.combine(day, med.scheduled, tzinfo=now.tzinfo)
                refresh = max(1, int(due.timestamp() - now.timestamp()) + 1)
        elif med.pending:
            pending += 1
    return dict(
        medications=rows,
        pending=pending,
        upcoming_doses=upcoming,
        handled_doses=len(rows) - pending - upcoming,
        scheduled_doses=len(rows),
        refresh_doses=refresh,
    )


@require_POST
@transaction.atomic
def dose(r, pk):
    day = timezone.localdate()
    dogs = Dog.objects.filter(stays__status="Checked in")
    med = get_object_or_404(scheduled(dogs, day), pk=pk)
    latest = med.log.filter(day=day).first()
    action = r.POST.get("action")
    note = r.POST.get("note", "").strip()
    pending = not latest or latest.action == "Corrected"
    if (
        r.POST.get("day") != str(day)
        or r.POST.get("version") != str(latest.pk if latest else 0)
        or r.POST.get("description")
        != f"{med.name} · {med.instructions} · {med.scheduled}"
    ):
        messages.error(
            r, "This checklist changed. Review the latest record before acting."
        )
    elif (
        action not in (["Given", "Skipped"] if pending else ["Corrected"])
        or len(note) > 300
        or (action != "Given" and not note)
    ):
        messages.error(r, "Enter a reason to skip or correct a record.")
    else:
        Dose.objects.create(
            medication=med,
            day=day,
            scheduled=med.scheduled,
            description=f"{med.name} · {med.instructions}",
            action=action,
            note=note,
            user=r.user,
        )
        messages.success(r, f"{med.dog.name} · {med.name} · {action}")
    return redirect("/care/#medications")


def invoice(r, pk):
    stay = get_object_or_404(
        Stay.objects.prefetch_related("dogs__owner", "entries", "credits"), pk=pk
    )
    return render(
        r,
        "invoice.html",
        dict(
            s=stay,
            owner=stay.dogs.all()[0].owner,
            title=f"Invoice {pk}",
            today=timezone.localdate(),
            credit=-stay.balance,
        ),
    )
