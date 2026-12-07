"""RFC 6455 endpoint. Only validated controls cross into the simulation."""

import asyncio
import json
import math
import time
from importlib import import_module
from types import SimpleNamespace

from asgiref.sync import sync_to_async
from django.conf import settings
from django.contrib.auth import get_user
from django.core import signing
from django.db import close_old_connections, transaction
from django.http import parse_cookie
from django.utils import timezone

from . import battle_royale as game
from .battle_royale_views import TICKET_AGE, TICKET_SALT, digest
from .models import BattleRoyaleMatch, BattleRoyalePlayer, BattleRoyaleTicket


def read_json(event, max_size):
    body = event.get("text")
    if event["type"] != "websocket.receive" or not body or len(body.encode()) > max_size:
        raise ValueError("Invalid frame")
    try:
        obj = json.loads(body)
    except (RecursionError, ValueError) as error:
        raise ValueError("Invalid JSON") from error
    if not isinstance(obj, dict):
        raise ValueError("Invalid message")
    return obj


def controls(message):
    if set(message) != {"horizontal", "forward", "yaw", "pitch", "fire"}:
        raise ValueError("Invalid controls")
    result = []
    for key, limit in (("horizontal", 1), ("forward", 1), ("yaw", math.pi), ("pitch", 1.49)):
        value = message[key]
        if type(value) not in (int, float) or not -limit <= value <= limit:
            raise ValueError("Control out of range")
        result.append(value)
    if type(message["fire"]) is not bool:
        raise ValueError("Invalid fire control")
    return [*result, message["fire"]]


def db_call(fn):
    @sync_to_async
    def call(*args):
        close_old_connections()
        try:
            return fn(*args)
        finally:
            close_old_connections()
    return call


def valid_session(session_key, student_id):
    store = import_module(settings.SESSION_ENGINE).SessionStore
    user = get_user(SimpleNamespace(session=store(session_key=session_key)))
    return user.pk == student_id and game.authorized(user)


@db_call
def authenticate(token, origin, session_key):
    claims = signing.loads(token, salt=TICKET_SALT, max_age=TICKET_AGE)
    student_id, match_id = claims["student"], claims["match"]
    if claims["origin"] != origin or claims["session"] != digest(session_key):
        raise ValueError("Ticket binding")
    if not valid_session(session_key, student_id):
        raise ValueError("Expired session")
    connection = digest(claims["nonce"])
    with transaction.atomic():
        # Use the match lock order used by the simulation and lobby services.
        BattleRoyaleMatch.objects.select_for_update().get(pk=match_id, players__student_id=student_id)
        consumed, _ = BattleRoyaleTicket.objects.filter(
            digest=connection, expires_at__gt=timezone.now(),
        ).delete()
        if not consumed:
            raise ValueError("Used ticket")
        BattleRoyalePlayer.objects.filter(match_id=match_id, student_id=student_id).update(
            connection=connection,
        )
    return student_id, match_id, connection


async def websocket(scope, receive, send):
    if (await receive())["type"] != "websocket.connect":
        return
    headers = dict(scope["headers"])
    origin = headers.get(b"origin", b"").decode("latin1")
    cookies = parse_cookie(headers.get(b"cookie", b"").decode("latin1"))
    session_key = cookies.get(settings.SESSION_COOKIE_NAME)
    if not session_key or not origin.startswith(("http://", "https://")):
        await send({"type": "websocket.close", "code": 1008})
        return
    await send({"type": "websocket.accept"})
    try:
        auth = read_json(await asyncio.wait_for(receive(), 5), 2048)
        if set(auth) != {"ticket"} or not isinstance(auth["ticket"], str):
            raise ValueError("Missing ticket")
        student_id, match_id, connection = await authenticate(auth["ticket"], origin, session_key)
        check_session_at = time.monotonic() + 5
        tokens, last = 8.0, time.monotonic()
        update_player = db_call(game.update_player)
        check_session = db_call(valid_session)
        while True:
            event = await asyncio.wait_for(receive(), 10)
            if event["type"] == "websocket.disconnect":
                return
            now = time.monotonic()
            tokens = min(8, tokens + (now - last) * 18) - 1
            last = now
            if tokens < 0:
                raise ValueError("Rate limit")
            command = controls(read_json(event, 512))
            if now >= check_session_at:
                if not await check_session(session_key, student_id):
                    raise ValueError("Expired session")
                check_session_at = now + 5
            status = await update_player(student_id, match_id, command, connection)
            if status["status"] == "replaced":
                await send({"type": "websocket.close", "code": 4001})
                return
            await send({"type": "websocket.send", "text": json.dumps(status)})
            if status["status"] in ("finished", "cancelled", "expired"):
                await send({"type": "websocket.close", "code": 1000})
                return
    except (ValueError, signing.BadSignature, TimeoutError, BattleRoyaleMatch.DoesNotExist):
        await send({"type": "websocket.close", "code": 1008})
