import uuid
from datetime import time, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.contrib.auth.models import User
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models as m
from django.utils import timezone


def money(label, default=0, **kwargs):
    return m.DecimalField(
        label,
        max_digits=10,
        decimal_places=2,
        default=default,
        validators=[MinValueValidator(0)],
        **kwargs,
    )


def percent(label, default):
    return m.DecimalField(
        label,
        max_digits=5,
        decimal_places=2,
        default=default,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )


def cents(value):
    return Decimal(value).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)


class Business(m.Model):
    setup_step = m.PositiveSmallIntegerField(default=1, editable=False)
    capacity = m.PositiveSmallIntegerField(
        "On-site dog limit",
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        help_text="Boarding and daycare combined. Leave blank to disable warnings.",
    )
    name = m.CharField("Business name", default="Couch Pups Boarding", max_length=80)
    zone = m.CharField("Time zone", max_length=80, default="UTC")
    business_opens = m.TimeField("Business opens", null=True, blank=True)
    pickup_closes = m.TimeField(
        "Pickup by",
        null=True,
        blank=True,
        help_text="New bookings use this time. Clients can pick up earlier, starting at opening time.",
    )
    opens = m.TimeField(
        "Earliest drop-off",
        null=True,
        blank=True,
        help_text="Leave blank if drop-offs start when you open.",
    )
    closes = m.TimeField("Latest drop-off", null=True, blank=True)
    daycare_opens = m.TimeField(
        "Daycare opens",
        null=True,
        blank=True,
        help_text="Leave both daycare times blank to use standard hours.",
    )
    daycare_closes = m.TimeField(
        "Daycare pickup by",
        null=True,
        blank=True,
        help_text="Applies to daycare only. Late fees are set separately.",
    )
    daily_updates = m.CharField(
        "Daily updates for owners",
        max_length=12,
        choices=[
            ("reminders", "Show reminders on the dashboard and in Daily care"),
            ("manual", "Track updates in Daily care only"),
            ("off", "We don’t offer daily updates"),
        ],
        default="reminders",
    )
    breakfast_cutoff = m.TimeField(
        "Breakfast cutoff",
        null=True,
        blank=True,
        help_text="Skip breakfast on arrival day for drop-offs after this time. Leave blank to include all dogs.",
    )
    daycare = money("Daycare rate per dog ($)", 0)
    rate = money("Nightly rate per dog ($)", 0)
    holiday = money("Holiday rate per dog ($)", 0)
    minimum = m.PositiveSmallIntegerField(
        "Minimum nights for discount",
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
    )
    discount = percent("Long-stay discount (%)", 0)
    deposit = percent("Boarding deposit (%)", 0)

    day_deposit = percent("Daycare deposit (%)", 0)
    extra = percent("Additional dogs • boarding (%)", 0)
    day_extra = percent("Additional dogs • daycare (%)", 0)
    combination = m.CharField(
        "When both discounts apply",
        max_length=12,
        default="best",
        choices=[
            ("best", "Use only the better discount"),
            ("sequential", "Apply one after the other"),
            ("add", "Add together, up to 100%"),
        ],
    )

    REPORTS = [
        ("cash", "Cash received"),
        ("earned", "Earned revenue"),
        ("projected", "Remaining projected revenue"),
        ("total", "Total projected revenue"),
    ]
    reporting_method = m.CharField(
        "Preferred reporting method", max_length=12, choices=REPORTS, default="cash"
    )

    def hours(self, pickup=False, service="Boarding"):
        if service == "Daycare" and (self.daycare_opens or self.daycare_closes):
            return self.daycare_opens or self.business_opens, self.daycare_closes
        if pickup:
            return self.business_opens, self.pickup_closes
        return self.opens or self.business_opens, self.closes

    def hours_label(self, pickup=False, service="Boarding"):
        start, end = self.hours(pickup, service)

        def clock(t):
            return t.strftime("%I:%M %p").lstrip("0")

        if start and end:
            return f"{clock(start)} – {clock(end)}"
        if start:
            return f"from {clock(start)}"
        if end:
            return f"until {clock(end)}"
        return ""

    def outside_hours(self, value, pickup=False, service="Boarding"):
        start, end = self.hours(pickup, service)
        return bool(value and ((start and value < start) or (end and value > end)))

    def hours_warning(self, pickup=False, service="Boarding"):
        label = "pickup" if pickup else "drop-off"
        return f"Outside usual {label} hours ({self.hours_label(pickup, service)})."


