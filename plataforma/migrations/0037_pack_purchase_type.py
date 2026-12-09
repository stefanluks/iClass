from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("plataforma", "0036_pack_purchase_size_twelve"),
    ]

    operations = [
        migrations.AddField(
            model_name="packpurchase",
            name="pack_type",
            field=models.CharField(
                choices=[("normal", "Normal"), ("rare", "Raro")],
                default="normal",
                max_length=8,
            ),
        ),
    ]
