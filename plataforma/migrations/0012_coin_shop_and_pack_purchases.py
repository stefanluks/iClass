import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("plataforma", "0011_shorten_classroom_join_codes"),
    ]

    operations = [
        migrations.RenameField(
            model_name="profile",
            old_name="points",
            new_name="coins",
        ),
        migrations.AddField(
            model_name="cardinstance",
            name="is_sold",
            field=models.BooleanField(default=False),
        ),
        migrations.CreateModel(
            name="PackPurchase",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("pack_size", models.PositiveSmallIntegerField(choices=[(3, "3 cartas"), (5, "5 cartas"), (10, "10 cartas")])),
                ("coins_spent", models.PositiveIntegerField()),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Pendente"),
                            ("opening", "Em abertura"),
                            ("claimed", "Adicionado à coleção"),
                            ("forfeited", "Perdido"),
                        ],
                        default="pending",
                        max_length=10,
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "student",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="pack_purchases",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.AddField(
            model_name="spin",
            name="pack_purchase",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="spins",
                to="plataforma.packpurchase",
            ),
        ),
    ]
