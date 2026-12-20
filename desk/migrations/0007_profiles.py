from django.db import migrations, models

from desk.phones import format_phone


def split_names(apps, schema_editor):
    for model, phones in (
        ("Owner", ("phone", "emergency_phone")),
        ("Dog", ("vet_phone",)),
    ):
        profiles = apps.get_model("desk", model).objects.using(
            schema_editor.connection.alias
        )
        for profile in profiles.only("first_name", *phones).order_by("pk").iterator():
            first, _, last = profile.first_name.strip().partition(" ")
            numbers = {key: format_phone(getattr(profile, key)) for key in phones}
            profiles.filter(pk=profile.pk).update(
                first_name=first, last_name=last.strip(), **numbers
            )


def join_names(apps, schema_editor):
    for model in ("Owner", "Dog"):
        profiles = apps.get_model("desk", model).objects.using(
            schema_editor.connection.alias
        )
        for row in profiles.only("first_name", "last_name").order_by("pk").iterator():
            profiles.filter(pk=row.pk).update(
                first_name=f"{row.first_name} {row.last_name}".strip()
            )


class Migration(migrations.Migration):
    dependencies = [("desk", "0006_pickup_labels")]
    operations = [
        migrations.AlterModelOptions(
            "medication",
            {"ordering": ["scheduled", "dog__first_name", "dog__last_name"]},
        ),
        migrations.RenameField("owner", "name", "first_name"),
        migrations.RenameField("dog", "name", "first_name"),
        migrations.AlterField("owner", "first_name", models.CharField(max_length=120)),
        migrations.AlterField("dog", "first_name", models.CharField(max_length=120)),
        migrations.AddField(
            "owner", "last_name", models.CharField(max_length=120, blank=True)
        ),
        migrations.AddField(
            "dog", "last_name", models.CharField(max_length=120, blank=True)
        ),
        migrations.AlterModelOptions(
            "owner", {"ordering": ["first_name", "last_name"]}
        ),
        migrations.AlterModelOptions("dog", {"ordering": ["first_name", "last_name"]}),
        migrations.RunPython(split_names, join_names),
    ]
