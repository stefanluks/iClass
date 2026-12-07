import secrets
import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


CRYSTAL_HUNTERS_V2 = "crystal_hunters_v2"
CRYSTAL_GAME_TYPES = ("crystal_rush", CRYSTAL_HUNTERS_V2)


def submission_upload_path(instance, filename):
    extension = Path(filename).suffix.lower()
    return (
        f"submissions/activity_{instance.activity_id}/"
        f"student_{instance.student_id}/{uuid.uuid4().hex}{extension}"
    )


def special_event_submission_upload_path(instance, filename):
    extension = Path(filename).suffix.lower()
    return (
        f"submissions/special_event_{instance.event_id}/"
        f"student_{instance.submitted_by_id}/{uuid.uuid4().hex}{extension}"
    )


def profile_avatar_upload_path(instance, filename):
    extension = Path(filename).suffix.lower()
    return f"profile_avatars/user_{instance.user_id}/{uuid.uuid4().hex}{extension}"


def generate_join_code():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    while True:
        code = "".join(secrets.choice(alphabet) for _ in range(5))
        if not Classroom.objects.filter(join_code=code).exists():
            return code


class Profile(models.Model):
    class Role(models.TextChoices):
        STUDENT = "student", "Aluno"
        TEACHER = "teacher", "Professor"

    AVATAR_CHOICES = (
        ("0", "Lagarto mágico"),
        ("1", "Programador JavaScript"),
        ("2", "Mago Java"),
        ("3", "Inventora de robôs"),
        ("4", "Programador cyberpunk"),
        ("5", "Cristal"),
        ("6", "Elefante PHP"),
        ("7", "Mascote Go"),
        ("8", "Engrenagem"),
        ("9", "Pássaro dourado"),
        ("custom", "Imagem personalizada"),
    )

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.STUDENT)
    points = models.PositiveIntegerField(default=0)
    coins = models.PositiveIntegerField(default=0)
    total_points = models.PositiveIntegerField(default=0)
    avatar = models.CharField(max_length=8, choices=AVATAR_CHOICES, default="1")
    custom_avatar = models.ImageField(upload_to=profile_avatar_upload_path, blank=True)

    def __str__(self):
        return f"{self.user.username} ({self.get_role_display()})"


class Classroom(models.Model):
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="classrooms"
    )
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    join_code = models.CharField(max_length=5, unique=True, default=generate_join_code)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Enrollment(models.Model):
    classroom = models.ForeignKey(Classroom, on_delete=models.CASCADE, related_name="enrollments")
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="enrollments"
    )
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["classroom", "student"], name="unique_classroom_student")
        ]
        ordering = ["joined_at"]

    def __str__(self):
        return f"{self.student.username} — {self.classroom.name}"


class Activity(models.Model):
    class AnswerType(models.TextChoices):
        TEXT = "text", "Texto"
        IMAGE = "image", "Imagem"
        DOCUMENT = "document", "Documento"
        VIDEO = "video", "Vídeo"

    classroom = models.ForeignKey(Classroom, on_delete=models.CASCADE, related_name="activities")
    title = models.CharField(max_length=160)
    description = models.TextField()
    max_points = models.PositiveIntegerField(default=10)
    answer_type = models.CharField(
        max_length=10,
        choices=AnswerType.choices,
        default=AnswerType.TEXT,
    )
    is_open = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.title} — {self.classroom.name}"


class SpecialEvent(models.Model):
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="special_events"
    )
    title = models.CharField(max_length=160)
    description = models.TextField()
    max_points = models.PositiveIntegerField(default=10)
    game_type = models.CharField(max_length=24, blank=True, default="")
    entry_card_rarity = models.CharField(
        max_length=2,
        choices=(("", "Sem carta"), ("C", "C"), ("B", "B"), ("A", "A"), ("S", "S"), ("S+", "S+")),
        blank=True,
        default="",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


class BoardPartyGame(models.Model):
    class Status(models.TextChoices):
        LOBBY = "lobby", "Lobby"
        PLAYING = "playing", "Em andamento"
        FINISHED = "finished", "Finalizada"

    event = models.OneToOneField(SpecialEvent, on_delete=models.CASCADE, related_name="board_party_game")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.LOBBY)
    round_number = models.PositiveSmallIntegerField(default=0)
    phase = models.CharField(max_length=16, default="lobby")
    phase_ends_at = models.DateTimeField(null=True, blank=True)
    state = models.JSONField(default=dict, blank=True)
    winner_id = models.PositiveBigIntegerField(null=True, blank=True)


