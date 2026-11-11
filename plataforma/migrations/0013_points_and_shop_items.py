from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def copy_legacy_points(apps, schema_editor):
    Profile = apps.get_model("plataforma", "Profile")
    database = schema_editor.connection.alias
    Profile.objects.using(database).update(points=models.F("coins"))


def add_test_shop_item(apps, schema_editor):
    ShopItem = apps.get_model("plataforma", "ShopItem")
    database = schema_editor.connection.alias
    ShopItem.objects.using(database).get_or_create(
        name="Bombom",
        defaults={
            "description": "Bombom de teste para resgatar com o professor.",
            "price": 100,
            "is_active": True,
        },
    )


class Migration(migrations.Migration):
    dependencies = [
        ("plataforma", "0012_coin_shop_and_pack_purchases"),
    ]

    operations = [
        migrations.AddField(
            model_name="profile",
            name="points",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.RunPython(copy_legacy_points, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="packpurchase",
            name="coins_spent",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="packpurchase",
            name="points_spent",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AlterField(
            model_name="packpurchase",
            name="pack_size",
            field=models.PositiveSmallIntegerField(
                choices=[(1, "1 carta"), (5, "5 cartas"), (10, "10 cartas")]
            ),
        ),
        migrations.CreateModel(
            name="ShopItem",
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
                ("name", models.CharField(max_length=100)),
                ("description", models.TextField(blank=True)),
                ("price", models.PositiveIntegerField(default=100)),
                ("is_active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="created_shop_items",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={"ordering": ["name"]},
        ),
        migrations.CreateModel(
            name="ShopItemPurchase",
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
                ("coins_spent", models.PositiveIntegerField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "item",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="purchases",
                        to="plataforma.shopitem",
                    ),
                ),
                (
                    "student",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="shop_purchases",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.RunPython(add_test_shop_item, migrations.RunPython.noop),
    ]