SERVICES = [("Boarding", "Overnight boarding"), ("Daycare", "Daycare")]


class LateRule(m.Model):
    service = m.CharField(max_length=16, choices=SERVICES, default="Boarding")
    cutoff = m.TimeField("Charge after")
    amount = money("Fee ($)")
    per_dog = m.BooleanField("Charge per dog (uncheck for per booking)", default=True)

    class Meta:
        ordering = ["service", "cutoff"]
        unique_together = ("service", "cutoff")


class Holiday(m.Model):
    name = m.CharField(max_length=100)
    start = m.DateField("First holiday night")
    end = m.DateField("Last holiday night")

    class Meta:
        ordering = ["start"]


class NamedProfile(m.Model):
    first_name = m.CharField(max_length=120)
    last_name = m.CharField(max_length=120, blank=True)

    class Meta:
        abstract = True
        ordering = ["first_name", "last_name"]

    @property
    def name(self):
        return f"{self.first_name} {self.last_name}".strip()


class Owner(NamedProfile):
    phone = m.CharField(max_length=50)
    email = m.EmailField(blank=True)
    address = m.CharField(max_length=250, blank=True)
    emergency = m.CharField("Emergency contact name", max_length=120, blank=True)
    emergency_phone = m.CharField("Emergency phone", max_length=50, blank=True)

    @property
    def available_credit(self):
        return sum((row.amount for row in self.credits.all()), Decimal("0.00"))

    def __str__(self):
        return f"{self.name} · {self.phone}"


class ProfileManager(m.Manager):
    def get_queryset(self):
        return super().get_queryset().defer("photo")


