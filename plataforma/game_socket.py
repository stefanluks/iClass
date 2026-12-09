"""Authenticated Socket.IO transport and server-side simulation for Crystal Rush."""
import asyncio
import copy
import math
import random
import time
import uuid
from datetime import timedelta

import socketio
from asgiref.sync import async_to_sync, sync_to_async
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.db import transaction
from django.db.models import F, Q
from django.templatetags.static import static
from django.utils import timezone

from .models import (
    BoardPartyGame, BoardPartyPlayer, CrystalGame, CrystalGamePlayer,
    CRYSTAL_GAME_TYPES, CRYSTAL_HUNTERS_V2,
    KahootGame, KahootPlayer, KahootQuestion, Profile, SpecialEvent,
    PicoParkGame, PicoParkGroup, PicoParkPlayer,
    ShopConfiguration, ShopItem,
)

sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins=[])
last_actions = {}
crystal_runtime = {}
crystal_locks = {}
crystal_tasks = {}
pico_runtime = {}
pico_locks = {}
pico_last_broadcast = {}
CRYSTAL_SPAWN_INTERVAL = timedelta(seconds=1)
MAX_CRYSTALS_ON_MAP = 100
CRYSTAL_BROADCAST_INTERVAL = 0.1
LIGHTNING_SPAWN_INTERVAL = timedelta(seconds=15)
PICO_BROADCAST_INTERVAL = 0.125
_UNSET = object()


def _pico_initial_state(phase, player_ids):
    width = 1200 if phase == 5 else 1000
    starts = {}
    for index, user_id in enumerate(player_ids):
        if phase == 2:
            x = 560 + (index % 5) * 34
        else:
            x = 42 + (index % 5) * 36
        starts[str(user_id)] = {"x": x, "y": 490, "vy": 0, "grounded": True, "input": {}}
    platforms = []
    if phase in (1, 3):
        platforms.extend(([0, 520, 330, 80], [670, 520, width - 670, 80]))
        pit = [330, 670]
        button = {"x": 278, "y": 512, "w": 26, "h": 8}
    elif phase == 5:
        platforms.extend(([0, 520, 300, 80], [500, 520, width - 500, 80]))
        pit = [300, 500]
        button = {"x": 248, "y": 512, "w": 26, "h": 8}
    else:
        platforms.append([0, 520, width, 80])
        pit, button = None, None
    if phase in (1, 3, 5):
        if phase == 1:
            key = {"x": 820, "y": 340, "w": 24, "h": 28}
        elif phase == 3:
            key = {"x": 850, "y": 340, "w": 24, "h": 28}
        else:
            key = {"x": 1030, "y": 330, "w": 24, "h": 28}
    elif phase == 2:
        key = {"x": 95, "y": 475, "w": 24, "h": 28}
    elif phase == 4:
        key = {"x": 700, "y": 475, "w": 24, "h": 28}
    else:
        key = {"x": 850, "y": 475, "w": 24, "h": 28}
    box = None
    if phase in (2, 3, 5):
        bx = 450 if phase == 2 else 560 if phase == 3 else 700
        box = {"x": bx, "y": 420, "w": 110, "h": 100}
    trap = None
    if phase in (4, 5):
        tx = 480 if phase == 4 else 900
        trap = {"x": tx, "y": 486, "w": 76, "h": 34, "text": "NÃO PISE"}
    return {
        "width": width, "height": 600, "players": starts, "platforms": platforms,
        "pit": pit, "button": button, "bridge": False, "key": key, "has_key": False,
        "key_holder_id": None, "door_open": False,
        "door": {"x": width - 180, "y": 440, "w": 170, "h": 80},
        "box": box, "box_push_count": 0, "box_push_required": len(player_ids), "trap": trap,
    }


def _random_crystal(width=100, height=100):
    return {
        "id": uuid.uuid4().hex,
        "x": random.randint(3, width - 3),
        "y": random.randint(3, height - 3),
    }


def _crystal_player_payload(player):
    profile = player.student.profile
    avatar_url = None
    if player.use_profile_avatar:
        if profile.avatar == "custom" and profile.custom_avatar:
            avatar_url = profile.custom_avatar.url
        elif profile.avatar != "custom":
            avatar_url = static(f"assets/avatars/avatar-{profile.avatar}.png")
    return {
        "student_id": player.student_id,
        "student__username": player.student.username,
        "color": player.color,
        "border_color": player.border_color,
        "x": player.x,
        "y": player.y,
        "score": player.score,
        "hearts": player.hearts,
        "speed_boost": player.speed_boost,
        "avatar_url": avatar_url,
    }


