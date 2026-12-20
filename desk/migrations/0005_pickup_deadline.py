from django.db import migrations, models


def align_opening(apps, schema_editor):
    # Earlier releases allowed a drop-off before the first pickup.
    # Preserve the earlier opening for businesses with both times on file.
    business = apps.get_model("desk", "Business")
    business.objects.using(schema_editor.connection.alias).filter(
        opens__lt=models.F("business_opens")
    ).update(business_opens=models.F("opens"))


class Migration(migrations.Migration):
    dependencies = [("desk", "0004_remove_business_enforce_window_and_more")]
    operations = [
        migrations.RenameField("business", "pickup_opens", "business_opens"),
        migrations.RunPython(align_opening, migrations.RunPython.noop),
        migrations.RemoveField("business", "default_pickup"),
    ]
