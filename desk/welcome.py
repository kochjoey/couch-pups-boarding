from django.contrib import messages
from django.db import transaction
from django.forms import modelformset_factory
from django.http import Http404
from django.shortcuts import redirect, render

from .forms import DailyUpdatesForm, HolidayForm, LateForm, SettingsForm
from .models import Factor, Holiday, LateRule

STEPS = [
    (
        "Your business",
        "What should clients see?",
        "Use the name you want on intake forms and invoices. Confirm the time zone for your calendar and daily care.",
        "name zone",
    ),
    (
        "Hours & capacity",
        "Plan your boarding day",
        "Set your usual hours or leave them blank. You can still save bookings outside these hours after a warning.",
        "business_opens pickup_closes opens closes daycare_opens daycare_closes capacity",
    ),
    (
        "Rates",
        "What do you charge?",
        "Enter prices per dog in USD. Leave unused services, holiday rates and deposits blank.",
        "rate daycare holiday deposit day_deposit",
    ),
    (
        "Discounts",
        "Do you offer discounts?",
        "All discounts are optional. For a long-stay discount, enter the first qualifying number of nights.",
        "minimum discount extra day_extra combination",
    ),
    (
        "Holidays",
        "Which nights use holiday pricing?",
        "Add date ranges for your holiday rate, or continue without any special dates.",
        "",
    ),
    (
        "Review",
        "Ready to open your dashboard?",
        "Review your choices. You can change everything later in Settings.",
        "",
    ),
]


FeeForms = modelformset_factory(LateRule, form=LateForm, extra=0, can_delete=True)


class StepForm(SettingsForm):
    def __init__(self, *args, step, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields = {k: self.fields[k] for k in STEPS[step - 1][3].split()}
        if (
            step == 1
            and self.instance.setup_step == 1
            and self.instance.name == "Couch Pups Boarding"
        ):
            self.initial["name"] = ""
        for k in (
            "rate",
            "daycare",
            "holiday",
            "deposit",
            "day_deposit",
            "extra",
            "day_extra",
            "discount",
        ):
            if k in self.fields:
                self.fields[k].required = False
                if not self.initial.get(k):
                    self.initial[k] = None
        if step == 4:
            self.fields["combination"].choices = [("", "Choose a policy")] + list(
                self.fields["combination"].choices
            )
            self.fields["combination"].required = False
            if not (self.instance.extra and self.instance.discount):
                self.initial["combination"] = ""

    def clean(self):
        c = super().clean()
        for k in (
            "rate",
            "daycare",
            "holiday",
            "deposit",
            "day_deposit",
            "extra",
            "day_extra",
            "discount",
        ):
            if k in c and c[k] is None:
                c[k] = 0
        if "combination" in c and not c["combination"]:
            if c.get("discount") and c.get("extra"):
                self.add_error(
                    "combination", "Choose how the two discounts work together."
                )
            else:
                c["combination"] = self.instance.combination
        return c


@transaction.atomic
def welcome(r, step):
    if not 1 <= step <= len(STEPS):
        raise Http404
    label, title, description, fields = STEPS[step - 1]
    action = r.POST.get("action")
    payload = r.POST if r.method == "POST" else None
    form = StepForm(payload, instance=r.biz, step=step) if fields else None
    fees = FeeForms(payload, prefix="fees") if step == 2 else None
    updates_form = DailyUpdatesForm(
        payload if step == 2 and "daily_updates" in r.POST else None, instance=r.biz
    )
    holiday = HolidayForm(payload if action == "holiday" else None)
    if payload is not None:
        if step == 5 and action == "holiday":
            if holiday.is_valid():
                holiday.save()
                messages.success(r, "Saved. Add another or continue.")
                return redirect("/welcome/5/")
        elif step == 5 and action == "remove-holiday":
            Holiday.objects.filter(pk=r.POST.get("pk")).delete()
            return redirect("/welcome/5/")
        elif action == "next" and all(
            [
                form is None or form.is_valid(),
                fees is None or fees.is_valid(),
                not updates_form.is_bound or updates_form.is_valid(),
            ]
        ):
            if fees is not None:
                fees.save()
            if form:
                form.save(commit=False)
            r.biz.setup_step = step + 1 if step < len(STEPS) else 0
            r.biz.save()
            if not r.biz.setup_step:
                messages.success(
                    r,
                    "Setup complete. Add your first owner or create a client intake link.",
                )
                return redirect("/")
            return redirect(f"/welcome/{step + 1}/")
    return render(
        r,
        "welcome.html",
        dict(
            form=form,
            step=step,
            steps=STEPS,
            title=title,
            description=description,
            label=label,
            fees=fees,
            updates_form=updates_form,
            dropoff=r.biz.hours_label(),
            daycare_hours=r.biz.hours_label(service="Daycare")
            if r.biz.daycare_opens or r.biz.daycare_closes
            else "",
            holiday=holiday,
            rules=LateRule.objects.all(),
            dates=Holiday.objects.all(),
            secure=Factor.objects.filter(user=r.user).exists(),
            business=r.biz,
            back=step - 1,
        ),
    )
