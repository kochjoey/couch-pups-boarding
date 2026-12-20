import io
import re
from datetime import date
from decimal import Decimal
from uuid import uuid4
from zoneinfo import available_timezones

from django import forms
from django.db.models import Q
from django.utils import timezone
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from .models import Business, Dog, Entry, Holiday, LateRule, Meet, Owner, Stay
from .phones import format_phone

# Decode only the primary photo. Portrait depth maps and auxiliary images are not used.
register_heif_opener(decode_threads=1, depth_images=False, aux_images=False)


class ModelForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field, forms.DateField):
                field.widget = forms.DateInput(
                    format="%Y-%m-%d", attrs={"type": "date"}
                )
            if isinstance(field, forms.TimeField):
                field.widget = forms.TimeInput(format="%H:%M", attrs={"type": "time"})
            if isinstance(field.widget, forms.Textarea):
                field.widget.attrs["rows"] = 3
                field.max_length = 4000
                field.widget.attrs["maxlength"] = 4000
            if (
                isinstance(field, forms.ModelChoiceField)
                and field.queryset.model == Dog
            ):
                field.queryset = field.queryset.select_related("owner")


class CurrencyField(forms.DecimalField):
    widget = forms.TextInput

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.widget.attrs.update(
            {"inputmode": "decimal", "data-usd": "", "placeholder": "$0.00"}
        )

    def to_python(self, value):
        if isinstance(value, str):
            value = value.strip()
            if value:
                match = re.fullmatch(
                    r"\$?\s*((?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{0,2})?|\.[0-9]{1,2})",
                    value,
                )
                if not match:
                    raise forms.ValidationError(
                        "Enter a dollar amount like $75 or $1,250.50."
                    )
                value = match[1].replace(",", "")
        return super().to_python(value)


class PhoneField(forms.CharField):
    def __init__(self, **kwargs):
        super().__init__(
            max_length=50, widget=forms.TextInput(attrs={"type": "tel"}), **kwargs
        )

    def to_python(self, value):
        return format_phone(super().to_python(value))


class ProfileForm(ModelForm):
    def sections(self):
        for title, names in self.groups:
            fields = [self[name] for name in names if name in self.fields]
            if fields:
                yield title, fields


class OwnerForm(ProfileForm):
    phone = PhoneField()
    emergency_phone = PhoneField(label="Emergency phone", required=False)
    groups = (
        ("Contact details", ("first_name", "last_name", "phone", "email", "address")),
        ("Emergency contact", ("emergency", "emergency_phone")),
    )

    class Meta:
        model = Owner
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and not self.instance.phone:
            self.fields["phone"].required = False


class Profile(ProfileForm):
    groups = (
        (
            "Dog details",
            (
                "owner",
                "co_owner",
                "first_name",
                "last_name",
                "breed",
                "dob",
                "weight",
                "sex",
                "fixed",
                "picture",
                "remove",
            ),
        ),
        ("Feeding & care", ("feeding", "allergies", "notes")),
        ("Veterinary care", ("vet", "vet_phone", "medical", "meds")),
    )
    vet_phone = PhoneField(label="Vet phone", required=False)

    picture = forms.FileField(
        label="Photo · JPG, PNG, WebP, HEIC or HEIF, up to 8 MB",
        required=False,
        widget=forms.FileInput(
            attrs={
                "accept": "image/jpeg,image/png,image/webp,image/heic,image/heif,.heic,.heif"
            }
        ),
    )

    class Meta:
        model = Dog
        exclude = ["owner", "co_owner", "photo"]

    def clean_dob(self):
        dob = self.cleaned_data["dob"]
        if dob and dob > timezone.localdate():
            raise forms.ValidationError("Choose a past date or today.")
        return dob

    def clean_picture(self):
        file = self.cleaned_data.get("picture")
        if not file:
            return
        if file.size > 8 * 1024**2:
            raise forms.ValidationError("Use an image under 8 MB.")
        self.instance.photo = normalized_jpeg(file, 1024, 86)


def normalized_jpeg(file, size, quality):
    try:
        with Image.open(file, formats=["JPEG", "PNG", "WEBP", "HEIF"]) as img:
            max_mp = 50 if img.format == "HEIF" else 20
            if img.width * img.height > max_mp * 1_000_000:
                raise forms.ValidationError(
                    f"Choose a photo up to {max_mp} megapixels."
                )
            img.thumbnail((size, size))
            result = io.BytesIO()
            image = ImageOps.exif_transpose(img)
            if "A" in image.getbands() or "transparency" in image.info:
                rgba = image.convert("RGBA")
                image = Image.new("RGB", image.size, "white")
                image.paste(rgba, mask=rgba.getchannel("A"))
            else:
                image = image.convert("RGB")
            image.info.clear()
            image.save(result, "JPEG", quality=quality)
            return result.getvalue()
    except (
        ValueError,
        OSError,
        Image.DecompressionBombError,
        SyntaxError,
        EOFError,
        RuntimeError,
    ):
        raise forms.ValidationError(
            "Choose a valid JPG, PNG, WebP, HEIC or HEIF photo."
        )


