import django.db.models.deletion
from django.db import migrations, models


TABLE_NAME = "plataforma_specialevent"
COLUMN_NAME = "entry_card_rarity"


def ensure_entry_card_rarity_column(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        columns = schema_editor.connection.introspection.get_table_description(
            cursor, TABLE_NAME
        )
    if any(column.name == COLUMN_NAME for column in columns):
        return

    table = schema_editor.quote_name(TABLE_NAME)
    column = schema_editor.quote_name(COLUMN_NAME)
    schema_editor.execute(
        f"ALTER TABLE {table} ADD COLUMN {column} varchar(2) NOT NULL DEFAULT ''"
    )
    schema_editor.execute(
        f"UPDATE {table} SET {column} = %s WHERE game_type = %s",
        ["C", "crystal_rush"],
    )
    schema_editor.execute(
        f"UPDATE {table} SET {column} = %s WHERE game_type = %s",
        ["B", "kahoot_live"],
    )


def remove_entry_card_rarity_column(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        columns = schema_editor.connection.introspection.get_table_description(
            cursor, TABLE_NAME
        )
    if not any(column.name == COLUMN_NAME for column in columns):
        return

    table = schema_editor.quote_name(TABLE_NAME)
    column = schema_editor.quote_name(COLUMN_NAME)
    schema_editor.execute(f"ALTER TABLE {table} DROP COLUMN {column}")


class Migration(migrations.Migration):

    dependencies = [
        ("plataforma", "0032_crystal_avatar_and_lightning"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(
                    ensure_entry_card_rarity_column,
                    remove_entry_card_rarity_column,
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
                migrations.AlterField(
                    model_name="kahootplayer",
                    name="card",
                    field=models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="plataforma.cardinstance",
                    ),
                ),
            ],
            state_operations=[
                migrations.AddField(
                    model_name="specialevent",
                    name="entry_card_rarity",
                    field=models.CharField(
                        blank=True,
                        choices=[
                            ("", "Sem carta"),
                            ("C", "C"),
                            ("B", "B"),
                            ("A", "A"),
                            ("S", "S"),
                            ("S+", "S+"),
                        ],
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
                migrations.AlterField(
                    model_name="kahootplayer",
                    name="card",
                    field=models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="plataforma.cardinstance",
                    ),
                ),
            ],
        ),
    ]
