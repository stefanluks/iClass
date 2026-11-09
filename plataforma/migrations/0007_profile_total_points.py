from django.db import migrations, models
from django.db.models import Count


def backfill_total_points(apps, schema_editor):
    Profile = apps.get_model("plataforma", "Profile")
    Spin = apps.get_model("plataforma", "Spin")
    database = schema_editor.connection.alias
    spins_per_student = {
        row["student_id"]: row["count"]
        for row in Spin.objects.using(database)
        .values("student_id")
        .annotate(count=Count("id"))
    }

    for profile in Profile.objects.using(database).iterator():
        profile.total_points = profile.points + spins_per_student.get(profile.user_id, 0)
        profile.save(update_fields=("total_points",))


class Migration(migrations.Migration):
    dependencies = [
        ("plataforma", "0006_spin_reveal_lifecycle"),
    ]

    operations = [
        migrations.AddField(
            model_name="profile",
            name="total_points",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.RunPython(backfill_total_points, migrations.RunPython.noop),
    ]
