from django.db import migrations, models


def add_profile_avatar_column(apps, schema_editor):
    vendor = schema_editor.connection.vendor
    if vendor == "postgresql":
        column_type, default = "boolean", "false"
    elif vendor in ("sqlite", "mysql"):
        column_type, default = "boolean", "0"
    else:
        raise NotImplementedError(f"Unsupported database for this migration: {vendor}")

    table = schema_editor.quote_name("plataforma_crystalgameplayer")
    column = schema_editor.quote_name("use_profile_avatar")
    schema_editor.execute(
        f"ALTER TABLE {table} ADD COLUMN {column} {column_type} NOT NULL DEFAULT {default}"
    )


def remove_profile_avatar_column(apps, schema_editor):
    table = schema_editor.quote_name("plataforma_crystalgameplayer")
    column = schema_editor.quote_name("use_profile_avatar")
    schema_editor.execute(f"ALTER TABLE {table} DROP COLUMN {column}")


class Migration(migrations.Migration):

    dependencies = [
        ("plataforma", "0031_picoparkgame_picoparkgroup_picoparkplayer_and_more"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(
                    add_profile_avatar_column,
                    remove_profile_avatar_column,
                ),
            ],
            state_operations=[
                migrations.AddField(
                    model_name="crystalgameplayer",
                    name="use_profile_avatar",
                    field=models.BooleanField(default=False),
                ),
            ],
        ),
        migrations.AddField(
            model_name="crystalgame",
            name="next_lightning_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