def initialize_crystal_runtime(
    game_id,
    duration,
    ends_at,
    winner_points,
    players,
    crystals=None,
    lightning=_UNSET,
    next_crystal_at=None,
    next_lightning_at=None,
    game_type="crystal_rush",
):
    now = timezone.now()
    world_width = 300 if game_type == CRYSTAL_HUNTERS_V2 else 100
    world_height = 200 if game_type == CRYSTAL_HUNTERS_V2 else 100
    crystal_runtime[game_id] = {
        "status": CrystalGame.Status.PLAYING,
        "game_type": game_type,
        "world_width": world_width,
        "world_height": world_height,
        "duration": duration,
        "ends_at": ends_at,
        "winner_id": None,
        "winner_points": winner_points,
        "crystals": copy.deepcopy(crystals) if crystals is not None else [
            _random_crystal(world_width, world_height) for _ in range(MAX_CRYSTALS_ON_MAP)
        ],
        "lightning": copy.deepcopy(lightning) if lightning is not _UNSET else {
            "id": "lightning", "x": random.randint(5, 95), "y": random.randint(5, 95)
        },
        "players": {player["student_id"]: {
            **player,
            "x": player.get("x", random.uniform(5, world_width - 5)),
            "y": player.get("y", random.uniform(5, world_height - 5)),
            "score": player.get("score", 0),
            "hearts": player.get("hearts", 3),
            "speed_boost": player.get("speed_boost", False),
            "speed_boost_until": player.get("speed_boost_until"),
        } for player in players},
        "projectiles": [],
        "last_shot_at": {},
        "next_crystal_at": next_crystal_at or now + CRYSTAL_SPAWN_INTERVAL,
        "next_lightning_at": next_lightning_at or now + LIGHTNING_SPAWN_INTERVAL,
        "result_saved": False,
    }
    crystal_locks[game_id] = asyncio.Lock()


@sync_to_async
def _crystal_runtime_data(game_id):
    game = CrystalGame.objects.select_related("event").get(pk=game_id)
    if game.status != CrystalGame.Status.PLAYING:
        return None
    return {
        "duration": game.duration_minutes,
        "ends_at": game.ends_at,
        "winner_points": game.event.max_points,
        "game_type": game.event.game_type,
        "players": [
            _crystal_player_payload(player)
            for player in game.players.select_related("student__profile")
        ],
        "crystals": game.crystals,
        "lightning": game.lightning,
        "next_crystal_at": game.next_crystal_at,
        "next_lightning_at": game.next_lightning_at,
    }


async def _ensure_crystal_runtime(game_id):
    if game_id in crystal_runtime:
        return
    game = await _crystal_runtime_data(game_id)
    if game and game_id not in crystal_runtime:
        initialize_crystal_runtime(game_id, **game)


def _crystal_snapshot(game_id):
    game = crystal_runtime[game_id]
    return {
        "status": game["status"], "duration": game["duration"],
        "game_type": game["game_type"],
        "world": {"width": game["world_width"], "height": game["world_height"]},
        "ends_at": game["ends_at"].isoformat() if game["ends_at"] else None,
        "winner_id": game["winner_id"], "winner_points": game["winner_points"],
        "crystals": game["crystals"], "lightning": game["lightning"],
        "projectiles": game["projectiles"],
        "players": [
            {key: value for key, value in player.items() if key != "speed_boost_until"}
            for player in game["players"].values()
        ],
    }


def initialize_pico_runtime(game_id, event_points, game_status, lobby_players, groups):
    group_map = {}
    for group in groups:
        group.setdefault("attempts_used", max(0, 5 - group.get("attempts_left", 5)))
        group_map[group["id"]] = group
    pico_runtime[game_id] = {
        "status": game_status,
        "event_points": event_points,
        "players": lobby_players,
        "groups": group_map,
    }
    pico_locks[game_id] = asyncio.Lock()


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
def _authorize_shop(cookie):
    user = _session_user(cookie)
    if not user or not Profile.objects.filter(
        user=user, role=Profile.Role.STUDENT
    ).exists():
        return None
    return {"user_id": user.pk, "channel": "shop", "room": "shop:students"}


@sync_to_async
def _shop_snapshot():
    return {
        "purchases_enabled": ShopConfiguration.get_solo().purchases_enabled,
        "items": list(
            ShopItem.objects.filter(is_active=True).values("id", "stock")
        ),
    }


def broadcast_shop_stock_update(item_id, stock):
    async_to_sync(sio.emit)(
        "shop_stock_updated",
        {"item_id": item_id, "stock": stock},
        room="shop:students",
    )


def broadcast_shop_purchase_status(enabled):
    async_to_sync(sio.emit)(
        "shop_purchase_status",
        {"enabled": enabled},
        room="shop:students",
    )


