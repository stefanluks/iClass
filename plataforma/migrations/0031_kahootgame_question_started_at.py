from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('plataforma', '0030_specialevent_kahoot_card_rarity_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='kahootgame',
            name='question_started_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
