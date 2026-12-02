"""
ASGI config for iClass project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.0/howto/deployment/asgi/
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'iClass.settings')

application = get_asgi_application()

from plataforma.game_socket import sio
import socketio

application = socketio.ASGIApp(sio, other_asgi_app=application, socketio_path="socket.io")
