import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def cancel_pending_trade_offers(apps, schema_editor):
    TradingOffer = apps.get_model("plataforma", "TradingOffer")
    TradingOffer.objects.filter(status="pending").update(status="cancelled")


class Migration(migrations.Migration):
    dependencies = [
        ("plataforma", "0002_seed_cards"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(cancel_pending_trade_offers, migrations.RunPython.noop),
        migrations.CreateModel(
            name="CardGift",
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
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "card",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="gifts",
                        to="plataforma.cardinstance",
                    ),
                ),
                (
                    "recipient",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="card_gifts_received",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "sender",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="card_gifts_sent",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.AddConstraint(
            model_name="cardgift",
            constraint=models.CheckConstraint(
                condition=~models.Q(sender=models.F("recipient")),
                name="card_gift_sender_recipient_differ",
            ),
        ),
    ]
