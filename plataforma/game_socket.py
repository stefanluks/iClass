"""Authenticated Socket.IO transport and server-side simulation for Crystal Rush."""
import asyncio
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
crystal_runtime = {}
crystal_locks = {}
crystal_tasks = {}
CRYSTAL_SPAWN_INTERVAL = timedelta(seconds=1)
MAX_CRYSTALS_ON_MAP = 100
CRYSTAL_BROADCAST_INTERVAL = 0.1


def _random_crystal():
    return {"id": uuid.uuid4().hex, "x": random.randint(3, 97), "y": random.randint(3, 97)}


def initialize_crystal_runtime(game_id, duration, ends_at, winner_points, players):
    """Keep fast-changing game state in this ASGI process, not in SQLite."""
    now = timezone.now()
    crystal_runtime[game_id] = {
        "status": CrystalGame.Status.PLAYING,
        "duration": duration,
        "ends_at": ends_at,
        "winner_id": None,
        "winner_points": winner_points,
        "crystals": [_random_crystal() for _ in range(MAX_CRYSTALS_ON_MAP)],
        "lightning": {"id": "lightning", "x": random.randint(5, 95), "y": random.randint(5, 95)},
        "players": {player["student_id"]: {
            **player,
            "x": random.uniform(5, 95),
            "y": random.uniform(5, 95),
            "score": 0,
            "speed_boost": False,
            "speed_boost_until": None,
        } for player in players},
        "next_crystal_at": now + CRYSTAL_SPAWN_INTERVAL,
        "result_saved": False,
    }
    crystal_locks[game_id] = asyncio.Lock()


def _crystal_snapshot(game_id):
    game = crystal_runtime[game_id]
    return {
        "status": game["status"],
        "duration": game["duration"],
        "ends_at": game["ends_at"].isoformat() if game["ends_at"] else None,
        "winner_id": game["winner_id"],
        "winner_points": game["winner_points"],
        "crystals": game["crystals"],
        "lightning": game["lightning"],
        "players": [
            {key: value for key, value in player.items() if key != "speed_boost_until"}
            for player in game["players"].values()
        ],
    }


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
        player = CrystalGamePlayer.objects.filter(game=game, student=user).filter(
            Q(card__isnull=True) | Q(card__is_sold=True)
        ).exists() if game else False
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


@sync_to_async
def _game_state(game_id):
    game = CrystalGame.objects.select_related("event").get(pk=game_id)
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


async def _crystal_state(game_id):
    if game_id in crystal_runtime:
        return _crystal_snapshot(game_id)
    return await _game_state(game_id)


@sync_to_async
def _save_crystal_winner(game_id, winner_id, winner_score):
    with transaction.atomic():
        game = CrystalGame.objects.select_for_update().select_related("event").get(pk=game_id)
        if game.status != CrystalGame.Status.PLAYING:
            return
        game.status = CrystalGame.Status.FINISHED
        game.winner_id = winner_id
        game.save(update_fields=("status", "winner_id"))
        if winner_id is not None:
            player = CrystalGamePlayer.objects.select_for_update().filter(
                game=game, student_id=winner_id
            ).first()
            if player:
                player.score = winner_score
                player.save(update_fields=("score",))
                if game.event.max_points > 0:
                    profile = Profile.objects.select_for_update().get(user_id=winner_id)
                    profile.points += game.event.max_points
                    profile.total_points += game.event.max_points
                    profile.save(update_fields=("points", "total_points"))


async def _advance_crystal_game(game_id):
    saved_result = None
    async with crystal_locks[game_id]:
        game = crystal_runtime[game_id]
        if game["status"] != CrystalGame.Status.PLAYING:
            return _crystal_snapshot(game_id), False
        now = timezone.now()
        if now >= game["next_crystal_at"] and len(game["crystals"]) < MAX_CRYSTALS_ON_MAP:
            game["crystals"].append(_random_crystal())
            game["next_crystal_at"] = now + CRYSTAL_SPAWN_INTERVAL
        for player in game["players"].values():
            if player["speed_boost_until"] and player["speed_boost_until"] <= now:
                player["speed_boost"] = False
                player["speed_boost_until"] = None
        if now >= game["ends_at"]:
            winner = min(
                game["players"].values(),
                key=lambda player: (-player["score"], player["student__username"].casefold()),
                default=None,
            )
            game["status"] = CrystalGame.Status.FINISHED
            game["winner_id"] = winner["student_id"] if winner else None
            if not game["result_saved"]:
                game["result_saved"] = True
                saved_result = (
                    winner["student_id"] if winner else None,
                    winner["score"] if winner else 0,
                )
        snapshot = _crystal_snapshot(game_id)
    if saved_result is not None:
        await _save_crystal_winner(game_id, *saved_result)
    return snapshot, snapshot["status"] == CrystalGame.Status.PLAYING


