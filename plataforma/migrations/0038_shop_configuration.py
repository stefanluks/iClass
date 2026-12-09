from django.db import migrations, models


def create_shop_configuration(apps, schema_editor):
    ShopConfiguration = apps.get_model("plataforma", "ShopConfiguration")
    ShopConfiguration.objects.using(schema_editor.connection.alias).get_or_create(pk=1)


class Migration(migrations.Migration):

    dependencies = [
        ("plataforma", "0037_pack_purchase_type"),
    ]

    operations = [
        migrations.CreateModel(
            name="ShopConfiguration",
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
                ("purchases_enabled", models.BooleanField(default=False)),
            ],
        ),
        migrations.RunPython(create_shop_configuration, migrations.RunPython.noop),
    ]