class BoardPartyPlayer(models.Model):
    game = models.ForeignKey(BoardPartyGame, on_delete=models.CASCADE, related_name="players")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    card = models.OneToOneField("CardInstance", on_delete=models.PROTECT)
    color = models.CharField(max_length=7)
    border_color = models.CharField(max_length=7, default="#17283c")
    position = models.PositiveSmallIntegerField(default=0)
    score = models.PositiveIntegerField(default=0)
    dice = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("game", "student"), name="unique_board_party_player")]


class KahootGame(models.Model):
    class Status(models.TextChoices):
        LOBBY = "lobby", "Lobby"
        PLAYING = "playing", "Em andamento"
        FINISHED = "finished", "Finalizado"

    event = models.OneToOneField(SpecialEvent, on_delete=models.CASCADE, related_name="kahoot_game")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.LOBBY)
    current_question = models.PositiveSmallIntegerField(default=0)


class KahootQuestion(models.Model):
    event = models.ForeignKey(SpecialEvent, on_delete=models.CASCADE, related_name="kahoot_questions")
    prompt = models.CharField(max_length=500)
    choices = models.JSONField(default=list)
    correct_index = models.PositiveSmallIntegerField(default=0)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "pk"]


class KahootPlayer(models.Model):
    game = models.ForeignKey(KahootGame, on_delete=models.CASCADE, related_name="players")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    card = models.OneToOneField("CardInstance", on_delete=models.PROTECT, null=True, blank=True)
    score = models.PositiveIntegerField(default=0)
    last_answer = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("game", "student"), name="unique_kahoot_player")]


class PicoParkGame(models.Model):
    class Status(models.TextChoices):
        LOBBY = "lobby", "Lobby"
        PLAYING = "playing", "Em andamento"
        FINISHED = "finished", "Finalizado"

    event = models.OneToOneField(SpecialEvent, on_delete=models.CASCADE, related_name="pico_park_game")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.LOBBY)
    started_at = models.DateTimeField(null=True, blank=True)


class PicoParkGroup(models.Model):
    class Status(models.TextChoices):
        PLAYING = "playing", "Em andamento"
        WON = "won", "Concluído"
        LOST = "lost", "Sem tentativas"

    game = models.ForeignKey(PicoParkGame, on_delete=models.CASCADE, related_name="groups")
    number = models.PositiveSmallIntegerField()
    phase = models.PositiveSmallIntegerField(default=1)
    attempts_used = models.PositiveSmallIntegerField(default=0)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PLAYING)
    state = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("game", "number"), name="unique_pico_park_group_number")]


class PicoParkPlayer(models.Model):
    game = models.ForeignKey(PicoParkGame, on_delete=models.CASCADE, related_name="players")
    group = models.ForeignKey(PicoParkGroup, on_delete=models.SET_NULL, related_name="players", null=True, blank=True)
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    card = models.OneToOneField("CardInstance", on_delete=models.PROTECT)
    color = models.CharField(max_length=7)
    border_color = models.CharField(max_length=7, default="#17283c")

    class Meta:
        constraints = [models.UniqueConstraint(fields=("game", "student"), name="unique_pico_park_player")]


class CrystalGame(models.Model):
    class Status(models.TextChoices):
        LOBBY = "lobby", "Lobby"
        PLAYING = "playing", "Em andamento"
        FINISHED = "finished", "Finalizada"

    event = models.OneToOneField(SpecialEvent, on_delete=models.CASCADE, related_name="crystal_game")
    duration_minutes = models.PositiveSmallIntegerField(
        default=3, choices=((1, "1 minuto"), (3, "3 minutos"), (5, "5 minutos"))
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.LOBBY)
    started_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    winner_id = models.PositiveBigIntegerField(null=True, blank=True)
    crystals = models.JSONField(default=list, blank=True)
    lightning = models.JSONField(default=None, null=True, blank=True)
    next_crystal_at = models.DateTimeField(null=True, blank=True)
    next_lightning_at = models.DateTimeField(null=True, blank=True)


class CrystalGamePlayer(models.Model):
    game = models.ForeignKey(CrystalGame, on_delete=models.CASCADE, related_name="players")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    card = models.OneToOneField("CardInstance", on_delete=models.PROTECT, null=True, blank=True)
    color = models.CharField(max_length=7)
    border_color = models.CharField(max_length=7, default="#17283c")
    use_profile_avatar = models.BooleanField(default=False)
    hearts = models.PositiveSmallIntegerField(default=3)
    x = models.FloatField(default=0)
    y = models.FloatField(default=0)
    score = models.PositiveIntegerField(default=0)
    speed_boost = models.BooleanField(default=False)
    speed_boost_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("game", "student"), name="unique_crystal_game_player"),
        ]