async def _crystal_broadcast_loop(game_id):
    room = f"crystal_rush-{game_id}"
    try:
        while game_id in crystal_runtime:
            await asyncio.sleep(CRYSTAL_BROADCAST_INTERVAL)
            snapshot, keep_running = await _advance_crystal_game(game_id)
            await sio.emit("state", snapshot, room=room)
            if not keep_running:
                return
    finally:
        crystal_tasks.pop(game_id, None)


def _ensure_crystal_broadcast(game_id):
    if game_id not in crystal_runtime or crystal_runtime[game_id]["status"] != CrystalGame.Status.PLAYING:
        return
    task = crystal_tasks.get(game_id)
    if not task or task.done():
        crystal_tasks[game_id] = asyncio.create_task(_crystal_broadcast_loop(game_id))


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
    return await _crystal_state(identity["game_id"])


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


async def _move(game_id, user_id, data):
    if game_id not in crystal_runtime or game_id not in crystal_locks:
        return False
    try:
        x, y = float(data.get("x")), float(data.get("y"))
    except (TypeError, ValueError):
        return False
    if not math.isfinite(x) or not math.isfinite(y):
        return False
    async with crystal_locks[game_id]:
        game = crystal_runtime[game_id]
        now = timezone.now()
        player = game["players"].get(user_id)
        if game["status"] != CrystalGame.Status.PLAYING or now >= game["ends_at"] or not player:
            return False
        x, y = max(0.0, min(100.0, x)), max(0.0, min(100.0, y))
        dx, dy = x - player["x"], y - player["y"]
        distance = math.hypot(dx, dy)
        if player["speed_boost_until"] and player["speed_boost_until"] <= now:
            player["speed_boost"] = False
            player["speed_boost_until"] = None
        max_step = 8 if player["speed_boost"] else 4
        if distance > max_step:
            x = player["x"] + dx * max_step / distance
            y = player["y"] + dy * max_step / distance
        player["x"], player["y"] = x, y

        remaining_crystals = []
        for crystal in game["crystals"]:
            if math.hypot(crystal["x"] - x, crystal["y"] - y) <= 3.5:
                player["score"] += 1
                remaining_crystals.append(_random_crystal())
            else:
                remaining_crystals.append(crystal)
        game["crystals"] = remaining_crystals
        if game["lightning"] and math.hypot(game["lightning"]["x"] - x, game["lightning"]["y"] - y) <= 3.5:
            player["speed_boost"] = True
            player["speed_boost_until"] = now + timedelta(seconds=30)
            game["lightning"] = None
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
    if identity["game_type"] == "crystal_rush" and identity["game_id"] in crystal_runtime:
        _ensure_crystal_broadcast(identity["game_id"])
    await sio.emit("state", await _state_for(identity), to=sid)


@sio.event
async def disconnect(sid, reason=None):
    last_actions.pop(sid, None)


@sio.event
async def sync(sid):
    identity = await sio.get_session(sid)
    if identity["game_type"] == "crystal_rush" and identity["game_id"] in crystal_runtime:
        _ensure_crystal_broadcast(identity["game_id"])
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
    await _move(identity["game_id"], identity["user_id"], data)


@sio.event
async def answer(sid, data):
    identity = await sio.get_session(sid)
    if identity["game_type"] != "kahoot_live" or identity["teacher"] or not identity["player"] or not isinstance(data, dict):
        return
    if await _kahoot_answer(identity["game_id"], identity["user_id"], data.get("choice")):
        await sio.emit("state", await _kahoot_state(identity["game_id"]), room=identity["room"])
