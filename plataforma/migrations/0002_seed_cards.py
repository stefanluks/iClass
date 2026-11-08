from django.db import migrations


STARTER_CARDS = (
    ("Python — Laço infinito", "Domine repetições e transforme linhas de código em automação.", "C"),
    ("JavaScript — Event loop", "Coordene tarefas assíncronas sem bloquear a interface.", "B"),
    ("SQL — Query planner", "Encontre o caminho mais eficiente para consultar seus dados.", "A"),
    ("Django — Guardião de rotas", "Proteja suas views com autenticação e permissões.", "S"),
    ("Rust — Memória lendária", "Segurança e desempenho em uma carta extraordinária.", "S+"),
)


def create_starter_cards(apps, _schema_editor):
    del _schema_editor
    CardDefinition = apps.get_model("plataforma", "CardDefinition")
    for name, description, rarity in STARTER_CARDS:
        CardDefinition.objects.get_or_create(
            name=name,
            created_by=None,
            defaults={"description": description, "rarity": rarity},
        )


def remove_starter_cards(apps, _schema_editor):
    del _schema_editor
    CardDefinition = apps.get_model("plataforma", "CardDefinition")
    CardDefinition.objects.filter(
        created_by__isnull=True,
        name__in=[card[0] for card in STARTER_CARDS],
    ).delete()


def create_missing_profiles(apps, _schema_editor):
    del _schema_editor
    User = apps.get_model("auth", "User")
    Profile = apps.get_model("plataforma", "Profile")
    for user_id in User.objects.values_list("pk", flat=True).iterator():
        Profile.objects.get_or_create(user_id=user_id)


class Migration(migrations.Migration):
    dependencies = [("plataforma", "0001_initial")]

    operations = [
        migrations.RunPython(create_starter_cards, remove_starter_cards),
        migrations.RunPython(create_missing_profiles, migrations.RunPython.noop),
    ]
