import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from queue import Queue
from threading import Barrier
from unittest.mock import patch

from asgiref.testing import ApplicationCommunicator
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import OperationalError, connections
from django.test import Client, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from . import battle_royale as game
from .battle_royale_socket import controls, websocket
from .models import BattleRoyaleMatch as Match
from .models import CardDefinition, CardInstance, Profile, TradingOffer
from .services import WorkflowError, sell_card, send_card_gift


class BattleRoyaleTests(TransactionTestCase):
    def setUp(self):
        self.now = timezone.now()
        definition = CardDefinition.objects.create(name="Teste", rarity="C")
        self.players = []
        self.cards = []
        for index in range(5):
            user = get_user_model().objects.create_user(username=f"br-{index}")
            Profile.objects.get_or_create(user=user)
            self.players.append(user)
            self.cards.append(CardInstance.objects.create(definition=definition, owner=user))

    def join(self, count=5):
        with patch.object(game.timezone, "now", return_value=self.now):
            for student, card in zip(self.players[:count], self.cards[:count]):
                match_id = game.join(student.pk, card.pk)
        return match_id

    def start(self):
        match_id = self.join()
        for second in range(1, 8):
            with patch.object(game.timezone, "now", return_value=self.now + timedelta(seconds=second)):
                for student in self.players:
                    game.update_player(student.pk, match_id, game.NEUTRAL)
        self.assertEqual(Match.objects.get(pk=match_id).status, Match.Status.PLAYING)
        return match_id

    def test_custody_blocks_card_workflows_and_releases_on_leave(self):
        match_id = self.join(1)
        card, student = self.cards[0], self.players[0]
        with self.assertRaises(WorkflowError):
            game.join(student.pk, card.pk)
        with self.assertRaises(WorkflowError):
            game.join(self.players[1].pk, card.pk)
        with self.assertRaises(WorkflowError):
            sell_card(student=student, card_id=card.pk)
        with self.assertRaises(WorkflowError):
            send_card_gift(sender=student, card_id=card.pk, recipient_username=self.players[1].username)
        with self.assertRaises(ValidationError):
            TradingOffer(
                sender=student, recipient=self.players[1], offered_card=card, requested_card=self.cards[1],
            ).clean()
        game.leave(student.pk, match_id)
        card.refresh_from_db()
        self.assertIsNone(card.battle_royale_reservation_id)
        self.assertEqual(card.owner, student)
        self.assertEqual(Match.objects.get(pk=match_id).status, Match.Status.CANCELLED)

    def test_two_simultaneous_bets_for_same_card(self):
        start = Barrier(2)
        outcomes = Queue()

        def attempt():
            try:
                start.wait(timeout=5)
                for _ in range(50):
                    try:
                        outcomes.put(game.join(self.players[0].pk, self.cards[0].pk))
                        return
                    except WorkflowError:
                        outcomes.put("rejected")
                        return
                    except OperationalError as error:
                        # SQLite's shared in-memory test database reports lock contention
                        # immediately, unlike the on-disk database with a busy timeout.
                        if "locked" not in str(error):
                            raise
                        time.sleep(0.01)
                raise AssertionError("Database stayed locked")
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: attempt(), range(2)))
        results = [outcomes.get_nowait(), outcomes.get_nowait()]
        self.assertEqual(results.count("rejected"), 1)
        self.assertEqual(Match.objects.get(active=True).players.count(), 1)

    def test_four_players_never_start_and_deadline_releases_cards(self):
        match_id = self.join(4)
        for second in range(1, 10):
            with patch.object(game.timezone, "now", return_value=self.now + timedelta(seconds=second)):
                for student in self.players[:4]:
                    state = game.update_player(student.pk, match_id, game.NEUTRAL)
                self.assertEqual(state["status"], "lobby")
                self.assertEqual(state["ready"], 0)
        with patch.object(game.timezone, "now", return_value=self.now + game.LOBBY_DURATION):
            game.maintain()
        self.assertEqual(Match.objects.get(pk=match_id).status, Match.Status.CANCELLED)
        self.assertFalse(CardInstance.objects.filter(battle_royale_reservation__isnull=False).exists())

    def test_reopen_persisted_match_and_award_exactly_once(self):
        match_id = self.start()
        connections.close_all()
        winner = self.players[0]
        for second in (16, 24, 28):
            with patch.object(game.timezone, "now", return_value=self.now + timedelta(seconds=second)):
                state = game.update_player(winner.pk, match_id, game.NEUTRAL)
        self.assertEqual(state["status"], "finished")
        self.assertEqual(state["winner"], str(winner.pk))
        self.assertEqual(len(state["cards"]), 5)
        self.assertEqual(CardInstance.objects.filter(owner=winner, is_sold=False).count(), 5)
        self.assertFalse(CardInstance.objects.filter(battle_royale_reservation__isnull=False).exists())
        CardInstance.objects.filter(pk=self.cards[-1].pk).update(owner=self.players[1])
        game.update_player(winner.pk, match_id, game.NEUTRAL)
        self.assertEqual(CardInstance.objects.filter(owner=winner).count(), 4)

    def test_server_enforces_cover_damage_and_fire_interval(self):
        match_id = self.start()
        match = Match.objects.get(pk=match_id)
        shooter = str(self.players[0].pk)
        target = str(self.players[1].pk)
        players = match.board["players"]
        players[shooter].update(x=0, z=5, yaw=0, pitch=0)
        players[target].update(x=0, z=-5, yaw=0, pitch=0)
        match.save(update_fields=["board"])
        shot = [0, 0, 0, 0, True]
        for delay in (7.1, 7.25):
            with patch.object(game.timezone, "now", return_value=self.now + timedelta(seconds=delay)):
                status = game.update_player(self.players[0].pk, match_id, shot)
        self.assertEqual(status["players"][target]["hp"], 100)
        self.assertEqual(status["players"][shooter]["ammo"], 59)

        match.refresh_from_db()
        match.board["players"][shooter].update(x=4)
        match.board["players"][target].update(x=4)
        match.save(update_fields=["board"])
        for delay in (7.4, 7.55, 7.7):
            with patch.object(game.timezone, "now", return_value=self.now + timedelta(seconds=delay)):
                status = game.update_player(self.players[0].pk, match_id, shot)
        self.assertEqual(status["players"][target]["hp"], 75)
        self.assertEqual(status["players"][shooter]["ammo"], 58)

    def test_restart_after_reconnection_window_returns_every_card(self):
        match_id = self.start()
        connections.close_all()
        with patch.object(game.timezone, "now", return_value=self.now + timedelta(seconds=30)):
            game.maintain()
        self.assertEqual(Match.objects.get(pk=match_id).status, Match.Status.CANCELLED)
        self.assertFalse(CardInstance.objects.filter(battle_royale_reservation__isnull=False).exists())
        for card, student in zip(self.cards, self.players):
            card.refresh_from_db()
            self.assertEqual(card.owner, student)

    def test_socket_requires_live_session_origin_and_one_use_ticket(self):
        match_id = self.join(1)
        url = reverse("battle_royale_ticket", args=[match_id])
        client = Client()
        self.assertEqual(client.post(url).status_code, 302)
        client.force_login(self.players[1])
        self.assertEqual(client.post(url).status_code, 403)
        client.force_login(self.players[0])
        token = client.post(url).json()["ticket"]
        cookie = client.cookies["sessionid"].value.encode()

        async def connect(origin, cookie_value):
            comm = ApplicationCommunicator(websocket, {
                "type": "websocket",
                "headers": [(b"origin", origin), (b"cookie", b"sessionid=" + cookie_value)],
            })
            await comm.send_input({"type": "websocket.connect"})
            return comm, await comm.receive_output()

        async def scenario():
            comm, event = await connect(b"http://testserver", b"")
            self.assertEqual(event["type"], "websocket.close")
            await comm.wait()
            for origin, accepted in ((b"http://other.example", False), (b"http://testserver", True),
                                     (b"http://testserver", False)):
                comm, event = await connect(origin, cookie)
                self.assertEqual(event["type"], "websocket.accept")
                await comm.send_input({"type": "websocket.receive", "text": json.dumps({"ticket": token})})
                if accepted:
                    await comm.send_input({"type": "websocket.receive", "text": json.dumps({
                        "horizontal": 0, "forward": 0, "yaw": 0, "pitch": 0, "fire": False,
                    })})
                    output = await comm.receive_output()
                    self.assertEqual(json.loads(output["text"])["status"], "lobby")
                    await comm.send_input({"type": "websocket.disconnect"})
                else:
                    self.assertEqual((await comm.receive_output())["code"], 1008)
                await comm.wait()

        asyncio.run(scenario())

    def test_rejects_forged_state_and_nonfinite_inputs(self):
        message = {"horizontal": 0, "forward": 0, "yaw": 0, "pitch": 0, "fire": False}
        self.assertEqual(controls(message), game.NEUTRAL)
        for invalid in (dict(message, winner=1), dict(message, yaw=float("nan")), dict(message, forward=2)):
            with self.assertRaises(ValueError):
                controls(invalid)
