"""Authenticated Socket.IO transport and server-side simulation for Crystal Rush."""
import math
import random
import time
import uuid
from datetime import timedelta

import socketio
from asgiref.sync import sync_to_async
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.db import transaction
from django.utils import timezone

from .models import CrystalGame, CrystalGamePlayer, Profile

sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins=[])
last_actions = {}
CRYSTAL_SPAWN_INTERVAL = timedelta(seconds=1)
MAX_CRYSTALS_ON_MAP = 100


def _random_crystal():
    return {"id": uuid.uuid4().hex, "x": random.randint(3, 97), "y": random.randint(3, 97)}


def _session_user(cookie_header):
    from django.contrib.auth import load_backend
    from django.contrib.sessions.backends.db import SessionStore
    from django.utils.crypto import constant_time_compare

    cookies = {}
    for part in (cookie_header or "").split(";"):
        if "=" in part:
            key, value = part.strip().split("=", 1)
            cookies[key] = value
    session_key = cookies.get(settings.SESSION_COOKIE_NAME)
    if not session_key:
        return None
    session = SessionStore(session_key=session_key)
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


def _finish_game_if_needed(game, now):
    if game.status != CrystalGame.Status.PLAYING or not game.ends_at or now < game.ends_at:
        return
    winner = game.players.select_related("student").order_by("-score", "student__username").first()
    claimed = CrystalGame.objects.filter(
        pk=game.pk,
        status=CrystalGame.Status.PLAYING,
        ends_at__lte=now,
    ).update(
        status=CrystalGame.Status.FINISHED,
        winner_id=winner.student_id if winner else None,
    )
    if claimed:
        game.status = CrystalGame.Status.FINISHED
        game.winner_id = winner.student_id if winner else None
        if winner:
            profile = winner.student.profile
            profile.points += game.event.max_points
            profile.total_points += game.event.max_points
            profile.save(update_fields=("points", "total_points"))
    else:
        game.refresh_from_db(fields=("status", "winner_id", "ends_at"))


def _spawn_crystals(game, now):
    if game.status != CrystalGame.Status.PLAYING or not game.ends_at or not game.started_at:
        return
    next_at = game.next_crystal_at or game.started_at + CRYSTAL_SPAWN_INTERVAL
    cutoff = min(now, game.ends_at)
    changed = False
    while next_at <= cutoff and len(game.crystals) < MAX_CRYSTALS_ON_MAP:
        game.crystals.append(_random_crystal())
        next_at += CRYSTAL_SPAWN_INTERVAL
        changed = True
    if changed or game.next_crystal_at is None:
        game.next_crystal_at = next_at
        game.save(update_fields=("crystals", "next_crystal_at"))


@sync_to_async
def _game_state(game_id):
    with transaction.atomic():
        game = CrystalGame.objects.select_for_update().select_related("event").get(pk=game_id)
        now = timezone.now()
        _spawn_crystals(game, now)
        _finish_game_if_needed(game, now)
        player_rows = list(game.players.select_for_update().filter(speed_boost=True))
        for player in player_rows:
            if not player.speed_boost_until or player.speed_boost_until <= now:
                player.speed_boost = False
                player.speed_boost_until = None
                player.save(update_fields=("speed_boost", "speed_boost_until"))
        players = list(game.players.select_related("student").values(
            "student_id", "student__username", "color", "border_color", "x", "y",
            "score", "speed_boost",
        ))
    return {
        "status": game.status,
        "duration": game.duration_minutes,
        "ends_at": game.ends_at.isoformat() if game.ends_at else None,
        "winner_id": game.winner_id,
        "winner_points": game.event.max_points,
        "crystals": game.crystals,
        "lightning": game.lightning,
        "players": players,
    }


@sync_to_async
def _move(game_id, user_id, data):
    with transaction.atomic():
        game = CrystalGame.objects.select_for_update().select_related("event").get(pk=game_id)
        now = timezone.now()
        if game.status != CrystalGame.Status.PLAYING or not game.ends_at or now >= game.ends_at:
            return None
        player = CrystalGamePlayer.objects.select_for_update().filter(
            game=game, student_id=user_id, card__is_sold=True
        ).first()
        if not player:
            return None
        try:
            x, y = float(data.get("x")), float(data.get("y"))
        except (TypeError, ValueError):
            return None
        if not math.isfinite(x) or not math.isfinite(y):
            return None
        x, y = max(0.0, min(100.0, x)), max(0.0, min(100.0, y))
        dx, dy = x - player.x, y - player.y
        distance = math.hypot(dx, dy)
        max_step = 8 if player.speed_boost else 4
        if player.speed_boost and (not player.speed_boost_until or player.speed_boost_until <= now):
            player.speed_boost = False
            player.speed_boost_until = None
            max_step = 4
        if distance > max_step:
            x = player.x + dx * max_step / distance
            y = player.y + dy * max_step / distance
        player.x, player.y = x, y

        remaining_crystals = []
        for crystal in game.crystals:
            if math.hypot(crystal["x"] - x, crystal["y"] - y) <= 3.5:
                player.score += 1
                remaining_crystals.append(_random_crystal())
            else:
                remaining_crystals.append(crystal)
        game.crystals = remaining_crystals
        lightning_collected = bool(
            game.lightning
            and math.hypot(game.lightning["x"] - x, game.lightning["y"] - y) <= 3.5
        )
        if lightning_collected:
            player.speed_boost = True
            player.speed_boost_until = now + timedelta(seconds=30)
            game.lightning = None
        player.save(update_fields=("x", "y", "score", "speed_boost", "speed_boost_until"))
        game.save(update_fields=("crystals", "lightning"))
    return True


@sio.event
async def connect(sid, environ, auth):
    try:
        game_id = int((auth or {}).get("game_id"))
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