class KahootGame(models.Model):
    class Status(models.TextChoices):
        LOBBY = "lobby", "Lobby"
        PLAYING = "playing", "Em andamento"
        FINISHED = "finished", "Finalizado"

    event = models.OneToOneField(SpecialEvent, on_delete=models.CASCADE, related_name="kahoot_game")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.LOBBY)
    current_question = models.PositiveSmallIntegerField(default=0)
    question_started_at = models.DateTimeField(null=True, blank=True)


class KahootQuestion(models.Model):
    event = models.ForeignKey(SpecialEvent, on_delete=models.CASCADE, related_name="kahoot_questions")
    prompt = models.CharField(max_length=500)
    choices = models.JSONField(default=list)
    correct_index = models.PositiveSmallIntegerField(default=0)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "pk"]


class KahootPlayer(models.Model):
    game = models.ForeignKey(KahootGame, on_delete=models.CASCADE, related_name="players")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    card = models.OneToOneField("CardInstance", on_delete=models.PROTECT, null=True, blank=True)
    score = models.PositiveIntegerField(default=0)
    last_answer = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("game", "student"), name="unique_kahoot_player")]


class SpecialEventSubmission(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pendente"
        APPROVED = "approved", "Aprovada"
        REJECTED = "rejected", "Reprovada"

    event = models.ForeignKey(SpecialEvent, on_delete=models.CASCADE, related_name="submissions")
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="special_event_submissions",
    )
    members = models.ManyToManyField(
        settings.AUTH_USER_MODEL, related_name="special_event_memberships"
    )
    answer = models.TextField(max_length=5000, blank=True, default="")
    attachment = models.FileField(
        upload_to=special_event_submission_upload_path, blank=True
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    points_awarded = models.PositiveIntegerField(default=0)
    feedback = models.CharField(max_length=500, blank=True)
    submitted_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["event", "submitted_by"], name="one_special_event_submission_per_student"
            ),
        ]
        ordering = ["submitted_at"]

    def __str__(self):
        return f"{self.submitted_by.username} — {self.event.title}"


class StudentSubmission(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pendente"
        APPROVED = "approved", "Aprovada"
        REJECTED = "rejected", "Rejeitada"

    activity = models.ForeignKey(Activity, on_delete=models.CASCADE, related_name="submissions")
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="submissions"
    )
    answer = models.TextField(max_length=5000, blank=True, default="")
    attachment = models.FileField(upload_to=submission_upload_path, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    points_awarded = models.PositiveIntegerField(default=0)
    feedback = models.CharField(max_length=500, blank=True)
    submitted_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["activity", "student"], name="one_submission_per_activity"),
        ]
        ordering = ["submitted_at"]

    def __str__(self):
        return f"{self.student.username} — {self.activity.title}"


class CardDefinition(models.Model):
    class Rarity(models.TextChoices):
        C = "C", "C"
        B = "B", "B"
        A = "A", "A"
        S = "S", "S"
        S_PLUS = "S+", "S+"

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_cards",
    )
    pack = models.ForeignKey(
        "CardPack",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cards",
    )
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=240)
    rarity = models.CharField(max_length=2, choices=Rarity.choices)
    image = models.CharField(max_length=255, blank=True)
    uploaded_image = models.ImageField(upload_to="cartas/catalogo/", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["rarity", "name"]

    def __str__(self):
        return f"{self.name} [{self.rarity}]"


class CardPack(models.Model):
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_card_packs",
    )
    name = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class SpinRelease(models.Model):
    classroom = models.ForeignKey(Classroom, on_delete=models.CASCADE, related_name="spin_releases")
    title = models.CharField(max_length=100, default="Giro de cartas")
    is_open = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["classroom"],
                condition=Q(is_open=True),
                name="one_open_spin_release_per_classroom",
            )
        ]

    def __str__(self):
        return f"{self.title} — {self.classroom.name}"


class CardInstance(models.Model):
    definition = models.ForeignKey(CardDefinition, on_delete=models.PROTECT, related_name="instances")
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="cards"
    )
    color = models.CharField(max_length=7)
    is_sold = models.BooleanField(default=False)
    acquired_at = models.DateTimeField(auto_now_add=True)
    battle_royale_reservation = models.ForeignKey(
        "BattleRoyaleMatch", null=True, blank=True, on_delete=models.PROTECT,
        related_name="reserved_cards", editable=False,
    )

    class Meta:
        ordering = ["-acquired_at"]

    def __str__(self):
        return f"{self.definition.name} [{self.definition.rarity}] — {self.owner.username}"


class CardGift(models.Model):
    card = models.ForeignKey(CardInstance, on_delete=models.PROTECT, related_name="gifts")
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="card_gifts_sent"
    )
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="card_gifts_received"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=~Q(sender=models.F("recipient")),
                name="card_gift_sender_recipient_differ",
            )
        ]

    def __str__(self):
        return f"{self.sender.username} → {self.recipient.username}: {self.card}"


