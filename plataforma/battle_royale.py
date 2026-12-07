"""Persistent lobby and authoritative simulation for the Godot client."""

import math
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import BattleRoyaleMatch as Match
from .models import BattleRoyalePlayer, CardInstance, Profile, Spin, TradingOffer
from .services import WorkflowError

TICK = 0.1
ARENA = 24
COVER = ((-8, -8, 4, 4), (8, 8, 4, 4), (-8, 8, 4, 4), (8, -8, 4, 4), (0, 0, 4, 4))
DISCONNECT = timedelta(seconds=20)
LOBBY_IDLE = timedelta(seconds=30)
LOBBY_DURATION = timedelta(minutes=3)
ROUND_DURATION = timedelta(minutes=3)
NEUTRAL = [0, 0, 0, 0, False]


def authorized(user):
    return (
        user.is_authenticated and user.is_active and not user.is_staff
        and getattr(getattr(user, "profile", None), "role", None) == Profile.Role.STUDENT
    )


def available_cards(student_id):
    return (
        CardInstance.objects.filter(
            owner_id=student_id, is_sold=False, battle_royale_reservation__isnull=True,
        )
        .filter(Q(spin__isnull=True) | Q(spin__status=Spin.Status.CLAIMED))
        .exclude(offers_made__status=TradingOffer.Status.PENDING)
        .exclude(offers_requested__status=TradingOffer.Status.PENDING)
    )


def minimum_players():
    return max(5, settings.BATTLE_ROYALE_MIN_PLAYERS)


def capacity():
    return max(minimum_players(), settings.BATTLE_ROYALE_CAPACITY)


def release_player(match, player):
    match.reserved_cards.filter(pk=player.card_id).update(battle_royale_reservation=None)
    player.delete()


def finish(match, winner=None):
    if not match.active:
        return
    cards = match.reserved_cards
    if winner is None:
        cards.update(battle_royale_reservation=None)
        match.status = Match.Status.CANCELLED
    else:
        cards.update(owner_id=winner, battle_royale_reservation=None)
        match.status = Match.Status.FINISHED
    match.winner_id = winner
    match.active = False
    match.save()


def obstacle_at(x, z):
    return any(abs(x - cx) < w / 2 + 0.35 and abs(z - cz) < d / 2 + 0.35
               for cx, cz, w, d in COVER)


def blocked(x, z, dx, dz, distance):
    # Ray against the horizontal footprint of each floor-to-ceiling obstacle.
    for cx, cz, width, depth in COVER:
        near, far = 0.0, distance
        for origin, direction, center, size in ((x, dx, cx, width), (z, dz, cz, depth)):
            low, high = center - size / 2, center + size / 2
            if abs(direction) < 1e-8:
                if not low <= origin <= high:
                    near, far = 1, 0
                    break
            else:
                a, b = sorted(((low - origin) / direction, (high - origin) / direction))
                near, far = max(near, a), min(far, b)
        if near <= far:
            return True
    return False


def shot_target(shooter, players):
    yaw, pitch = shooter["yaw"], shooter["pitch"]
    dx, dz = -math.sin(yaw) * math.cos(pitch), -math.cos(yaw) * math.cos(pitch)
    closest, hit = 32.0, None
    for target in players:
        if target is shooter or target["hp"] <= 0:
            continue
        tx, tz = target["x"] - shooter["x"], target["z"] - shooter["z"]
        distance = tx * dx + tz * dz
        if not 0 < distance < closest:
            continue
        if tx * tx + tz * tz - distance * distance > 0.65 ** 2:
            continue
        if not blocked(shooter["x"], shooter["z"], dx, dz, distance):
            closest, hit = distance, target
    return hit


def zone_radius(match, now):
    elapsed = (now - match.started_at).total_seconds()
    return max(1.75, 33 - max(0, elapsed - 15) * 0.35)


def advance_round(match, participants, now):
    players = match.board["players"]
    radius = zone_radius(match, now)
    stamp = now.timestamp()
    shooters = []
    for member in participants:
        player = players[str(member.student_id)]
        if now - member.seen_at >= DISCONNECT:
            player["hp"] = 0
        if player["hp"] <= 0:
            continue
        horizontal, forward, yaw, pitch, fire = (
            player["input"] if stamp - player["input_at"] <= 0.3
            else (0, 0, player["yaw"], player["pitch"], False)
        )
        player["yaw"], player["pitch"] = yaw, pitch
        scale = 6 * TICK / max(1, math.hypot(horizontal, forward))
        dx = (math.cos(yaw) * horizontal - math.sin(yaw) * forward) * scale
        dz = (-math.sin(yaw) * horizontal - math.cos(yaw) * forward) * scale
        x, z = player["x"], player["z"]
        next_x = max(-ARENA + 0.35, min(ARENA - 0.35, x + dx))
        if not obstacle_at(next_x, z):
            x = next_x
        next_z = max(-ARENA + 0.35, min(ARENA - 0.35, z + dz))
        if not obstacle_at(x, next_z):
            z = next_z
        player["x"], player["z"] = x, z
        if math.hypot(x, z) > radius:
            player["hp"] = max(0, player["hp"] - 2)
        if fire and player["hp"] > 0:
            shooters.append(player)

    hits = []
    for player in shooters:
        if not player["ammo"] or stamp < player["next_shot"]:
            continue
        player["ammo"] -= 1
        player["next_shot"] = stamp + 0.3
        target = shot_target(player, players.values())
        if target is not None:
            hits.append(target)
    for target in hits:
        target["hp"] = max(0, target["hp"] - 25)

    alive = [int(key) for key, player in players.items() if player["hp"] > 0]
    if len(alive) <= 1 or now >= match.deadline:
        finish(match, alive[0] if len(alive) == 1 else None)