@sync_to_async
def _authorize(cookie, game_id, game_type="crystal_rush"):
    user = _session_user(cookie)
    if not user:
        return None
    game = None
    if game_type in CRYSTAL_GAME_TYPES:
        game = CrystalGame.objects.select_related("event").filter(
            pk=game_id, event__is_active=True, event__game_type=game_type
        ).first()
        if not game:
            return None
        event = game.event
        player = CrystalGamePlayer.objects.filter(
            game=game, student=user
        ).filter(Q(card__isnull=True) | Q(card__is_sold=True)).exists()
        game_status = game.status
    elif game_type == "board_party":
        game = BoardPartyGame.objects.select_related("event").filter(pk=game_id, event__is_active=True).first()
        if not game:
            return None
        event = game.event
        player = BoardPartyPlayer.objects.filter(game=game, student=user, card__is_sold=True).exists()
        game_status = game.status
    elif game_type == "kahoot_live":
        game = KahootGame.objects.select_related("event").filter(pk=game_id, event__is_active=True).first()
        if not game:
            return None
        event = game.event
        player = KahootPlayer.objects.filter(
            game=game, student=user
        ).filter(Q(card__isnull=True) | Q(card__is_sold=True)).exists()
        game_status = game.status
    elif game_type == "pico_park":
        game = PicoParkGame.objects.select_related("event").filter(pk=game_id, event__is_active=True).first()
        if not game:
            return None
        event = game.event
        player = PicoParkPlayer.objects.filter(game=game, student=user, card__is_sold=True).exists()
        game_status = game.status
    else:
        return None
    role = Profile.objects.filter(user=user).values_list("role", flat=True).first()
    teacher = event.teacher_id == user.pk and (user.is_staff or role == Profile.Role.TEACHER)
    enrolled = role == Profile.Role.STUDENT and event.teacher.classrooms.filter(
        is_active=True, enrollments__student=user
    ).exists()
    lobby_observer = enrolled and game_status == "lobby"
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
    with transaction.atomic():
        game = CrystalGame.objects.select_for_update().select_related("event").get(pk=game_id)
        now = timezone.now()
        if (
            game.status == CrystalGame.Status.PLAYING
            and game.lightning is None
            and game.next_lightning_at
            and game.next_lightning_at <= now
        ):
            game.lightning = {"id": "lightning", "x": random.randint(5, 95), "y": random.randint(5, 95)}
            game.next_lightning_at = now + LIGHTNING_SPAWN_INTERVAL
            game.save(update_fields=("lightning", "next_lightning_at"))
        players = [
            _crystal_player_payload(player)
            for player in game.players.select_related("student__profile")
        ]
    return {
        "status": game.status,
        "game_type": game.event.game_type,
        "world": {
            "width": 300 if game.event.game_type == CRYSTAL_HUNTERS_V2 else 100,
            "height": 200 if game.event.game_type == CRYSTAL_HUNTERS_V2 else 100,
        },
        "duration": game.duration_minutes,
        "ends_at": game.ends_at.isoformat() if game.ends_at else None,
        "winner_id": game.winner_id,
        "winner_points": game.event.max_points,
        "crystals": game.crystals,
        "lightning": game.lightning,
        "projectiles": [],
        "players": players,
    }


async def _crystal_state(game_id):
    return _crystal_snapshot(game_id) if game_id in crystal_runtime else await _game_state(game_id)


@sync_to_async
def _save_crystal_winner(game_id, winner_id, winner_score):
    with transaction.atomic():
        game = CrystalGame.objects.select_for_update().select_related("event").get(pk=game_id)
        if game.status != CrystalGame.Status.PLAYING:
            return
        game.status = CrystalGame.Status.FINISHED
        game.winner_id = winner_id
        game.save(update_fields=("status", "winner_id"))
        if winner_id is None:
            return
        player = CrystalGamePlayer.objects.select_for_update().filter(
            game=game, student_id=winner_id
        ).first()
        if player:
            player.score = winner_score
            player.save(update_fields=("score",))
            if game.event.max_points > 0:
                Profile.objects.filter(user_id=winner_id).update(
                    points=F("points") + game.event.max_points,
                    total_points=F("total_points") + game.event.max_points,
                )


@sync_to_async
def _reset_crystal_game_db(game_id):
    with transaction.atomic():
        game = CrystalGame.objects.select_for_update().get(pk=game_id)
        had_finished = game.status == CrystalGame.Status.FINISHED
        game.status = CrystalGame.Status.LOBBY
        game.started_at = None
        game.ends_at = None
        game.winner_id = None
        game.crystals = []
        game.lightning = None
        game.next_crystal_at = None
        game.next_lightning_at = None
        game.save(update_fields=(
            "status", "started_at", "ends_at", "winner_id", "crystals",
            "lightning", "next_crystal_at", "next_lightning_at",
        ))
        game.players.update(
            x=0,
            y=0,
            score=0,
            hearts=3,
            speed_boost=False,
            speed_boost_until=None,
        )
    return had_finished


async def reset_crystal_runtime(game_id):
    had_finished = await _reset_crystal_game_db(game_id)
    task = crystal_tasks.pop(game_id, None)
    if task and not task.done():
        task_loop = task.get_loop()
        current_loop = asyncio.get_running_loop()
        if task_loop is current_loop:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        elif task_loop.is_running():
            async def cancel_on_owner_loop():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

            future = asyncio.run_coroutine_threadsafe(cancel_on_owner_loop(), task_loop)
            await asyncio.wrap_future(future)
        else:
            task.cancel()
    crystal_runtime.pop(game_id, None)
    crystal_locks.pop(game_id, None)
    return had_finished


async def _advance_crystal_game(game_id):
    saved_result = None
    async with crystal_locks[game_id]:
        game = crystal_runtime[game_id]
        if game["status"] != CrystalGame.Status.PLAYING:
            return _crystal_snapshot(game_id), False
        now = timezone.now()
        if now >= game["next_crystal_at"] and len(game["crystals"]) < MAX_CRYSTALS_ON_MAP:
            game["crystals"].append(
                _random_crystal(game["world_width"], game["world_height"])
            )
            game["next_crystal_at"] = now + CRYSTAL_SPAWN_INTERVAL
        if not game["lightning"] and now >= game["next_lightning_at"]:
            game["lightning"] = {
                "id": "lightning",
                "x": random.randint(5, game["world_width"] - 5),
                "y": random.randint(5, game["world_height"] - 5),
            }
            game["next_lightning_at"] = now + LIGHTNING_SPAWN_INTERVAL
        if game["game_type"] == CRYSTAL_HUNTERS_V2:
            for projectile in list(game["projectiles"]):
                projectile["x"] += projectile["vx"] * CRYSTAL_BROADCAST_INTERVAL
                projectile["y"] += projectile["vy"] * CRYSTAL_BROADCAST_INTERVAL
                projectile["distance"] += projectile["speed"] * CRYSTAL_BROADCAST_INTERVAL
                target = next(
                    (
                        player for player in game["players"].values()
                        if player["student_id"] != projectile["owner_id"]
                        and math.hypot(
                            player["x"] - projectile["x"],
                            player["y"] - projectile["y"],
                        ) <= 3.5
                    ),
                    None,
                )
                if target:
                    target["hearts"] -= 1
                    if target["hearts"] <= 0:
                        drop_count = target["score"]
                        death_x, death_y = target["x"], target["y"]
                        target["score"] = 0
                        target["hearts"] = 3
                        target["x"] = random.uniform(5, game["world_width"] - 5)
                        target["y"] = random.uniform(5, game["world_height"] - 5)
                        for _ in range(drop_count):
                            game["crystals"].append({
                                "id": uuid.uuid4().hex,
                                "x": death_x,
                                "y": death_y,
                            })
                    game["projectiles"].remove(projectile)
                elif (
                    projectile["distance"] >= 85
                    or not 0 <= projectile["x"] <= game["world_width"]
                    or not 0 <= projectile["y"] <= game["world_height"]
                ):
                    game["projectiles"].remove(projectile)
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
                saved_result = (game["winner_id"], winner["score"] if winner else 0)
        snapshot = _crystal_snapshot(game_id)
    if saved_result is not None:
        await _save_crystal_winner(game_id, *saved_result)
    return snapshot, snapshot["status"] == CrystalGame.Status.PLAYING


