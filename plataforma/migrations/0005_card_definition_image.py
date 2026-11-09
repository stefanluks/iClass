from django.db import migrations, models


CARD_IMAGES = {
    "Python — Laço infinito": "cartas/python-laco-infinito.png",
    "JavaScript — Event loop": "cartas/javascript-event-loop.png",
    "SQL — Query planner": "cartas/sql-query-planner.png",
    "Django — Guardião de rotas": "cartas/django-guardiao-rotas.png",
    "Rust — Memória lendária": "cartas/rust-memoria-lendaria.png",
}


def assign_starter_card_images(apps, schema_editor):
    del schema_editor
    CardDefinition = apps.get_model("plataforma", "CardDefinition")
    for name, image in CARD_IMAGES.items():
        CardDefinition.objects.filter(name=name, created_by__isnull=True).update(image=image)


def remove_starter_card_images(apps, schema_editor):
    del schema_editor
    CardDefinition = apps.get_model("plataforma", "CardDefinition")
    CardDefinition.objects.filter(image__in=CARD_IMAGES.values()).update(image="")


class Migration(migrations.Migration):
    dependencies = [
        ("plataforma", "0004_spin_release_optional"),
    ]

    operations = [
        migrations.AddField(
            model_name="carddefinition",
            name="image",
            field=models.CharField(blank=True, max_length=255),
        ),
        migrations.RunPython(assign_starter_card_images, remove_starter_card_images),
    ]
