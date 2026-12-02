"""Run the development site through ASGI so Django and Socket.IO share a port."""

from django.conf import settings
from django.contrib.staticfiles.handlers import ASGIStaticFilesHandler
from django.contrib.staticfiles.management.commands.runserver import Command as StaticRunserverCommand
from django.core.management.base import CommandError
from django.db import connections
from django.utils import autoreload


class Command(StaticRunserverCommand):
    def inner_run(self, *args, **options):
        try:
            from uvicorn import Config, Server
        except ImportError as exc:
            raise CommandError(
                "ASGI development requires Uvicorn. Install project dependencies with "
                "python -m pip install -r requirements.txt."
            ) from exc

        autoreload.raise_last_exception()

        if not options["skip_checks"]:
            self.stdout.write("Performing system checks...\n\n")
            check_kwargs = self.get_check_kwargs(options)
            check_kwargs["display_num_errors"] = True
            self.check(**check_kwargs)
        self.check_migrations()
        for connection in connections.all(initialized_only=True):
            connection.close()

        from iClass.asgi import application

        handler = application
        if options["use_static_handler"] and (settings.DEBUG or options["insecure_serving"]):
            handler = ASGIStaticFilesHandler(handler)

        host = self.addr or "127.0.0.1"
        port = int(self.port)
        self.stdout.write(f"Starting ASGI development server at http://{host}:{port}/\n")
        try:
            Server(Config(handler, host=host, port=port, log_level="info")).run()
        except OSError as exc:
            raise CommandError(f"Could not start the ASGI server: {exc}") from exc
