from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("plataforma", "0013_points_and_shop_items"),
    ]

    operations = [
        migrations.AddField(
            model_name="carddefinition",
            name="uploaded_image",
            field=models.ImageField(
                blank=True,
                upload_to="cartas/catalogo/",
            ),
        ),
        migrations.AddField(
            model_name="shopitem",
            name="image",
            field=models.ImageField(
                blank=True,
                upload_to="loja/itens/",
            ),
        ),
    ]