class DogForm(Profile):
    remove = forms.BooleanField(label="Remove current photo", required=False)

    class Meta(Profile.Meta):
        exclude = ["photo"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.has_photo:
            self.fields.pop("remove")
        ids = profile_ids([self["owner"].value()])
        self.selected_owner = Owner.objects.filter(pk__in=ids).first()
        secondary_ids = profile_ids([self["co_owner"].value()])
        self.selected_co_owner = Owner.objects.filter(pk__in=secondary_ids).first()
        if not self.is_bound and not self.instance.pk and self.selected_owner:
            self.initial["last_name"] = self.selected_owner.last_name

    def clean(self):
        c = super().clean()
        if c.get("remove"):
            self.instance.photo = b""
        if c.get("owner") and c.get("owner") == c.get("co_owner"):
            self.add_error(
                "co_owner", "Choose a different person or remove the second owner."
            )
        if (
            self.instance.pk
            and self.instance.owner_id != getattr(c.get("owner"), "id", None)
            and self.instance.stays.exists()
        ):
            self.add_error(
                "owner",
                "This dog has bookings. Keep the original owner to preserve billing history.",
            )
        return c


class Dates(ModelForm):
    def clean(self):
        c = super().clean()
        if c.get("end") and c.get("start") and c["end"] <= c["start"]:
            self.add_error("end", "Check-out must be after check-in.")
        return c


def show_hours(field, business, pickup=False, service="Boarding", prefix=""):
    start, end = business.hours(pickup, service)
    field.widget.attrs.update(
        {
            f"data-{prefix}earliest": start.strftime("%H:%M") if start else "",
            f"data-{prefix}latest": end.strftime("%H:%M") if end else "",
            f"data-{prefix}hours-warning": business.hours_warning(pickup, service)
            if start or end
            else "",
        }
    )


def profile_ids(values):
    return [int(v) for v in values if str(v).isdecimal() and len(str(v)) <= 18]


class StayForm(ModelForm):
    def __init__(self, *args, business, **kwargs):
        super().__init__(*args, **kwargs)
        service = self["service"].value()
        for name in ("arrival", "departure"):
            pickup = name == "departure"
            field = self.fields[name]
            show_hours(field, business, pickup, service)
            for option in ("Boarding", "Daycare"):
                show_hours(field, business, pickup, option, option.lower() + "-")
            if not self.instance.pk and not self.is_bound:
                self.initial[name] = business.hours(pickup, service)[int(pickup)]
                field.widget.attrs["data-prefill"] = "latest" if pickup else "earliest"
        if self.instance.pk:
            self.fields.pop("extra_dates")

    extra_dates = forms.CharField(
        required=False,
        max_length=1200,
        label="Additional daycare dates",
        help_text="Separate dates with commas, using YYYY-MM-DD.",
    )

    def clean_extra_dates(self):
        raw = self.cleaned_data.get("extra_dates", "")
        if not raw:
            return []
        if self.cleaned_data.get("service") != "Daycare":
            raise forms.ValidationError(
                "Additional dates are only available for new daycare bookings."
            )
        try:
            days = {date.fromisoformat(value.strip()) for value in raw.split(",")}
        except ValueError:
            raise forms.ValidationError("Choose valid daycare dates.") from None
        days.discard(self.cleaned_data.get("start"))
        if len(days) > 99:
            raise forms.ValidationError("Choose up to 100 days at a time.")
        return sorted(days)

    end = forms.DateField(label="Check-out", required=False)
    dogs = forms.ModelMultipleChoiceField(queryset=Dog.objects.all())

    def selected_dogs(self):
        # Use bound values even when an unrelated field fails validation.
        ids = self["dogs"].value() or []
        return self.fields["dogs"].queryset.filter(pk__in=profile_ids(ids))

    class Meta:
        model = Stay
        field_classes = {"fee": CurrencyField}
        fields = [
            "service",
            "dogs",
            "start",
            "arrival",
            "end",
            "departure",
            "extra_dates",
            "fee",
            "fee_note",
            "notes",
        ]

    def clean(self):
        c = super().clean()
        if c.get("service") == "Daycare":
            c["end"] = c.get("start")
            if (
                c.get("arrival")
                and c.get("departure")
                and c["arrival"] >= c["departure"]
            ):
                self.add_error(
                    "departure", "Pickup must follow drop-off on the same day."
                )
        elif not c.get("end") or c.get("start") and c["end"] <= c["start"]:
            self.add_error("end", "Choose a check-out date after check-in.")
        dogs = c.get("dogs")
        if dogs:
            if len(set(d.owner_id for d in dogs)) != 1:
                self.add_error("dogs", "Book each household separately.")
            if (
                self.instance.pk
                and (self.instance.entries.exists() or self.instance.credit_applied)
                and set(dogs) != set(self.instance.dogs.all())
            ):
                self.add_error(
                    "dogs", "Dogs cannot change once a payment has been recorded."
                )
            if all(c.get(k) for k in ("start", "end", "arrival", "departure")):

                def overlaps(start, end):
                    before_end = Q(start__lt=end) | Q(
                        start=end, arrival__lt=c["departure"]
                    )
                    after_start = Q(end__gt=start) | Q(
                        end=start, departure__gt=c["arrival"]
                    )
                    return before_end & after_start

                overlap = overlaps(c["start"], c["end"])
                for day in c.get("extra_dates", []):
                    overlap |= overlaps(day, day)
                conflict = (
                    Stay.objects.filter(overlap, dogs__in=dogs)
                    .exclude(pk=self.instance.pk)
                    .exclude(status="Cancelled")
                    .first()
                )
                if conflict:
                    self.add_error(
                        "dogs",
                        f"Overlaps a booking for {conflict.names} from {conflict.start} to {conflict.end}.",
                    )
                if (c["end"] - c["start"]).days > 366:
                    self.add_error("end", "Split stays longer than a year.")
        return c


class MeetForm(Dates):
    class Meta:
        model = Meet
        fields = "__all__"


PAYMENT_OPTIONS = {
    "method": ("Venmo", "Zelle", "Cash", "Card", "Check", "Bank transfer"),
    "category": (
        "Deposit",
        "Boarding",
        "Daycare",
        "Remaining balance",
        "Late pickup",
        "Additional fees",
        "Refund",
    ),
}


EXPENSE_CATEGORIES = (
    "Food & treats",
    "Toys & enrichment",
    "Beds & bedding",
    "Crates & equipment",
    "Cleaning & laundry",
    "Grooming supplies",
    "Veterinary care & medication",
    "Pet supplies",
    "Repairs & maintenance",
    "Rent",
    "Utilities",
    "Insurance",
    "Licenses & permits",
    "Payroll",
    "Contract labor",
    "Advertising & marketing",
    "Software & subscriptions",
    "Payment processing fees",
    "Office supplies",
    "Transportation",
    "Professional services",
    "Training & education",
)


class PaymentChoice(forms.MultiWidget):
    """Store a preset or a custom label in the same transaction field."""

    use_fieldset = False
    other = "__custom__"

    def __init__(self, name, field, options=None, *, booking=True):
        self.options = (
            options if options is not None else self.payment_options(name, booking)
        )
        choices = [
            ("", f"Select {name}"),
            *((v, v) for v in self.options),
            (self.other, "Other…"),
        ]
        label = f"Custom {name}"
        super().__init__(
            {
                "": forms.Select(choices=choices, attrs={"class": "payment-choice"}),
                "custom": forms.TextInput(
                    attrs={
                        "aria-label": label,
                        "placeholder": label,
                        "maxlength": field.max_length,
                    }
                ),
            }
        )

    @staticmethod
    def payment_options(name, booking):
        previous = (
            Entry.objects.filter(stay__isnull=not booking)
            .exclude(**{name: ""})
            .order_by(name)
            .values_list(name, flat=True)
            .distinct()
        )
        return dict.fromkeys([*PAYMENT_OPTIONS[name], *previous])

    def id_for_label(self, id_):
        return f"{id_}_0"

    def use_required_attribute(self, initial):
        # Only the selected input is required. The field validates the combined value.
        return False

    def decompress(self, value):
        if not value or value in self.options:
            return [value, ""]
        return [self.other, value]

    def value_from_datadict(self, data, files, name):
        choice, custom = super().value_from_datadict(data, files, name)
        return custom if choice == self.other else choice


class EntryForm(ModelForm):
    class Meta:
        model = Entry
        fields = ["kind", "day", "amount", "tip", "method", "category", "notes"]
        field_classes = {"amount": CurrencyField, "tip": CurrencyField}

    def __init__(self, *args, stay=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.stay = stay
        if "kind" in self.fields:
            kinds = ["Payment", "Refund"] if stay else ["Expense", "Other income"]
            self.fields["kind"].choices = [(k, k) for k in kinds]
        self.fields["method" if stay else "category"].required = True
        method = self.fields["method"]
        method.widget = PaymentChoice("method", method, booking=bool(stay))
        if stay:
            self.fields["category"].widget = PaymentChoice(
                "category", self.fields["category"]
            )
            self.fields["amount"].label = "Booking amount ($)"
            self.fields["amount"].help_text = "Exclude the tip. Enter 0 for a tip only."
            if not self.instance.tip:
                self.initial["tip"] = None
        else:
            self.fields.pop("tip")
            self.categories = {
                "Expense": list(EXPENSE_CATEGORIES),
                "Other income": ["Retail sales", "Service fees", "Reimbursements"],
            }
            previous = (
                Entry.objects.filter(stay=None, kind__in=self.categories)
                .exclude(category="")
                .order_by("category")
                .values_list("kind", "category")
                .distinct()
            )
            for kind, category in previous:
                self.categories[kind].append(category)
            for kind, options in self.categories.items():
                self.categories[kind] = sorted(dict.fromkeys(options), key=str.casefold)
            field = self.fields["category"]
            field.widget = PaymentChoice(
                "category", field, self.categories.get(self["kind"].value(), [])
            )
            self.fields["receipt"] = forms.FileField(
                required=False,
                label="Attach receipt",
                help_text="PDF, JPG, PNG, WebP, HEIC or HEIF up to 8 MB.",
                widget=forms.FileInput(
                    attrs={
                        "accept": "application/pdf,.pdf,image/jpeg,image/png,image/webp,image/heic,image/heif,.heic,.heif"
                    }
                ),
            )
            self.attachments = (
                list(self.instance.receipts.defer("content"))
                if self.instance.pk
                else []
            )
            if self.attachments:
                self.fields["remove_receipts"] = forms.MultipleChoiceField(
                    required=False,
                    choices=[(str(a.pk), a.pk) for a in self.attachments],
                    widget=forms.CheckboxSelectMultiple,
                )

    def clean_method(self):
        value = self.cleaned_data["method"]
        if (
            not value
            and self.data.get(self.add_prefix("method")) == PaymentChoice.other
        ):
            raise forms.ValidationError("Enter a custom method or clear the selection.")
        return value

    def clean_receipt(self):
        file = self.cleaned_data.get("receipt")
        if not file:
            return
        if self.cleaned_data.get("kind") != "Expense":
            raise forms.ValidationError("Receipts can only be attached to expenses.")
        if file.size > 8 * 1024**2:
            raise forms.ValidationError("Choose a receipt up to 8 MB.")
        header = file.read(5)
        file.seek(0)
        if header == b"%PDF-":
            content = file.read()
            if not content.rstrip().endswith(b"%%EOF"):
                raise forms.ValidationError("Choose a complete PDF file.")
            return {"is_pdf": True, "content": content}
        return {"is_pdf": False, "content": normalized_jpeg(file, 2600, 91)}

    def clean_category(self):
        value = self.cleaned_data["category"]
        if (
            self.instance.stay
            and self.data.get(self.add_prefix("category")) == PaymentChoice.other
            and not value
        ):
            raise forms.ValidationError(
                "Enter a custom category or select an existing one."
            )
        return value

    def clean_tip(self):
        return self.cleaned_data["tip"] or Decimal("0.00")

    def clean(self):
        c = super().clean()
        if c.get("kind") == "Other income" and any(
            str(a.pk) not in c.get("remove_receipts", []) for a in self.attachments
        ):
            self.add_error(
                "kind", "Remove attached receipts before switching to other income."
            )
        value = c.get("amount")
        tip = c.get("tip", 0)
        if c.get("day") and c["day"] > timezone.localdate():
            self.add_error("day", "Only record completed transactions.")
        if value is not None and value == 0 and not tip:
            self.add_error("amount", "Enter a positive amount.")
        stay = self.instance.stay
        if stay:
            paid = stay.paid - (self.instance.signed if self.instance.pk else 0)
            tips = stay.tips - (self.instance.signed_tip if self.instance.pk else 0)
            sign = -1 if c.get("kind") == "Refund" else 1
            if value is not None and paid + sign * value < 0:
                self.add_error("amount", "Refund exceeds payments.")
            if tips + sign * tip < 0:
                self.add_error("tip", "Refund exceeds tips.")
        return c


class DaycarePaymentForm(ModelForm):
    request_id = forms.UUIDField(initial=uuid4, widget=forms.HiddenInput)

    class Meta:
        model = Entry
        fields = ["day", "method", "amount", "tip", "notes"]
        labels = {"amount": "Payment before tip ($)"}
        field_classes = {"amount": CurrencyField, "tip": CurrencyField}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["method"].widget = PaymentChoice("method", self.fields["method"])
        self.fields["method"].required = True
        self.initial["tip"] = None
        self.initial["amount"] = None

    def clean_day(self):
        day = self.cleaned_data["day"]
        if day > timezone.localdate():
            raise forms.ValidationError("Only record completed transactions.")
        return day

    def clean_tip(self):
        return self.cleaned_data["tip"] or Decimal("0.00")


class OwnerCreditForm(forms.Form):
    request_id = forms.UUIDField(initial=uuid4, widget=forms.HiddenInput)
    action = forms.ChoiceField(
        choices=[("issue", "Add credit"), ("reduce", "Reduce unused credit")]
    )
    amount = CurrencyField(
        label="Amount ($)", min_value=Decimal("0.01"), max_digits=10, decimal_places=2
    )
    note = forms.CharField(
        label="Reason",
        max_length=250,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Optional for new credit"}),
    )

    def clean(self):
        data = super().clean()
        if data.get("action") == "reduce" and not data.get("note"):
            self.add_error("note", "Enter a reason for reducing the credit.")
        return data


class ApplyCreditForm(forms.Form):
    credit_amount = CurrencyField(
        label="Credit to use ($)",
        min_value=Decimal("0.01"),
        max_digits=10,
        decimal_places=2,
    )


class CheckoutPaymentForm(EntryForm):
    def __init__(self, *args, credit_used=0, **kwargs):
        self.credit_used = credit_used
        super().__init__(*args, **kwargs)

    class Meta(EntryForm.Meta):
        fields = ["amount", "tip", "method", "category"]

    def clean_category(self):
        return super().clean_category() or self.instance.stay.service

    def clean_amount(self):
        amount = self.cleaned_data["amount"]
        if amount > max(0, self.instance.stay.balance - self.credit_used):
            raise forms.ValidationError(
                "Enter up to the balance due. Put any tip in the tip field."
            )
        return amount


class SettingsForm(ModelForm):
    def clean(self):
        c = super().clean()
        if c.get("discount") and not c.get("minimum"):
            self.add_error("minimum", "Enter a minimum stay to receive the discount.")
        opening = c.get("business_opens")
        if opening and c.get("opens") and c["opens"] < opening:
            self.add_error("opens", "Drop-offs cannot start before the business opens.")
        for start, end in [
            (c.get("opens") or opening, "closes"),
            (opening, "pickup_closes"),
            (c.get("daycare_opens") or opening, "daycare_closes"),
        ]:
            if start and c.get(end) and c[end] <= start:
                self.add_error(end, "Choose a later time.")
        return c

    zone = forms.ChoiceField(
        label="Time zone",
        choices=[(x, x.replace("_", " ")) for x in sorted(available_timezones())],
    )

    class Meta:
        model = Business
        field_classes = {k: CurrencyField for k in ("rate", "holiday", "daycare")}
        # Keep the legacy cutoff stored, but breakfast starts after drop-off day.
        exclude = ("reporting_method", "breakfast_cutoff", "daily_updates")


class DailyUpdatesForm(ModelForm):
    class Meta:
        model = Business
        fields = ["daily_updates"]
        widgets = {"daily_updates": forms.RadioSelect}


class ReportingForm(ModelForm):
    class Meta:
        model = Business
        fields = ["reporting_method"]


class CheckoutForm(forms.Form):
    def __init__(self, *args, business=None, service="Boarding", **kwargs):
        super().__init__(*args, **kwargs)
        if business:
            show_hours(self.fields["pickup"], business, pickup=True, service=service)

    pickup = forms.TimeField(
        label="Actual pickup time",
        widget=forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
    )


class LateForm(ModelForm):
    class Meta:
        model = LateRule
        field_classes = {"amount": CurrencyField}
        fields = "__all__"


class HolidayForm(ModelForm):
    class Meta:
        model = Holiday
        fields = "__all__"

    def clean(self):
        c = super().clean()
        if c.get("start") and c.get("end"):
            if c["end"] < c["start"]:
                self.add_error("end", "End must be on or after start.")
            elif (
                Holiday.objects.filter(start__lte=c["end"], end__gte=c["start"])
                .exclude(pk=self.instance.pk)
                .exists()
            ):
                self.add_error("start", "Holiday dates overlap.")
        return c