class Dog(NamedProfile):
    objects = ProfileManager()
    has_photo = m.BooleanField(default=False, editable=False)

    def save(self, *args, **kwargs):
        if "photo" not in self.get_deferred_fields():
            self.has_photo = bool(self.photo)
        super().save(*args, **kwargs)

    owner = m.ForeignKey(Owner, on_delete=m.PROTECT, related_name="dogs")
    co_owner = m.ForeignKey(
        Owner, on_delete=m.SET_NULL, related_name="shared_dogs", null=True, blank=True
    )
    breed = m.CharField(max_length=100, blank=True)
    dob = m.DateField("Date of birth", null=True, blank=True)
    weight = m.DecimalField(
        "Weight (lb)",
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    sex = m.CharField(
        max_length=10, choices=[("Female", "Female"), ("Male", "Male")], blank=True
    )
    fixed = m.BooleanField("Spayed or neutered", default=False)
    feeding = m.TextField("Feeding instructions", blank=True)
    allergies = m.TextField(blank=True)
    vet = m.CharField("Veterinarian", max_length=120, blank=True)
    vet_phone = m.CharField("Vet phone", max_length=50, blank=True)
    medical = m.TextField("Medical notes", blank=True)
    meds = m.TextField("Medications", blank=True)
    notes = m.TextField("Special instructions", blank=True)
    photo = m.BinaryField(blank=True, default=bytes)

    def __str__(self):
        return f"{self.name} · {self.owner.name}"

    @property
    def age(self):
        if not self.dob:
            return "Age unknown"
        d = timezone.localdate()
        months = (
            (d.year - self.dob.year) * 12
            + d.month
            - self.dob.month
            - (d.day < self.dob.day)
        )
        if months < 1:
            return "Under 1 month"
        if months < 12:
            return f"{months} mo"
        return f"{months // 12} yr"


class Stay(m.Model):
    service = m.CharField(max_length=16, default="Boarding", choices=SERVICES)
    dogs = m.ManyToManyField(Dog, related_name="stays")
    start = m.DateField("Check-in")
    arrival = m.TimeField("Drop-off time", default="09:00")
    end = m.DateField("Check-out")
    departure = m.TimeField("Pickup time")
    actual = m.TimeField("Actual pickup time", blank=True, null=True)
    late = money("Late pickup")
    fee = money("Additional fees ($)")
    fee_note = m.CharField("Fee details", max_length=200, blank=True)
    notes = m.TextField(blank=True)
    status = m.CharField(
        max_length=16,
        default="Booked",
        choices=[(x, x) for x in ["Booked", "Checked in", "Completed", "Cancelled"]],
    )
    rates = m.JSONField(default=dict)
    subtotal = money("Room charges")
    extra_savings = money("Additional dogs")
    savings = money("Discount")
    total = money("Total")
    due = money("Deposit")

    class Meta:
        ordering = ["start", "arrival"]

    @property
    def names(self):
        return ", ".join(d.name for d in self.dogs.all())

    @property
    def nights(self):
        return (self.end - self.start).days

    @property
    def paid(self):
        return sum((p.signed for p in self.entries.all()), Decimal("0.00"))

    @property
    def tips(self):
        return sum((p.signed_tip for p in self.entries.all()), Decimal("0.00"))

    @property
    def received(self):
        return self.paid + self.tips

    @property
    def credit_applied(self):
        return -sum((row.amount for row in self.credits.all()), Decimal("0.00"))

    @property
    def balance(self):
        return (
            (self.total if self.status != "Cancelled" else Decimal(0))
            - self.paid
            - self.credit_applied
        )

    @property
    def deposit_received(self):
        """Only the net booking amount counts. A tip cannot confirm a deposit."""
        tagged = sum(
            (
                entry.signed
                for entry in self.entries.all()
                if entry.category.strip().casefold() == "deposit"
            ),
            Decimal("0.00"),
        )
        # A general refund can also return the last of the money on this stay.
        return max(Decimal(0), min(tagged, self.paid))

    @property
    def deposit_left(self):
        if self.status == "Cancelled" or not self.due or self.deposit_received:
            return Decimal("0.00")
        return max(Decimal(0), min(self.balance, self.due - self.paid))

    def late_fee(self, pickup):
        # Rules are captured in ascending order. Charge the last matching tier only.
        for rule in reversed(self.rates["late"]):
            if pickup > time.fromisoformat(rule["after"]):
                return cents(
                    Decimal(rule["amount"])
                    * (self.rates["count"] if rule["per_dog"] else 1)
                )
        return Decimal("0.00")

    def snapshot(self, business, count):
        day = self.service == "Daycare"
        holidays = []
        if not day:
            intervals = Holiday.objects.filter(start__lt=self.end, end__gte=self.start)
            for h in intervals:
                night = max(h.start, self.start)
                while night < self.end and night <= h.end:
                    holidays.append(night.isoformat())
                    night += timedelta(days=1)
        rules = LateRule.objects.filter(service=self.service)
        return dict(
            normal=str(business.daycare if day else business.rate),
            special=str(business.holiday or business.rate),
            days=len(holidays),
            holiday_dates=holidays,
            count=count,
            discount=str(
                business.discount
                if not day and business.minimum and self.nights >= business.minimum
                else 0
            ),
            deposit=str(business.day_deposit if day else business.deposit),
            extra=str(business.day_extra if day else business.extra),
            combination=business.combination,
            late=[
                dict(
                    after=str(rule.cutoff),
                    amount=str(rule.amount),
                    per_dog=rule.per_dog,
                )
                for rule in rules
            ],
        )

    def price(self, business, count, refresh=True):
        if refresh:
            self.rates = self.snapshot(business, count)
        r = self.rates
        units = 1 if self.service == "Daycare" else self.nights
        unit = (units - r["days"]) * Decimal(r["normal"]) + r["days"] * Decimal(
            r["special"]
        )
        self.subtotal = cents(count * unit)
        long = Decimal(r["discount"]) / 100
        extra = Decimal(r["extra"]) / 100
        # Only the incremental saving is allocated to the additional-dog line.
        if r["combination"] == "best":
            extra = max(Decimal(0), extra - long)
        elif r["combination"] == "sequential":
            extra *= 1 - long
        else:
            extra = min(extra, 1 - long)
        self.savings = cents(self.subtotal * long)
        self.extra_savings = min(
            self.subtotal - self.savings, cents((count - 1) * unit * extra)
        )
        base = self.subtotal - self.savings - self.extra_savings + self.fee
        self.late = self.late_fee(self.actual or self.departure)
        self.total = base + self.late
        # Later pickup changes the final charge, never the original deposit request.
        self.due = cents(
            (base + self.late_fee(self.departure)) * Decimal(r["deposit"]) / 100
        )


class Meet(m.Model):
    dog = m.ForeignKey(Dog, on_delete=m.PROTECT)
    day = m.DateField("Meeting date")
    time = m.TimeField("Meeting time")
    completed = m.BooleanField(default=False, db_default=False, editable=False)
    start = m.DateField("Requested check-in", blank=True, null=True)
    end = m.DateField("Requested check-out", blank=True, null=True)
    notes = m.TextField(blank=True)

    class Meta:
        ordering = ["day", "time"]


class OwnerCredit(m.Model):
    """Noncash ledger. Issues and returns add value, uses and corrections subtract it."""

    owner = m.ForeignKey(Owner, on_delete=m.PROTECT, related_name="credits")
    stay = m.ForeignKey(Stay, on_delete=m.PROTECT, null=True, related_name="credits")
    amount = m.DecimalField(max_digits=10, decimal_places=2)
    note = m.CharField(max_length=250, blank=True)
    recorded_by = m.ForeignKey(User, on_delete=m.SET_NULL, null=True)
    created = m.DateTimeField(auto_now_add=True)
    request_id = m.UUIDField(default=uuid.uuid4, unique=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            m.CheckConstraint(condition=~m.Q(amount=0), name="credit_nonzero")
        ]

    @property
    def description(self):
        if self.stay_id:
            return (
                "Returned after undoing checkout"
                if self.amount > 0
                else "Applied at checkout"
            )
        return "Credit issued" if self.amount > 0 else "Credit reduced"


class DaycarePayment(m.Model):
    """One payment, with the money held only in its per-booking entries."""

    owner = m.ForeignKey(Owner, on_delete=m.PROTECT)
    recorded_by = m.ForeignKey(User, on_delete=m.SET_NULL, null=True)
    request_id = m.UUIDField(default=uuid.uuid4, unique=True)


class Entry(m.Model):
    batch = m.ForeignKey(
        DaycarePayment,
        on_delete=m.PROTECT,
        related_name="entries",
        null=True,
        blank=True,
    )
    stay = m.ForeignKey(
        Stay, on_delete=m.PROTECT, related_name="entries", blank=True, null=True
    )
    kind = m.CharField(
        max_length=16,
        choices=[(x, x) for x in ["Payment", "Refund", "Expense", "Other income"]],
    )
    day = m.DateField("Transaction date", default=timezone.localdate)
    amount = money("Amount ($)")
    tip = money("Tip ($)", blank=True, db_default=0)
    method = m.CharField("Payment method", max_length=60, blank=True)
    category = m.CharField(max_length=80, blank=True)
    notes = m.CharField("Description", max_length=250, blank=True)

    class Meta:
        ordering = ["-day", "-id"]

    @property
    def signed_tip(self):
        return -self.tip if self.kind == "Refund" else self.tip

    @property
    def cash_flow(self):
        return self.signed + self.signed_tip

    @property
    def signed(self):
        return -self.amount if self.kind in ("Expense", "Refund") else self.amount


class ExpenseReceipt(m.Model):
    entry = m.ForeignKey(Entry, on_delete=m.CASCADE, related_name="receipts")
    is_pdf = m.BooleanField()
    content = m.BinaryField()

    class Meta:
        ordering = ["pk"]


TASKS = {"am": "Breakfast", "pm": "Dinner", "update": "Daily update"}


class Care(m.Model):
    dog = m.ForeignKey(Dog, on_delete=m.CASCADE)
    day = m.DateField()
    task = m.CharField(max_length=12)
    at = m.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("day", "dog", "task")


class Invite(m.Model):
    created = m.DateTimeField(auto_now_add=True)
    used = m.BooleanField(default=False)
    nonce = m.CharField(max_length=80, unique=True)
    owner = m.ForeignKey(Owner, null=True, on_delete=m.CASCADE)


class Factor(m.Model):
    user = m.OneToOneField(User, on_delete=m.CASCADE)
    secret = m.CharField(max_length=64)
    last = m.BigIntegerField(default=0)


class Attempt(m.Model):
    key = m.CharField(max_length=64, db_index=True)
    at = m.DateTimeField(auto_now_add=True)


class Vaccine(m.Model):
    dog = m.ForeignKey(Dog, related_name="vaccines", on_delete=m.CASCADE)
    name = m.CharField("Vaccine", max_length=100)
    expires = m.DateField("Valid through")
    notes = m.CharField("Record notes", max_length=300, blank=True)

    class Meta:
        ordering = ["expires"]
        unique_together = ("dog", "name")

    @property
    def status(self):
        days = (self.expires - timezone.localdate()).days
        return (
            "Expired"
            if days < 0
            else "Expires today"
            if not days
            else "Due soon"
            if days <= 30
            else "Current"
        )


class Medication(m.Model):
    dog = m.ForeignKey(Dog, related_name="schedule", on_delete=m.CASCADE)
    name = m.CharField("Medication", max_length=100)
    instructions = m.CharField(
        "Dose and instructions from owner or vet", max_length=350
    )
    scheduled = m.TimeField("Daily time")
    begins = m.DateField("First day", default=timezone.localdate)
    ends = m.DateField("Last day", blank=True, null=True)
    active = m.BooleanField("Active", default=True)

    class Meta:
        ordering = ["scheduled", "dog__first_name", "dog__last_name"]
        unique_together = ("dog", "name", "scheduled", "begins")


class Dose(m.Model):
    medication = m.ForeignKey(Medication, on_delete=m.PROTECT, related_name="log")
    day = m.DateField()
    scheduled = m.TimeField()
    description = m.CharField(max_length=500)
    action = m.CharField(max_length=12)
    note = m.CharField(max_length=300, blank=True)
    user = m.ForeignKey(User, on_delete=m.PROTECT)
    at = m.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]
        indexes = [m.Index(fields=["day", "medication"])]


