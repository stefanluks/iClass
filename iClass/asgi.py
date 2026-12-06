"""
ASGI config for iClass project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.0/howto/deployment/asgi/
"""

import asyncio
import logging
import os
from contextlib import suppress

import socketio
from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'iClass.settings')

django_application = get_asgi_application()

from plataforma.battle_royale import maintain
from plataforma.battle_royale_socket import db_call, websocket as battle_royale_websocket
from plataforma.game_socket import sio

logger = logging.getLogger(__name__)
maintenance_task = None


async def maintain_battle_royale():
    tick = db_call(maintain)
    while True:
        try:
            await tick()
        except Exception:
            logger.exception("Battle Royale maintenance failed")
        await asyncio.sleep(1)


async def startup():
    global maintenance_task
    maintenance_task = asyncio.create_task(maintain_battle_royale())


async def shutdown():
    if maintenance_task is not None:
        maintenance_task.cancel()
        with suppress(asyncio.CancelledError):
            await maintenance_task


socketio_application = socketio.ASGIApp(
    sio, other_asgi_app=django_application, socketio_path="socket.io",
    on_startup=startup, on_shutdown=shutdown,
)


async def application(scope, receive, send):
    if scope["type"] == "websocket" and scope["path"] == "/battle-royale/ws/":
        await battle_royale_websocket(scope, receive, send)
    else:
        await socketio_application(scope, receive, send)
