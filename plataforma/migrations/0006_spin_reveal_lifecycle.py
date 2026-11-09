from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("plataforma", "0005_card_definition_image"),
    ]

    operations = [
        migrations.AlterField(
            model_name="spin",
            name="card",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="spin",
                to="plataforma.cardinstance",
            ),
        ),
        migrations.AddField(
            model_name="spin",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending", "Pendente"),
                    ("opening", "Em abertura"),
                    ("claimed", "Adicionada à coleção"),
                    ("forfeited", "Perdida"),
                ],
                default="claimed",
                max_length=10,
            ),
        ),
        migrations.AlterField(
            model_name="spin",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending", "Pendente"),
                    ("opening", "Em abertura"),
                    ("claimed", "Adicionada à coleção"),
                    ("forfeited", "Perdida"),
                ],
                default="pending",
                max_length=10,
            ),
        ),
    ]