class PackPurchase(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pendente"
        OPENING = "opening", "Em abertura"
        CLAIMED = "claimed", "Adicionado à coleção"
        FORFEITED = "forfeited", "Perdido"

    PACK_SIZES = ((1, "1 carta"), (5, "5 cartas"), (10, "10 cartas"))

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="pack_purchases"
    )
    pack_size = models.PositiveSmallIntegerField(choices=PACK_SIZES)
    coins_spent = models.PositiveIntegerField(default=0)
    points_spent = models.PositiveIntegerField(default=0)
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Pacote com {self.pack_size} cartas — {self.student.username}"


class ShopItem(models.Model):
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_shop_items",
    )
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    image = models.ImageField(upload_to="loja/itens/", blank=True)
    price = models.PositiveIntegerField(default=100)
    stock = models.PositiveIntegerField(default=3)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} — {self.price} moedas"


class ShopItemPurchase(models.Model):
    item = models.ForeignKey(
        ShopItem, on_delete=models.PROTECT, related_name="purchases"
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="shop_purchases"
    )
    coins_spent = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student.username} — {self.item.name}"


class Spin(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pendente"
        OPENING = "opening", "Em abertura"
        CLAIMED = "claimed", "Adicionada à coleção"
        FORFEITED = "forfeited", "Perdida"

    release = models.ForeignKey(
        SpinRelease,
        on_delete=models.CASCADE,
        related_name="spins",
        null=True,
        blank=True,
    )
    pack_purchase = models.ForeignKey(
        PackPurchase,
        on_delete=models.CASCADE,
        related_name="spins",
        null=True,
        blank=True,
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="spins"
    )
    card = models.OneToOneField(
        CardInstance,
        on_delete=models.SET_NULL,
        related_name="spin",
        null=True,
        blank=True,
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["release", "student"], name="one_spin_per_release_student")
        ]
        ordering = ["-created_at"]

    def __str__(self):
        card_name = self.card.definition.name if self.card_id else self.get_status_display()
        return f"{self.student.username} — {card_name}"


class TradingOffer(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pendente"
        ACCEPTED = "accepted", "Aceita"
        DECLINED = "declined", "Recusada"
        CANCELLED = "cancelled", "Cancelada"

    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="trade_offers_sent"
    )
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="trade_offers_received"
    )
    offered_card = models.ForeignKey(
        CardInstance, on_delete=models.PROTECT, related_name="offers_made"
    )
    requested_card = models.ForeignKey(
        CardInstance, on_delete=models.PROTECT, related_name="offers_requested"
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["offered_card"],
                condition=Q(status="pending"),
                name="one_pending_offer_for_offered_card",
            ),
            models.UniqueConstraint(
                fields=["requested_card"],
                condition=Q(status="pending"),
                name="one_pending_offer_for_requested_card",
            ),
            models.CheckConstraint(
                condition=~Q(offered_card=models.F("requested_card")),
                name="trade_cards_must_differ",
            ),
        ]

    def clean(self):
        super().clean()
        if self.status == self.Status.PENDING and CardInstance.objects.filter(
            pk__in=(self.offered_card_id, self.requested_card_id),
            battle_royale_reservation__isnull=False,
        ).exists():
            raise ValidationError("Uma das cartas está reservada no Battle Royale.")

    def __str__(self):
        return f"{self.offered_card} ↔ {self.requested_card}"


class BattleRoyaleMatch(models.Model):
    class Status(models.TextChoices):
        LOBBY = "lobby", "Lobby"
        PLAYING = "playing", "Em partida"
        FINISHED = "finished", "Encerrada"
        CANCELLED = "cancelled", "Cancelada"

    active = models.BooleanField(default=True)
    status = models.CharField(max_length=10, choices=Status, default=Status.LOBBY)
    board = models.JSONField(default=dict)
    deadline = models.DateTimeField()
    last_tick = models.DateTimeField(null=True)
    started_at = models.DateTimeField(null=True)
    winner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["active"], condition=Q(active=True),
                                    name="battle_royale_one_active_match")
        ]


class BattleRoyalePlayer(models.Model):
    match = models.ForeignKey(BattleRoyaleMatch, related_name="players", on_delete=models.CASCADE)
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    card = models.ForeignKey(CardInstance, on_delete=models.PROTECT)
    card_name = models.CharField(max_length=100)
    seen_at = models.DateTimeField()
    connection = models.CharField(max_length=64, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["match", "student"], name="battle_royale_one_player"),
            models.UniqueConstraint(fields=["match", "card"], name="battle_royale_one_card"),
        ]


class BattleRoyaleTicket(models.Model):
    digest = models.CharField(max_length=64, primary_key=True)
    expires_at = models.DateTimeField(db_index=True)
