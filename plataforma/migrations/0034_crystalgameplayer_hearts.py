from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("plataforma", "0033_specialevent_entry_card_rarity"),
    ]

    operations = [
        migrations.AddField(
            model_name="crystalgameplayer",
            name="hearts",
            field=models.PositiveSmallIntegerField(default=3),
        ),
    ]
