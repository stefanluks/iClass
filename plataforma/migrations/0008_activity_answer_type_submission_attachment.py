import plataforma.models
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("plataforma", "0007_profile_total_points"),
    ]

    operations = [
        migrations.AddField(
            model_name="activity",
            name="answer_type",
            field=models.CharField(
                choices=[
                    ("text", "Texto"),
                    ("image", "Imagem"),
                    ("document", "Documento"),
                ],
                default="text",
                max_length=10,
            ),
        ),
        migrations.AlterField(
            model_name="studentsubmission",
            name="answer",
            field=models.TextField(blank=True, default="", max_length=5000),
        ),
        migrations.AddField(
            model_name="studentsubmission",
            name="attachment",
            field=models.FileField(
                blank=True,
                upload_to=plataforma.models.submission_upload_path,
            ),
        ),
    ]
