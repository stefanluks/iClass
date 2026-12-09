from django.db import migrations, router


class CreateModelIfMissing(migrations.CreateModel):
    def state_forwards(self, app_label, state):
        if (app_label, self.name_lower) not in state.models:
            super().state_forwards(app_label, state)

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        model = to_state.apps.get_model(app_label, self.name)
        if not router.allow_migrate_model(schema_editor.connection.alias, model):
            return
        if model._meta.db_table not in schema_editor.connection.introspection.table_names():
            schema_editor.create_model(model)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        model = from_state.apps.get_model(app_label, self.name)
        if not router.allow_migrate_model(schema_editor.connection.alias, model):
            return
        remaining_tables = {
            candidate._meta.db_table for candidate in to_state.apps.get_models()
        }
        if (
            model._meta.db_table in schema_editor.connection.introspection.table_names()
            and model._meta.db_table not in remaining_tables
        ):
            schema_editor.delete_model(model)


class RenameFieldIfNeeded(migrations.RenameField):
    def state_forwards(self, app_label, state):
        model_state = state.models.get((app_label, self.model_name_lower))
        if model_state is None:
            return super().state_forwards(app_label, state)

        old_name = self.old_name_lower
        new_name = self.new_name_lower
        if old_name in model_state.fields and new_name in model_state.fields:
            state.remove_field(app_label, self.model_name, self.old_name)
        elif old_name in model_state.fields:
            super().state_forwards(app_label, state)
        elif new_name not in model_state.fields:
            super().state_forwards(app_label, state)

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        model = from_state.apps.get_model(app_label, self.model_name)
        if not router.allow_migrate_model(schema_editor.connection.alias, model):
            return

        table = model._meta.db_table
        with schema_editor.connection.cursor() as cursor:
            columns = {
                column.name
                for column in schema_editor.connection.introspection.get_table_description(
                    cursor, table
                )
            }

        old_field = model._meta.get_field(self.old_name)
        old_column = old_field.column
        new_column = to_state.apps.get_model(
            app_label, self.model_name
        )._meta.get_field(self.new_name).column
        if old_column in columns and new_column not in columns:
            return super().database_forwards(
                app_label, schema_editor, from_state, to_state
            )
        if old_column not in columns and new_column in columns:
            return
        if old_column not in columns or new_column not in columns:
            raise RuntimeError(
                f"Neither migration column exists for {model._meta.label}.{self.old_name}"
            )

        quoted_table = schema_editor.quote_name(table)
        quoted_old = schema_editor.quote_name(old_column)
        quoted_new = schema_editor.quote_name(new_column)
        schema_editor.execute(
            f"UPDATE {quoted_table} SET {quoted_new} = {quoted_old} "
            f"WHERE {quoted_old} IS NOT NULL AND {quoted_old} <> ''"
        )
        schema_editor.execute(
            f"ALTER TABLE {quoted_table} DROP COLUMN {quoted_old}"
        )

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        model = from_state.apps.get_model(app_label, self.model_name)
        if not router.allow_migrate_model(schema_editor.connection.alias, model):
            return

        table = model._meta.db_table
        with schema_editor.connection.cursor() as cursor:
            columns = {
                column.name
                for column in schema_editor.connection.introspection.get_table_description(
                    cursor, table
                )
            }

        new_column = model._meta.get_field(self.new_name).column
        old_column = to_state.apps.get_model(
            app_label, self.model_name
        )._meta.get_field(self.old_name).column
        if new_column in columns and old_column not in columns:
            return super().database_backwards(
                app_label, schema_editor, from_state, to_state
            )
        if new_column not in columns and old_column in columns:
            return
        if new_column not in columns or old_column not in columns:
            raise RuntimeError(
                f"Neither migration column exists for {model._meta.label}.{self.new_name}"
            )

        quoted_table = schema_editor.quote_name(table)
        quoted_new = schema_editor.quote_name(new_column)
        quoted_old = schema_editor.quote_name(old_column)
        schema_editor.execute(
            f"UPDATE {quoted_table} SET {quoted_old} = {quoted_new} "
            f"WHERE {quoted_new} IS NOT NULL AND {quoted_new} <> ''"
        )
        schema_editor.execute(
            f"ALTER TABLE {quoted_table} DROP COLUMN {quoted_new}"
        )
