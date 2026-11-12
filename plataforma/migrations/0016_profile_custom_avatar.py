from django.db import migrations, models

import plataforma.models


class Migration(migrations.Migration):
    dependencies = [
        ("plataforma", "0015_shop_item_stock"),
    ]

    operations = [
        migrations.AddField(
            model_name="profile",
            name="custom_avatar",
            field=models.ImageField(
                blank=True,
                upload_to=plataforma.models.profile_avatar_upload_path,
            ),
        ),
        migrations.AlterField(
            model_name="profile",
            name="avatar",
            field=models.CharField(
                choices=[
                    ("0", "Lagarto mágico"),
                    ("1", "Programador JavaScript"),
                    ("2", "Mago Java"),
                    ("3", "Inventora de robôs"),
                    ("4", "Programador cyberpunk"),
                    ("5", "Cristal"),
                    ("6", "Elefante PHP"),
                    ("7", "Mascote Go"),
                    ("8", "Engrenagem"),
                    ("9", "Pássaro dourado"),
                    ("custom", "Imagem personalizada"),
                ],
                default="1",
                max_length=8,
            ),
        ),
    ]