class Dashboard(m.Model):
    CHART_TYPES = (("bar", "Bar"), ("line", "Line"))
    chart_type = m.CharField(max_length=4, choices=CHART_TYPES, default="bar")
    THEMES = (("light", "Light"), ("dark", "Dark"), ("system", "System"))
    theme = m.CharField(max_length=6, choices=THEMES, default="system")
    user = m.OneToOneField(User, on_delete=m.CASCADE)
    schedule = m.BooleanField("Today’s schedule", default=True)
    rounds = m.BooleanField("Daily care", default=True)
    gallery = m.BooleanField("Currently here", default=True)
    arrivals = m.BooleanField("Upcoming check-ins", default=True)
    departures = m.BooleanField("Upcoming check-outs", default=False)
    meetings = m.BooleanField("Upcoming meet & greets", default=False)
    payments = m.BooleanField("Payment summary", default=False)
    calendar = m.BooleanField("Monthly calendar", default=False)
    collections = m.BooleanField("Unpaid after checkout", default=True)
    section_order = m.JSONField(default=list, blank=True)
    compact_care = m.BooleanField(default=False)
    arrivals_days = m.PositiveSmallIntegerField(default=14)
    departures_days = m.PositiveSmallIntegerField(default=14)
    meetings_days = m.PositiveSmallIntegerField(default=14)


class NotificationState(m.Model):
    """No row means unread. The live booking or capacity rule supplies the content."""

    user = m.ForeignKey(User, on_delete=m.CASCADE)
    key = m.CharField(max_length=128)
    cleared = m.BooleanField(default=False)

    class Meta:
        unique_together = ("user", "key")
