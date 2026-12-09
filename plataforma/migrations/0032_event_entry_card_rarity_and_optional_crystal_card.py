from django.db import migrations, models
import django.db.models.deletion
from plataforma.migration_operations import RenameFieldIfNeeded


def restore_crystal_card_requirement(apps, schema_editor):
    SpecialEvent = apps.get_model("plataforma", "SpecialEvent")
    SpecialEvent.objects.filter(game_type="crystal_rush", entry_card_rarity="B").update(
        entry_card_rarity="C"
    )


class Migration(migrations.Migration):

    dependencies = [
        ("plataforma", "0031_kahootgame_question_started_at"),
    ]

    operations = [
        RenameFieldIfNeeded(
            model_name="specialevent",
            old_name="kahoot_card_rarity",
            new_name="entry_card_rarity",
        ),
        migrations.RunPython(restore_crystal_card_requirement, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="specialevent",
            name="entry_card_rarity",
            field=models.CharField(
                blank=True,
                choices=[("", "Sem carta"), ("C", "C"), ("B", "B"), ("A", "A"), ("S", "S"), ("S+", "S+")],
                default="",
                max_length=2,
            ),
        ),
        migrations.AlterField(
            model_name="crystalgameplayer",
            name="card",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                to="plataforma.cardinstance",
            ),
        ),
    ]