async def _crystal_broadcast_loop(game_id):
    room = f"{crystal_runtime[game_id]['game_type']}-{game_id}"
    try:
        while game_id in crystal_runtime:
            await asyncio.sleep(CRYSTAL_BROADCAST_INTERVAL)
            snapshot, keep_running = await _advance_crystal_game(game_id)
            await sio.emit("state", snapshot, room=room)
            if not keep_running:
                return
    finally:
        if crystal_tasks.get(game_id) is asyncio.current_task():
            crystal_tasks.pop(game_id, None)


def _ensure_crystal_broadcast(game_id):
    if game_id not in crystal_runtime or crystal_runtime[game_id]["status"] != CrystalGame.Status.PLAYING:
        return
    task = crystal_tasks.get(game_id)
    if not task or task.done():
        crystal_tasks[game_id] = asyncio.create_task(_crystal_broadcast_loop(game_id))


async def _move(game_id, user_id, data):
    if game_id not in crystal_runtime:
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
        x, y = (
            max(0.0, min(game["world_width"], x)),
            max(0.0, min(game["world_height"], y)),
        )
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
                remaining_crystals.append(
                    _random_crystal(game["world_width"], game["world_height"])
                )
            else:
                remaining_crystals.append(crystal)
        game["crystals"] = remaining_crystals
        if game["lightning"] and math.hypot(game["lightning"]["x"] - x, game["lightning"]["y"] - y) <= 3.5:
            player["speed_boost"] = True
            player["speed_boost_until"] = now + timedelta(seconds=30)
            game["lightning"] = None
            game["next_lightning_at"] = now + LIGHTNING_SPAWN_INTERVAL
        return True


async def _fire(game_id, user_id, data):
    if game_id not in crystal_runtime or not isinstance(data, dict):
        return False
    try:
        target_x, target_y = float(data.get("x")), float(data.get("y"))
    except (TypeError, ValueError):
        return False
    if not math.isfinite(target_x) or not math.isfinite(target_y):
        return False
    async with crystal_locks[game_id]:
        game = crystal_runtime[game_id]
        now = timezone.now()
        player = game["players"].get(user_id)
        if (
            game["game_type"] != CRYSTAL_HUNTERS_V2
            or game["status"] != CrystalGame.Status.PLAYING
            or now >= game["ends_at"]
            or not player
            or time.monotonic() - game["last_shot_at"].get(user_id, 0) < 0.4
        ):
            return False
        dx, dy = target_x - player["x"], target_y - player["y"]
        distance = math.hypot(dx, dy)
        if distance < 0.001:
            return False
        speed = 35
        game["projectiles"].append({
            "id": uuid.uuid4().hex,
            "owner_id": user_id,
            "x": player["x"],
            "y": player["y"],
            "vx": dx / distance * speed,
            "vy": dy / distance * speed,
            "speed": speed,
            "distance": 0,
        })
        game["last_shot_at"][user_id] = time.monotonic()
        return True


@sio.event
async def connect(sid, environ, auth):
    auth = auth if isinstance(auth, dict) else {}
    if auth.get("channel") == "shop":
        identity = await _authorize_shop(environ.get("HTTP_COOKIE"))
        if not identity:
            return False
        await sio.save_session(sid, identity)
        await sio.enter_room(sid, identity["room"])
        await sio.emit("shop_snapshot", await _shop_snapshot(), to=sid)
        return

    try:
        game_id = int(auth.get("game_id"))
    except (TypeError, ValueError):
        return False
    game_type = auth.get("game_type", "crystal_rush")
    identity = await _authorize(environ.get("HTTP_COOKIE"), game_id, game_type)
    if not identity:
        return False
    await sio.save_session(sid, identity)
    await sio.enter_room(sid, identity["room"])
    if game_type in CRYSTAL_GAME_TYPES:
        await _ensure_crystal_runtime(game_id)
        _ensure_crystal_broadcast(game_id)
    await sio.emit("state", await _state_for(identity), to=sid)


@sio.event
async def disconnect(sid, reason=None):
    last_actions.pop(sid, None)


