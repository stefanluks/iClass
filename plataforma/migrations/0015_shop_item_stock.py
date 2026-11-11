from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("plataforma", "0014_catalog_image_uploads"),
    ]

    operations = [
        migrations.AddField(
            model_name="shopitem",
            name="stock",
            field=models.PositiveIntegerField(default=3),
        ),
    ]
