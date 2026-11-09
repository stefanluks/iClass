import secrets

import plataforma.models
from django.db import migrations, models


ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def shorten_join_codes(apps, schema_editor):
    Classroom = apps.get_model("plataforma", "Classroom")
    database = schema_editor.connection.alias
    used_codes = set(Classroom.objects.using(database).values_list("join_code", flat=True))

    for classroom in Classroom.objects.using(database).order_by("pk").iterator():
        used_codes.discard(classroom.join_code)
        while True:
            code = "".join(secrets.choice(ALPHABET) for _ in range(5))
            if code not in used_codes:
                used_codes.add(code)
                break
        Classroom.objects.using(database).filter(pk=classroom.pk).update(join_code=code)


class Migration(migrations.Migration):

    dependencies = [
        ("plataforma", "0010_alter_profile_avatar"),
    ]

    operations = [
        migrations.RunPython(shorten_join_codes, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="classroom",
            name="join_code",
            field=models.CharField(
                default=plataforma.models.generate_join_code,
                max_length=5,
                unique=True,
            ),
        ),
    ]
