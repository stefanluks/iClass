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
from django.db.models import Q
from django.utils import timezone

from .models import CrystalGame, CrystalGamePlayer, KahootGame, KahootPlayer, Profile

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
def _authorize(cookie, game_id, game_type="crystal_rush"):
    user = _session_user(cookie)
    if not user:
        return None
    if game_type == "crystal_rush":
        game = CrystalGame.objects.select_related("event").filter(pk=game_id, event__is_active=True).first()
        lobby_status = CrystalGame.Status.LOBBY
        player = CrystalGamePlayer.objects.filter(game=game, student=user, card__is_sold=True).exists() if game else False
    elif game_type == "kahoot_live":
        game = KahootGame.objects.select_related("event").filter(pk=game_id, event__is_active=True).first()
        lobby_status = KahootGame.Status.LOBBY
        player = KahootPlayer.objects.filter(game=game, student=user).filter(
            Q(card__isnull=True) | Q(card__is_sold=True)
        ).exists() if game else False
    else:
        return None
    if not game:
        return None
    role = Profile.objects.filter(user=user).values_list("role", flat=True).first()
    teacher = game.event.teacher_id == user.pk and (user.is_staff or role == Profile.Role.TEACHER)
    enrolled = role == Profile.Role.STUDENT and game.event.teacher.classrooms.filter(
        is_active=True, enrollments__student=user
    ).exists()
    lobby_observer = enrolled and game.status == lobby_status
    if not teacher and not player and not lobby_observer:
        return None
    return {
        "user_id": user.pk,
        "game_id": game.pk,
        "game_type": game_type,
        "teacher": teacher,
        "player": player,
        "room": f"{game_type}-{game.pk}",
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
def _kahoot_state(game_id):
    game = KahootGame.objects.select_related("event").get(pk=game_id)
    now = timezone.now()
    remaining = 0
    question = None
    if game.status == KahootGame.Status.PLAYING and game.question_started_at:
        remaining = max(0, math.ceil((game.question_started_at - now).total_seconds()))
        if remaining == 0:
            question = game.event.kahoot_questions.all()[game.current_question]
        else:
            question = {"prompt": f"Prepare-se! A pergunta começa em {remaining}...", "choices": []}
    players = list(game.players.select_related("student").values(
        "student_id", "student__username", "score", "last_answer"
    ))
    return {
        "game_type": "kahoot_live", "status": game.status,
        "current_question": game.current_question,
        "question_count": game.event.kahoot_questions.count(),
        "countdown_seconds": remaining,
        "question": (question if isinstance(question, dict) else {"prompt": question.prompt, "choices": question.choices}) if question else None,
        "players": players, "event_title": game.event.title, "event_points": game.event.max_points,
    }


async def _state_for(identity):
    if identity["game_type"] == "kahoot_live":
        return await _kahoot_state(identity["game_id"])
    return await _game_state(identity["game_id"])


@sync_to_async
def _kahoot_answer(game_id, user_id, answer):
    with transaction.atomic():
        game = KahootGame.objects.select_for_update().select_related("event").get(pk=game_id)
        if game.status != KahootGame.Status.PLAYING or not game.question_started_at or timezone.now() < game.question_started_at:
            return False
        try:
            answer = int(answer)
            question = game.event.kahoot_questions.all()[game.current_question]
        except (TypeError, ValueError, IndexError):
            return False
        player = KahootPlayer.objects.select_for_update().filter(
            game=game, student_id=user_id
        ).filter(Q(card__isnull=True) | Q(card__is_sold=True)).first()
        if not player or player.last_answer is not None or answer not in range(4):
            return False
        player.last_answer = answer
        if answer == question.correct_index:
            elapsed_seconds = max(0, (timezone.now() - game.question_started_at).total_seconds())
            speed_points = max(1, int(1000 / (1 + elapsed_seconds)))
            player.score += speed_points
        player.save(update_fields=("last_answer", "score"))
        return True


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
    game_type = (auth or {}).get("game_type", "crystal_rush")
    identity = await _authorize(environ.get("HTTP_COOKIE"), game_id, game_type)
    if not identity:
        return False
    await sio.save_session(sid, identity)
    await sio.enter_room(sid, identity["room"])
    await sio.emit("state", await _state_for(identity), to=sid)


@sio.event
async def disconnect(sid, reason=None):
    last_actions.pop(sid, None)


@sio.event
async def sync(sid):
    identity = await sio.get_session(sid)
    await sio.emit("state", await _state_for(identity), to=sid)


@sio.event
async def move(sid, data):
    identity = await sio.get_session(sid)
    if identity["game_type"] != "crystal_rush" or identity["teacher"] or not identity["player"] or not isinstance(data, dict):
        return
    now = time.monotonic()
    if now - last_actions.get(sid, 0) < 0.08:
        return
    last_actions[sid] = now
    if await _move(identity["game_id"], identity["user_id"], data):
        await sio.emit("state", await _game_state(identity["game_id"]), room=identity["room"])


@sio.event
async def answer(sid, data):
    identity = await sio.get_session(sid)
    if identity["game_type"] != "kahoot_live" or identity["teacher"] or not identity["player"] or not isinstance(data, dict):
        return
    if await _kahoot_answer(identity["game_id"], identity["user_id"], data.get("choice")):
        await sio.emit("state", await _kahoot_state(identity["game_id"]), room=identity["room"])
