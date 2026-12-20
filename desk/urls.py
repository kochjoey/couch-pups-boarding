from django.urls import path

from . import access as a
from . import operations as op
from . import team
from . import views as v
from .notifications import notifications
from .versioning import maintenance
from .welcome import welcome

urlpatterns = [
    path("welcome/<int:step>/", welcome),
    path("maintenance/", maintenance),
    path("vaccinations/", op.health),
    path("dose/<int:pk>/", op.dose),
    path("stay/<int:pk>/invoice/", op.invoice),
    path("", v.home),
    path("setup/", a.setup),
    path("login/", a.signin),
    path("logout/", a.signout),
    path("security/", a.security),
    path("team/", team.members),
    path("team/<int:pk>/", team.change),
    path("join/<int:pk>/<slug:token>/", team.join),
    path("dashboard/customize/", v.customize),
    path("meet/<int:pk>/", v.meeting, name="meet"),
    path("notifications/", notifications),
    path("care/", v.care),
    path("care/<int:pk>/<slug:task>/", v.tick),
    path("calendar/", v.schedule),
    path("meet/<int:pk>/completion/", v.meeting_completion),
    path("stay/dogs/", v.booking_dogs),
    path("stay/vaccines/", v.booking_vaccines),
    path("dog/owners/", v.dog_owners),
    path("dog/owners/new/", v.create_dog_owner),
    path("settings/", v.preferences),
    path("settings/appearance/", v.appearance),
    path("finance/", v.finance),
    path("finance/chart-type/", v.save_chart_type),
    path("receipts/<int:pk>/", v.expense_receipt),
    path("payments/", v.payments),
    path("payments/boarding/", v.boarding_payment),
    path("owner/<int:pk>/boarding-payment/", v.boarding_payment),
    path("payments/daycare/", v.daycare_payment),
    path("owner/<int:pk>/daycare-payment/", v.daycare_payment),
    path("payments/daycare/<int:pk>/", v.daycare_receipt, name="daycare-receipt"),
    path(
        "payments/daycare/<int:pk>/invoice/", v.daycare_invoice, name="daycare-invoice"
    ),
    path("owner/<int:pk>/credit/", v.issue_credit),
    path("owner/<int:pk>/", v.owner, name="owner"),
    path("dog/<int:pk>/", v.dog, name="dog"),
    path("dog/<int:pk>/photo/", v.photo),
    path("stay/<int:pk>/", v.stay, name="stay"),
    path("stay/<int:stay_id>/payment/", v.edit, {"kind": "entry"}),
    path("stay/<int:pk>/state/<str:state>/", v.transition),
    path("intake/<slug:token>/", v.intake),
    path("invites/", v.invites),
]
for k in ["dogs", "owners", "bookings", "meets"]:
    urlpatterns.append(path(k + "/", v.directory, {"kind": k}))
for kind in ["vaccine", "medication"]:
    urlpatterns.extend(
        [
            path("dog/<int:dog_id>/" + kind + "/new/", op.record, {"kind": kind}),
            path("dog/<int:dog_id>/" + kind + "/<int:pk>/", op.record, {"kind": kind}),
        ]
    )
for k in v.MODELS:
    urlpatterns.extend(
        [
            path(k + "/new/", v.edit, {"kind": k}),
            path(k + "/<int:pk>/edit/", v.edit, {"kind": k}),
            path(k + "/<int:pk>/remove/", v.remove, {"kind": k}),
        ]
    )