def advance(match, now):
    if not match.active:
        return
    participants = list(match.players.order_by("pk"))
    if match.status == Match.Status.LOBBY:
        if now >= match.deadline:
            finish(match)
            return
        present = []
        for member in participants:
            age = now - member.seen_at
            if age >= LOBBY_IDLE:
                release_player(match, member)
            elif age < timedelta(seconds=3):
                present.append(member)
        ready = match.board.get("ready")
        if len(present) < minimum_players():
            match.board = {}
        elif ready is None:
            match.board = {"ready": now.timestamp() + 5}
        elif now.timestamp() >= ready:
            present_ids = {member.pk for member in present}
            for member in participants:
                if member.pk not in present_ids:
                    release_player(match, member)
            players = {}
            for index, member in enumerate(present):
                angle = index * math.tau / len(present)
                players[str(member.student_id)] = {
                    "x": 19 * math.sin(angle), "z": 19 * math.cos(angle),
                    "yaw": angle, "pitch": 0, "hp": 100, "ammo": 60,
                    "input": NEUTRAL, "input_at": 0, "next_shot": 0,
                }
            match.board = {"players": players}
            match.status = Match.Status.PLAYING
            match.started_at = now
            match.deadline = now + ROUND_DURATION
    else:
        advance_round(match, participants, now)
    match.last_tick = now
    match.save()


def refresh(match, now):
    if match.active and (match.last_tick is None or (now - match.last_tick).total_seconds() >= TICK):
        advance(match, now)


@transaction.atomic
def join(student_id, card_id):
    now = timezone.now()
    match = Match.objects.select_for_update().filter(active=True).first()
    if match:
        refresh(match, now)
    if not match or not match.active:
        match, _ = Match.objects.select_for_update().get_or_create(
            active=True, defaults={"deadline": now + LOBBY_DURATION},
        )
    if match.status != Match.Status.LOBBY:
        raise WorkflowError("Já há uma partida em andamento.")
    if match.players.filter(student_id=student_id).exists():
        raise WorkflowError("Sua aposta já está registrada.")
    if match.players.count() >= capacity():
        raise WorkflowError("O lobby está cheio.")
    card = available_cards(student_id).select_for_update().filter(pk=card_id).first()
    if card is None:
        raise WorkflowError("Esta carta não está disponível para apostar.")
    card.battle_royale_reservation = match
    card.save(update_fields=["battle_royale_reservation"])
    match.players.create(student_id=student_id, card=card, card_name=card.definition.name, seen_at=now)
    return match.pk


@transaction.atomic
def leave(student_id, match_id):
    match = Match.objects.select_for_update().filter(pk=match_id, active=True).first()
    if match is None:
        return
    if match.status != Match.Status.LOBBY:
        raise WorkflowError("A partida já começou. Reconecte para continuar jogando.")
    player = match.players.filter(student_id=student_id).first()
    if player:
        release_player(match, player)
        if not match.players.exists():
            finish(match)
        elif match.players.count() < minimum_players():
            match.board = {}
            match.save(update_fields=["board"])


def snapshot(match, student_id, now):
    players = {
        key: {field: player[field] for field in ("x", "z", "yaw", "pitch", "hp", "ammo")}
        for key, player in match.board.get("players", {}).items()
    }
    return {
        "status": match.status, "me": str(student_id), "players": players,
        "count": (
            match.players.filter(seen_at__gt=now - timedelta(seconds=3)).count()
            if match.status == Match.Status.LOBBY else match.players.count()
        ),
        "minimum": minimum_players(),
        "ready": max(0, math.ceil(match.board.get("ready", now.timestamp()) - now.timestamp())),
        "winner": str(match.winner_id) if match.winner_id else None,
        "winner_name": match.winner.get_username() if match.winner_id else None,
        "cards": [
            f"{name} (#{card_id})"
            for name, card_id in match.players.order_by("pk").values_list("card_name", "card_id")
        ] if match.winner_id else [],
        "arena": ARENA, "cover": COVER,
        "zone": zone_radius(match, now) if match.started_at else None,
    }


@transaction.atomic
def update_player(student_id, match_id, command, connection=None):
    now = timezone.now()
    match = Match.objects.select_for_update().get(pk=match_id, players__student_id=student_id)
    player = match.players.get(student_id=student_id)
    if connection is not None and connection != player.connection:
        return {"status": "replaced"}
    if match.active:
        # Settle expired slots before refreshing presence, including after a process restart.
        refresh(match, now)
        if match.active and not match.players.filter(pk=player.pk).exists():
            return {"status": "expired"}
        if match.active:
            if now - player.seen_at >= timedelta(seconds=1):
                match.players.filter(pk=player.pk).update(seen_at=now)
            if match.status == Match.Status.PLAYING:
                state = match.board["players"][str(student_id)]
                if state["hp"] > 0:
                    state["input"], state["input_at"] = command, now.timestamp()
                    match.save(update_fields=["board"])
    return snapshot(match, student_id, now)


@transaction.atomic
def maintain():
    match = Match.objects.select_for_update().filter(active=True).first()
    if match:
        refresh(match, timezone.now())