@sio.event
async def sync(sid):
    identity = await sio.get_session(sid)
    if identity["game_type"] in CRYSTAL_GAME_TYPES:
        await _ensure_crystal_runtime(identity["game_id"])
        _ensure_crystal_broadcast(identity["game_id"])
    await sio.emit("state", await _state_for(identity), to=sid)


@sio.event
async def move(sid, data):
    identity = await sio.get_session(sid)
    if identity["game_type"] != "crystal_rush" or identity["teacher"] or not identity["player"] or not isinstance(data, dict):
        return
    if identity["game_type"] in CRYSTAL_GAME_TYPES:
        await _ensure_crystal_runtime(identity["game_id"])
        _ensure_crystal_broadcast(identity["game_id"])
    now = time.monotonic()
    if now - last_actions.get(sid, 0) < 0.08:
        return
    last_actions[sid] = now
    if await _move(identity["game_id"], identity["user_id"], data):
        _ensure_crystal_broadcast(identity["game_id"])
        await sio.emit("state", await _crystal_state(identity["game_id"]), room=identity["room"])


@sio.event
async def fire(sid, data):
    identity = await sio.get_session(sid)
    if (
        identity["teacher"]
        or not identity["player"]
        or identity["game_type"] != CRYSTAL_HUNTERS_V2
        or not isinstance(data, dict)
    ):
        return
    await _ensure_crystal_runtime(identity["game_id"])
    _ensure_crystal_broadcast(identity["game_id"])
    if await _fire(identity["game_id"], identity["user_id"], data):
        await sio.emit(
            "state",
            await _crystal_state(identity["game_id"]),
            room=identity["room"],
        )


@sync_to_async
def _board_state(game_id):
    with transaction.atomic():
        game = BoardPartyGame.objects.select_for_update().select_related("event").get(pk=game_id)
        now = timezone.now()
        if game.status == BoardPartyGame.Status.PLAYING and game.phase == "minigame" and game.phase_ends_at and game.phase_ends_at <= now:
            actions = game.state.get("actions", {})
            if game.state.get("minigame") == "boss":
                alive = set(game.state.get("alive", []))
                survivors = list(game.players.filter(student_id__in=alive))
                winner = survivors[0] if len(survivors) == 1 else None
            else:
                winner_id = max(actions, key=actions.get) if actions and max(actions.values()) > 0 else None
                winner = game.players.filter(student_id=winner_id).first() if winner_id else None
            if winner:
                winner.score += 3
                winner.save(update_fields=("score",))
            if game.round_number >= 8:
                game.status = BoardPartyGame.Status.FINISHED
                final_winner = game.players.order_by("-score", "student__username").first()
                game.winner_id = final_winner.student_id if final_winner else None
                if final_winner:
                    profile = final_winner.student.profile
                    profile.points += game.event.max_points
                    profile.total_points += game.event.max_points
                    profile.save(update_fields=("points", "total_points"))
            else:
                game.round_number += 1
                game.phase = "roll"
                for player in game.players.all():
                    player.dice = None
                    player.save(update_fields=("dice",))
            game.state["actions"] = {}
            game.phase_ends_at = None
            game.save(update_fields=("status", "winner_id", "round_number", "phase", "state", "phase_ends_at"))
        elif game.status == BoardPartyGame.Status.PLAYING and game.phase == "minigame" and game.state.get("minigame") == "boss":
            alive = game.state.get("alive", [])
            positions = game.state.get("positions", {})
            boss = game.state.setdefault("boss", {"x": 0.5, "y": 0.5})
            targets = [positions.get(str(user_id)) for user_id in alive]
            targets = [point for point in targets if point]
            if targets:
                target = min(targets, key=lambda p: math.hypot(p["x"] - boss["x"], p["y"] - boss["y"]))
                dx, dy = target["x"] - boss["x"], target["y"] - boss["y"]
                distance = math.hypot(dx, dy) or 1
                boss["x"] = max(0.03, min(0.97, boss["x"] + dx / distance * 0.008))
                boss["y"] = max(0.03, min(0.97, boss["y"] + dy / distance * 0.008))
                for user_id in list(alive):
                    point = positions.get(str(user_id))
                    if point and math.hypot(point["x"] - boss["x"], point["y"] - boss["y"]) < 0.035:
                        alive.remove(user_id)
                game.save(update_fields=("state",))
        players = list(game.players.select_related("student").values(
            "student_id", "student__username", "color", "border_color", "position", "score", "dice"
        ))
        turn_player_id = game.players.filter(dice__isnull=True).order_by("pk").values_list("student_id", flat=True).first()
        event_title, event_points = game.event.title, game.event.max_points
    return {"game_type": "board_party", "status": game.status, "phase": game.phase,
            "round": game.round_number, "players": players, "turn_player_id": turn_player_id, "state": game.state,
            "phase_ends_at": game.phase_ends_at.isoformat() if game.phase_ends_at else None,
            "winner_id": game.winner_id, "event_title": event_title, "event_points": event_points}


@sync_to_async
def _kahoot_state(game_id):
    game = KahootGame.objects.select_related("event").get(pk=game_id)
    question = game.event.kahoot_questions.all()[game.current_question] if game.status == KahootGame.Status.PLAYING and game.current_question >= 0 and game.current_question < game.event.kahoot_questions.count() else None
    players = list(game.players.select_related("student").values("student_id", "student__username", "score", "last_answer"))
    return {"game_type": "kahoot_live", "status": game.status, "current_question": game.current_question,
            "question_count": game.event.kahoot_questions.count(),
            "question": ({"prompt": question.prompt, "choices": question.choices} if question else None),
            "players": players, "event_title": game.event.title, "event_points": game.event.max_points}


