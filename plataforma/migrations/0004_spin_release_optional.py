from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("plataforma", "0003_card_gifts"),
    ]

    operations = [
        migrations.AlterField(
            model_name="spin",
            name="release",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="spins",
                to="plataforma.spinrelease",
            ),
        ),
    ]
