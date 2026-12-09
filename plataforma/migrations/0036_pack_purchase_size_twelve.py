from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("plataforma", "0035_merge_20261207_1146"),
    ]

    operations = [
        migrations.AlterField(
            model_name="packpurchase",
            name="pack_size",
            field=models.PositiveSmallIntegerField(
                choices=[
                    (1, "1 carta"),
                    (5, "5 cartas"),
                    (10, "10 cartas"),
                    (12, "12 cartas"),
                ]
            ),
        ),
    ]
