"""Authenticated Socket.IO transport for the crystal game."""
import math
import random
import time

import socketio
from asgiref.sync import sync_to_async
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth import HASH_SESSION_KEY, SESSION_KEY, BACKEND_SESSION_KEY
from django.utils import timezone

from .models import CrystalGame, CrystalGamePlayer, Profile

sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins=[])
last_actions = {}


def _session_user(cookie_header):
    from django.contrib.sessions.backends.db import SessionStore
    from django.utils.crypto import constant_time_compare
    from django.contrib.auth import load_backend

    cookies = {}
    for part in (cookie_header or "").split(";"):
        if "=" in part:
            key, value = part.strip().split("=", 1)
            cookies[key] = value
    key = cookies.get(settings.SESSION_COOKIE_NAME)
    if not key:
        return None
    session = SessionStore(session_key=key)
    user_id = session.get(SESSION_KEY)
    backend_path = session.get(BACKEND_SESSION_KEY)
    if not user_id or not backend_path:
        return None
    try:
        user = get_user_model()._default_manager.get(pk=user_id, is_active=True)
        backend = load_backend(backend_path)
        if not constant_time_compare(session.get(HASH_SESSION_KEY, ""), user.get_session_auth_hash()):
            return None
        return user if backend.get_user(user.pk) else None
    except Exception:
        return None


@sync_to_async
def _authorize(cookie, game_id):
    user = _session_user(cookie)
    if not user:
        return None
    game = CrystalGame.objects.select_related("event").filter(pk=game_id, event__is_active=True).first()
    if not game:
        return None
    role = Profile.objects.filter(user=user).values_list("role", flat=True).first()
    teacher = game.event.teacher_id == user.pk and (user.is_staff or role == Profile.Role.TEACHER)
    player = CrystalGamePlayer.objects.filter(game=game, student=user, card__is_sold=True).exists()
    enrolled = role == Profile.Role.STUDENT and game.event.teacher.classrooms.filter(
        is_active=True, enrollments__student=user
    ).exists()
    lobby_observer = enrolled and game.status == CrystalGame.Status.LOBBY
    if not teacher and not player and not lobby_observer:
        return None
    return {
        "user_id": user.pk,
        "game_id": game.pk,
        "teacher": teacher,
        "player": player,
        "room": f"crystal-{game.pk}",
    }


@sync_to_async
def _game_state(game_id):
    from django.db import transaction
    with transaction.atomic():
        game = CrystalGame.objects.select_for_update().select_related("event").get(pk=game_id)
        now = timezone.now()
        if game.status == CrystalGame.Status.PLAYING and game.ends_at and now >= game.ends_at:
            winner = game.players.select_related("student__profile").order_by("-score", "student__username").first()
            claimed = CrystalGame.objects.filter(
                pk=game.pk, status=CrystalGame.Status.PLAYING, ends_at__lte=now
            ).update(status=CrystalGame.Status.FINISHED, winner_id=winner.student_id if winner else None)
            if claimed:
                game.status = CrystalGame.Status.FINISHED
                game.winner_id = winner.student_id if winner else None
            else:
                game.refresh_from_db(fields=("status", "winner_id"))
            if claimed and winner:
                profile = winner.student.profile
                profile.points += game.event.max_points
                profile.total_points += game.event.max_points
                profile.save(update_fields=("points", "total_points"))
        players = list(game.players.select_related("student").values("student_id", "student__username", "color", "x", "y", "score"))
    return {
        "status": game.status,
        "duration": game.duration_minutes,
        "ends_at": game.ends_at.isoformat() if game.ends_at else None,
        "winner_id": game.winner_id,
        "winner_points": game.event.max_points,
        "crystals": game.crystals,
        "players": players,
    }


@sync_to_async
def _move(game_id, user_id, data):
    from django.db import transaction
    with transaction.atomic():
        game = CrystalGame.objects.select_for_update().select_related("event").get(pk=game_id)
        now = timezone.now()
        if game.status != CrystalGame.Status.PLAYING or not game.ends_at or now >= game.ends_at:
            return None
        player = CrystalGamePlayer.objects.select_for_update().filter(game=game, student_id=user_id, card__is_sold=True).first()
        if not player:
            return None
        try:
            x = max(0.0, min(100.0, float(data.get("x"))))
            y = max(0.0, min(100.0, float(data.get("y"))))
        except (ValueError, TypeError):
            return None
        # Limit each server accepted movement step to prevent teleporting.
        dx, dy = x - player.x, y - player.y
        distance = math.hypot(dx, dy)
        if distance > 4:
            x = player.x + dx * 4 / distance
            y = player.y + dy * 4 / distance
        if data.get("push"):
            for other in CrystalGamePlayer.objects.select_for_update().filter(game=game).exclude(pk=player.pk):
                if math.hypot(other.x - x, other.y - y) <= 8:
                    push_dist = max(math.hypot(other.x - x, other.y - y), 0.1)
                    other.x = max(0, min(100, other.x + (other.x - x) * 8 / push_dist))
                    other.y = max(0, min(100, other.y + (other.y - y) * 8 / push_dist))
                    other.save(update_fields=("x", "y"))
        player.x, player.y = x, y
        crystals = list(game.crystals)
        remaining = []
        for crystal in crystals:
            if math.hypot(crystal["x"] - x, crystal["y"] - y) <= 3.5:
                player.score += 1
                remaining.append({"id": random.randrange(1000000, 9999999), "x": random.randint(3, 97), "y": random.randint(3, 97)})
            else:
                remaining.append(crystal)
        game.crystals = remaining
        player.save(update_fields=("x", "y", "score"))
        game.save(update_fields=("crystals",))
    return True


@sio.event
async def connect(sid, environ, auth):
    auth = auth or {}
    try:
        game_id = int(auth.get("game_id"))
    except (TypeError, ValueError):
        return False
    identity = await _authorize(environ.get("HTTP_COOKIE"), game_id)
    if not identity:
        return False
    await sio.save_session(sid, identity)
    await sio.enter_room(sid, identity["room"])
    await sio.emit("state", await _game_state(game_id), to=sid)


@sio.event
async def disconnect(sid, reason=None):
    last_actions.pop(sid, None)
    return


@sio.event
async def sync(sid):
    identity = await sio.get_session(sid)
    await sio.emit("state", await _game_state(identity["game_id"]), to=sid)


@sio.event
async def move(sid, data):
    identity = await sio.get_session(sid)
    if identity["teacher"] or not identity["player"] or not isinstance(data, dict):
        return
    now = time.monotonic()
    if now - last_actions.get(sid, 0) < 0.08:
        return
    last_actions[sid] = now
    if await _move(identity["game_id"], identity["user_id"], data):
        await sio.emit("state", await _game_state(identity["game_id"]), room=identity["room"])