@sync_to_async
def _pico_state_db(game_id):
    game = PicoParkGame.objects.select_related("event").get(pk=game_id)
    lobby_players = list(game.players.select_related("student").values(
        "student_id", "student__username", "color", "border_color"
    ))
    groups = []
    for group in game.groups.prefetch_related("players__student").order_by("number"):
        member_data = []
        for member in group.players.all():
            position = group.state.get("players", {}).get(str(member.student_id), {})
            member_data.append({
                "student_id": member.student_id,
                "username": member.student.username,
                "color": member.color,
                "border_color": member.border_color,
                "x": position.get("x", 0),
                "y": position.get("y", 0),
            })
        groups.append({
            "id": group.pk, "number": group.number, "phase": group.phase,
            "attempts_left": max(0, 5 - group.attempts_used), "status": group.status,
            "state": group.state, "players": member_data,
        })
    return {"game_type": "pico_park", "status": game.status, "groups": groups, "players": lobby_players,
            "event_title": game.event.title, "event_points": game.event.max_points}


def _pico_snapshot(game_id):
    game = pico_runtime[game_id]
    return {
        "game_type": "pico_park",
        "status": game["status"],
        "groups": sorted(game["groups"].values(), key=lambda group: group["number"]),
        "players": game["players"],
        "event_title": game["event_title"],
        "event_points": game["event_points"],
    }


async def _pico_state(game_id):
    if game_id in pico_runtime:
        return _pico_snapshot(game_id)
    snapshot = await _pico_state_db(game_id)
    if snapshot["status"] == PicoParkGame.Status.PLAYING:
        pico_runtime[game_id] = {
            "status": snapshot["status"],
            "event_title": snapshot["event_title"],
            "event_points": snapshot["event_points"],
            "players": snapshot["players"],
            "groups": {
                group["id"]: {
                    **group,
                    "attempts_used": max(0, 5 - group.get("attempts_left", 5)),
                }
                for group in snapshot["groups"]
            },
        }
        pico_locks[game_id] = asyncio.Lock()
    return snapshot


@sync_to_async
def _persist_pico_checkpoint(game_id, group_id, phase, attempts_used, status, state, game_status, event_points):
    with transaction.atomic():
        group = PicoParkGroup.objects.select_for_update().get(pk=group_id, game_id=game_id)
        newly_won = status == PicoParkGroup.Status.WON and group.status != PicoParkGroup.Status.WON
        group.phase = phase
        group.attempts_used = attempts_used
        group.status = status
        group.state = state
        group.save(update_fields=("phase", "attempts_used", "status", "state"))
        if game_status == PicoParkGame.Status.FINISHED:
            PicoParkGame.objects.filter(pk=game_id).update(status=PicoParkGame.Status.FINISHED)
        if newly_won and event_points > 0:
            student_ids = group.players.values_list("student_id", flat=True)
            Profile.objects.filter(user_id__in=student_ids, role=Profile.Role.STUDENT).update(
                points=F("points") + event_points,
                total_points=F("total_points") + event_points,
            )


async def _state_for(identity):
    if identity["game_type"] in CRYSTAL_GAME_TYPES:
        return await _crystal_state(identity["game_id"])
    if identity["game_type"] == "board_party":
        return await _board_state(identity["game_id"])
    if identity["game_type"] == "pico_park":
        return await _pico_state(identity["game_id"])
    return await _kahoot_state(identity["game_id"])


@sync_to_async
def _board_roll(game_id, user_id):
    with transaction.atomic():
        game = BoardPartyGame.objects.select_for_update().get(pk=game_id)
        if game.status != BoardPartyGame.Status.PLAYING or game.phase != "roll":
            return False
        player = BoardPartyPlayer.objects.select_for_update().filter(game=game, student_id=user_id, card__is_sold=True).first()
        if not player or player.dice is not None:
            return False
        turn_player_id = game.players.filter(dice__isnull=True).order_by("pk").values_list("student_id", flat=True).first()
        if turn_player_id != user_id:
            return False
        roll = random.randint(1, 6)
        player.dice = roll
        player.position = (player.position + roll) % 28
        player.save(update_fields=("dice", "position"))
        space = game.state.get("spaces", [])[player.position]
        if space["kind"] == "bonus":
            player.score += 1
        elif space["kind"] == "penalty":
            player.score = max(0, player.score - 1)
        player.save(update_fields=("score",))
        if not game.players.filter(dice__isnull=True).exists():
            mini = random.choice(("crystals", "click", "boss"))
            game.phase = "minigame"
            game.phase_ends_at = timezone.now() + timedelta(seconds=20)
            ids = list(game.players.values_list("student_id", flat=True))
            game.state.update({
                "minigame": mini, "actions": {}, "alive": ids,
                "positions": {str(uid): {"x": random.uniform(0.08, 0.92), "y": random.uniform(0.08, 0.92)} for uid in ids},
                "crystals": [{"x": random.uniform(0.08, 0.92), "y": random.uniform(0.08, 0.92)} for _ in range(18)],
                "boss": {"x": random.uniform(0.2, 0.8), "y": random.uniform(0.2, 0.8)},
            })
            game.save(update_fields=("phase", "phase_ends_at", "state"))
        return True


