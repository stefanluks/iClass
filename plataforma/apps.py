from importlib import import_module

from django.apps import AppConfig


class PlataformaConfig(AppConfig):
    name = 'plataforma'
    verbose_name = "Plataforma de atividades"

    def ready(self):
        import_module("plataforma.signals")
