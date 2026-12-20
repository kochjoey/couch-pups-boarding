from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.forms import SetPasswordForm, UsernameField
from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .models import Factor
from .views import page

ROLES = (("care", "Care"), ("coordinator", "Coordinator"))


class EmployeeForm(forms.ModelForm):
    role = forms.ChoiceField(choices=ROLES)

    class Meta:
        model = User
        fields = ["username"]
        field_classes = {"username": UsernameField}
        help_texts = {"username": ""}

    def clean_username(self):
        username = self.cleaned_data["username"]
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("That username is already taken.")
        return username


def invite(r, employee):
    # Rotating the unusable password invalidates older links and sessions.
    employee.set_unusable_password()
    employee.is_active = True
    employee.save()
    r.session["new_employee"] = employee.pk
    return redirect("/team/")


@transaction.atomic
def members(r):
    form = EmployeeForm(r.POST if r.method == "POST" else None)
    if r.method == "POST" and form.is_valid():
        employee = form.save(commit=False)
        employee.is_staff = form.cleaned_data["role"] == "coordinator"
        return invite(r, employee)
    invited = r.session.pop("new_employee", None)
    link = recipient = None
    people = list(User.objects.order_by("-is_superuser", "username"))
    secure = set(Factor.objects.values_list("user_id", flat=True))
    for employee in people:
        employee.secured = employee.pk in secure
        if (
            employee.pk == invited
            and employee.is_active
            and not employee.has_usable_password()
        ):
            token = default_token_generator.make_token(employee)
            link = f"{settings.PUBLIC_URL}/join/{employee.pk}/{token}/"
            recipient = employee
    return page(
        r,
        "team",
        "Team",
        "team",
        people=people,
        form=form,
        link=link,
        recipient=recipient,
    )


@require_POST
@transaction.atomic
def change(r, pk):
    employee = get_object_or_404(User, pk=pk, is_superuser=False)
    action = r.POST.get("action")
    if action == "disable":
        employee.is_active = False
        employee.set_unusable_password()
        employee.save(update_fields=["is_active", "password"])
        messages.success(r, "Access disabled. Send a new invitation to restore access.")
    elif action == "invite" and not employee.has_usable_password():
        return invite(r, employee)
    elif action == "role" and r.POST.get("role") in dict(ROLES):
        employee.is_staff = r.POST["role"] == "coordinator"
        employee.save(update_fields=["is_staff"])
        messages.success(r, "Role updated.")
    else:
        messages.error(r, "Check the account and try again.")
    return redirect("/team/")


@transaction.atomic
def join(r, pk, token):
    if r.user.is_authenticated:
        return redirect("/")
    employee = User.objects.filter(pk=pk, is_active=True, is_superuser=False).first()
    if (
        not employee
        or employee.has_usable_password()
        or not default_token_generator.check_token(employee, token)
    ):
        return render(r, "join.html", status=400)
    form = SetPasswordForm(employee, r.POST if r.method == "POST" else None)
    form.fields["new_password2"].help_text = ""
    if r.method == "POST" and form.is_valid():
        form.save()
        return redirect("/login/")
    return render(r, "join.html", {"form": form, "employee": employee})