@sync_to_async
def _board_action(game_id, user_id, data):
    with transaction.atomic():
        game = BoardPartyGame.objects.select_for_update().get(pk=game_id)
        now = timezone.now()
        if game.status != BoardPartyGame.Status.PLAYING or game.phase != "minigame" or not game.phase_ends_at or game.phase_ends_at <= now:
            return False
        if not game.players.filter(student_id=user_id, card__is_sold=True).exists():
            return False
        mini = game.state.get("minigame")
        actions = game.state.setdefault("actions", {})
        if mini == "click":
            actions[str(user_id)] = min(1000, actions.get(str(user_id), 0) + 1)
        elif mini in ("crystals", "boss"):
            alive = game.state.get("alive", [])
            if user_id not in alive:
                return False
            positions = game.state.setdefault("positions", {})
            point = positions.setdefault(str(user_id), {"x": 0.5, "y": 0.5})
            try:
                x, y = float(data.get("x")), float(data.get("y"))
            except (TypeError, ValueError):
                return False
            if not math.isfinite(x) or not math.isfinite(y):
                return False
            dx, dy = x - point["x"], y - point["y"]
            distance = math.hypot(dx, dy)
            if distance > 0.035:
                x, y = point["x"] + dx * 0.035 / distance, point["y"] + dy * 0.035 / distance
            point["x"], point["y"] = max(0.02, min(0.98, x)), max(0.02, min(0.98, y))
            if mini == "crystals":
                crystals = game.state.setdefault("crystals", [])
                remaining = []
                for crystal in crystals:
                    if math.hypot(crystal["x"] - point["x"], crystal["y"] - point["y"]) < 0.045:
                        actions[str(user_id)] = actions.get(str(user_id), 0) + 1
                        remaining.append({"x": random.uniform(0.05, 0.95), "y": random.uniform(0.05, 0.95)})
                    else:
                        remaining.append(crystal)
                game.state["crystals"] = remaining
        elif mini == "boss":
            actions[str(user_id)] = actions.get(str(user_id), 0) + 1
        game.save(update_fields=("state",))
        return True


@sync_to_async
def _kahoot_answer(game_id, user_id, answer):
    with transaction.atomic():
        game = KahootGame.objects.select_for_update().select_related("event").get(pk=game_id)
        if game.status != KahootGame.Status.PLAYING:
            return False
        player = KahootPlayer.objects.select_for_update().filter(
            game=game, student_id=user_id
        ).filter(Q(card__isnull=True) | Q(card__is_sold=True)).first()
        question = game.event.kahoot_questions.all()[game.current_question]
        try:
            answer = int(answer)
        except (TypeError, ValueError):
            return False
        if not player or player.last_answer is not None or answer not in range(4):
            return False
        player.last_answer = answer
        if answer == question.correct_index:
            player.score += 1000
        player.save(update_fields=("last_answer", "score"))
        return True


def _pico_overlap(x, y, width, height, rect):
    return x < rect["x"] + rect["w"] and x + width > rect["x"] and y < rect["y"] + rect["h"] and y + height > rect["y"]


async def _pico_move(game_id, user_id, data):
    if game_id not in pico_runtime or game_id not in pico_locks:
        return False
    raw_keys = data.get("keys", {}) if isinstance(data, dict) else {}
    if not isinstance(raw_keys, dict):
        raw_keys = {}
    keys = {key: bool(raw_keys.get(key)) for key in ("left", "right", "jump")}
    checkpoint = None
    async with pico_locks[game_id]:
        game = pico_runtime[game_id]
        if game["status"] != PicoParkGame.Status.PLAYING:
            return False
        group = next((g for g in game["groups"].values()
                      if g["status"] == PicoParkGroup.Status.PLAYING
                      and any(p["student_id"] == user_id for p in g["players"])), None)
        if not group:
            return False
        player_width, player_height = 30, 30
        state = group["state"]
        player_states = state.get("players", {})
        point = player_states.get(str(user_id))
        if not point:
            return False
        old_input = point.get("input", {})
        point["input"] = keys
        previous_x, previous_y = point["x"], point["y"]
        box = state.get("box")
        group_members = [p["student_id"] for p in group["players"]]
        pushed_box = False
        if box:
            states = [player_states.get(str(uid), {}) for uid in group_members]

            def at_box_side(player_state, side):
                horizontal_gap = abs((player_state.get("x", 0) + player_width) - box["x"]) if side == "left" else abs(player_state.get("x", 0) - (box["x"] + box["w"]))
                return horizontal_gap <= 9 and player_state.get("y", 0) + player_height > box["y"] and player_state.get("y", 0) < box["y"] + box["h"]

            left_count = sum(p.get("input", {}).get("right") and at_box_side(p, "left") for p in states)
            right_count = sum(p.get("input", {}).get("left") and at_box_side(p, "right") for p in states)
            state["box_push_count"] = max(left_count, right_count)
            state["box_push_required"] = len(states)
            if left_count == len(states) and states:
                box["x"] = min(state["width"] - box["w"], box["x"] + 1.5)
                for p in states:
                    p["x"] = min(state["width"] - player_width, p.get("x", 0) + 1.5)
                pushed_box = True
            elif right_count == len(states) and states:
                box["x"] = max(180, box["x"] - 1.5)
                for p in states:
                    p["x"] = max(0, p.get("x", 0) - 1.5)
                pushed_box = True
        if pushed_box:
            previous_x = point["x"]
        direction = 0 if pushed_box else int(keys["right"]) - int(keys["left"])
        next_x = max(0, min(state["width"] - player_width, previous_x + direction * 10))
        if box and _pico_overlap(next_x, previous_y, player_width, player_height, box):
            next_x = box["x"] - player_width if direction > 0 else box["x"] + box["w"]
        jump_pressed = keys["jump"] and not old_input.get("jump") and point.get("grounded", False)
        vy = -8 if jump_pressed else point.get("vy", 0)
        if not jump_pressed:
            vy = min(14, vy + 0.8)
        next_y = previous_y + vy
        grounded = False
        platforms = list(state.get("platforms", []))
        pit = state.get("pit")
        if pit and state.get("bridge"):
            platforms.append([pit[0], 520, pit[1] - pit[0], 80])
        if box:
            platforms.append([box["x"], box["y"], box["w"], box["h"]])
        for other_id, other in player_states.items():
            if other_id != str(user_id) and previous_y + player_height <= other.get("y", 0) + 5 and next_y + player_height >= other.get("y", 0) and next_x < other.get("x", 0) + player_width and next_x + player_width > other.get("x", 0):
                platforms.append([other["x"], other["y"], player_width, player_height])
        for px, py, pw, ph in platforms:
            if next_x < px + pw and next_x + player_width > px and previous_y + player_height <= py + 5 and next_y + player_height >= py:
                next_y, vy, grounded = py - player_height, 0, True
        point.update({"x": next_x, "y": next_y, "vy": vy, "grounded": grounded, "input": keys})

        failed = next_y > state["height"]
        trap = state.get("trap")
        if trap and any(_pico_overlap(p["x"], p["y"], player_width, player_height, trap) for p in player_states.values()):
            failed = True
        button = state.get("button")
        state["bridge"] = bool(button and any(
            _pico_overlap(p["x"], p["y"], player_width, player_height, button)
            for p in player_states.values()
        ))
        key = state.get("key")
        if key:
            for holder_id, player_state in player_states.items():
                if _pico_overlap(player_state["x"], player_state["y"], player_width, player_height, key):
                    state["key_holder_id"] = int(holder_id)
                    state["has_key"] = True
                    state["key"] = None
                    break
        door = state.get("door")
        key_holder = player_states.get(str(state.get("key_holder_id")))
        if key_holder and door and _pico_overlap(key_holder["x"], key_holder["y"], player_width, player_height, door):
            state["door_open"] = True
        all_entered_door = bool(state.get("door_open") and door and group_members and all(
            _pico_overlap(player_states[str(uid)]["x"], player_states[str(uid)]["y"], player_width, player_height, door)
            for uid in group_members
        ))

        if all_entered_door and not failed:
            if group["phase"] >= 5:
                group["status"] = PicoParkGroup.Status.WON
                group["attempts_left"] = max(0, 5 - group["attempts_used"])
            else:
                group["phase"] += 1
                group["attempts_used"] = 0
                group["attempts_left"] = 5
                group["state"] = _pico_initial_state(group["phase"], group_members)
            checkpoint = (group["id"], group["phase"], group["attempts_used"], group["status"], copy.deepcopy(group["state"]))
        elif failed:
            group["attempts_used"] += 1
            group["attempts_left"] = max(0, 5 - group["attempts_used"])
            if group["attempts_used"] >= 5:
                group["status"] = PicoParkGroup.Status.LOST
            else:
                group["state"] = _pico_initial_state(group["phase"], group_members)
            checkpoint = (group["id"], group["phase"], group["attempts_used"], group["status"], copy.deepcopy(group["state"]))

        if all(g["status"] != PicoParkGroup.Status.PLAYING for g in game["groups"].values()):
            game["status"] = PicoParkGame.Status.FINISHED
        game_status = game["status"]
        event_points = game["event_points"]
    if checkpoint:
        await _persist_pico_checkpoint(game_id, *checkpoint, game_status, event_points)
    return True


@sio.event
async def roll(sid):
    identity = await sio.get_session(sid)
    if identity["game_type"] != "board_party" or identity["teacher"] or not identity["player"]:
        return
    if await _board_roll(identity["game_id"], identity["user_id"]):
        await sio.emit("state", await _board_state(identity["game_id"]), room=identity["room"])


@sio.event
async def board_action(sid, data):
    identity = await sio.get_session(sid)
    if identity["game_type"] != "board_party" or identity["teacher"] or not identity["player"]:
        return
    now = time.monotonic()
    if now - last_actions.get(sid, 0) < 0.08:
        return
    last_actions[sid] = now
    if await _board_action(identity["game_id"], identity["user_id"], data if isinstance(data, dict) else {}):
        await sio.emit("state", await _board_state(identity["game_id"]), room=identity["room"])


@sio.event
async def answer(sid, data):
    identity = await sio.get_session(sid)
    if identity["game_type"] != "kahoot_live" or identity["teacher"] or not identity["player"]:
        return
    if not isinstance(data, dict):
        return
    if await _kahoot_answer(identity["game_id"], identity["user_id"], (data or {}).get("choice")):
        await sio.emit("state", await _kahoot_state(identity["game_id"]), room=identity["room"])


@sio.event
async def pico_input(sid, data):
    identity = await sio.get_session(sid)
    if identity["game_type"] != "pico_park" or identity["teacher"] or not identity["player"] or not isinstance(data, dict):
        return
    now = time.monotonic()
    if now - last_actions.get(sid, 0) < 0.04:
        return
    last_actions[sid] = now
    if await _pico_move(identity["game_id"], identity["user_id"], data):
        await sio.emit("state", await _pico_state(identity["game_id"]), room=identity["room"])
