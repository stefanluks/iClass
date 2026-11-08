import secrets
from collections import defaultdict

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone

from .models import (
    CardDefinition,
    CardInstance,
    Enrollment,
    Profile,
    Spin,
    SpinRelease,
    StudentSubmission,
    TradingOffer,
)

RARITY_WEIGHTS = {"C": 60, "B": 25, "A": 12, "S": 2, "S+": 1}
COMMON_COLORS = ("#4f9d69", "#3787c5", "#9b59b6", "#d27a36", "#e05d73")


class WorkflowError(Exception):
    pass


def approve_submission(*, submission_id, teacher, action, points_awarded, feedback):
    with transaction.atomic():
        submission = (
            StudentSubmission.objects.select_for_update()
            .select_related("activity__classroom")
            .get(pk=submission_id)
        )
        if submission.activity.classroom.teacher_id != teacher.pk:
            raise PermissionDenied
        if submission.status != StudentSubmission.Status.PENDING:
            raise WorkflowError("Esta resposta já foi corrigida.")

        if action == "approve":
            if points_awarded is None or not 0 <= points_awarded <= submission.activity.max_points:
                raise WorkflowError("A pontuação precisa estar dentro do limite da atividade.")
            submission.status = StudentSubmission.Status.APPROVED
            submission.points_awarded = points_awarded
            Profile.objects.filter(user=submission.student).update(
                points=F("points") + points_awarded
            )
        elif action == "reject":
            submission.status = StudentSubmission.Status.REJECTED
            submission.points_awarded = 0
        else:
            raise WorkflowError("Ação de correção inválida.")

        submission.feedback = feedback
        submission.reviewed_at = timezone.now()
        submission.save(
            update_fields=("status", "points_awarded", "feedback", "reviewed_at")
        )
        return submission


def _draw_definition(release):
    definitions = list(
        CardDefinition.objects.filter(
            Q(created_by__isnull=True) | Q(created_by_id=release.classroom.teacher_id)
        )
    )
    if not definitions:
        raise WorkflowError("Ainda não há cartas disponíveis para este giro.")

    by_rarity = defaultdict(list)
    for definition in definitions:
        by_rarity[definition.rarity].append(definition)
    available_weights = {
        rarity: weight for rarity, weight in RARITY_WEIGHTS.items() if rarity in by_rarity
    }
    roll = secrets.randbelow(sum(available_weights.values()))
    for rarity, weight in available_weights.items():
        if roll < weight:
            return secrets.choice(by_rarity[rarity])
        roll -= weight
    raise WorkflowError("Não foi possível sortear uma carta.")


def _card_color(rarity):
    if rarity == CardDefinition.Rarity.S:
        return "#c0c6d0"
    if rarity == CardDefinition.Rarity.S_PLUS:
        return "#d4af37"
    return secrets.choice(COMMON_COLORS)


@transaction.atomic
def draw_card(*, student, release_id):
    release = SpinRelease.objects.select_for_update().select_related("classroom").get(
        pk=release_id
    )
    if not release.is_open:
        raise WorkflowError("Este giro já foi encerrado.")
    if not Enrollment.objects.filter(classroom=release.classroom, student=student).exists():
        raise PermissionDenied
    if Spin.objects.filter(release=release, student=student).exists():
        raise WorkflowError("Você já girou nesta liberação.")

    definition = _draw_definition(release)
    card = CardInstance.objects.create(
        definition=definition,
        owner=student,
        color=_card_color(definition.rarity),
    )
    try:
        return Spin.objects.create(release=release, student=student, card=card)
    except IntegrityError as error:
        raise WorkflowError("Você já girou nesta liberação.") from error


def offer_trade(*, sender, recipient, offered_card, requested_card):
    if sender == recipient or offered_card.pk == requested_card.pk:
        raise WorkflowError("A oferta de troca não é válida.")
    try:
        with transaction.atomic():
            cards = {
                card.pk: card
                for card in CardInstance.objects.select_for_update()
                .filter(pk__in=(offered_card.pk, requested_card.pk))
                .order_by("pk")
            }
            offered = cards.get(offered_card.pk)
            requested = cards.get(requested_card.pk)
            if offered is None or requested is None:
                raise WorkflowError("Uma das cartas não existe mais.")
            if offered.owner_id != sender.pk or requested.owner_id != recipient.pk:
                raise PermissionDenied

            sender_classes = Enrollment.objects.filter(student=sender).values_list(
                "classroom_id", flat=True
            )
            if not Enrollment.objects.filter(
                classroom_id__in=sender_classes,
                classroom__is_active=True,
                student=recipient,
            ).exists():
                raise PermissionDenied

            return TradingOffer.objects.create(
                sender=sender,
                recipient=recipient,
                offered_card=offered,
                requested_card=requested,
            )
    except IntegrityError as error:
        raise WorkflowError("Uma das cartas já está em outra oferta.") from error


@transaction.atomic
def resolve_trade(*, offer_id, user, action):
    offer = (
        TradingOffer.objects.select_for_update()
        .select_related("sender", "recipient", "offered_card", "requested_card")
        .get(pk=offer_id)
    )
    if offer.status != TradingOffer.Status.PENDING:
        raise WorkflowError("Esta oferta já foi encerrada.")

    if action == "cancel" and offer.sender_id != user.pk:
        raise PermissionDenied
    if action in ("accept", "decline") and offer.recipient_id != user.pk:
        raise PermissionDenied
    if action not in ("cancel", "accept", "decline"):
        raise WorkflowError("Ação de troca inválida.")

    if action == "accept":
        if (
            offer.offered_card.owner_id != offer.sender_id
            or offer.requested_card.owner_id != offer.recipient_id
        ):
            raise WorkflowError("A propriedade de uma das cartas mudou; a troca foi cancelada.")
        CardInstance.objects.filter(pk=offer.offered_card_id).update(owner=offer.recipient)
        CardInstance.objects.filter(pk=offer.requested_card_id).update(owner=offer.sender)
        offer.status = TradingOffer.Status.ACCEPTED
    elif action == "decline":
        offer.status = TradingOffer.Status.DECLINED
    else:
        offer.status = TradingOffer.Status.CANCELLED

    offer.save(update_fields=("status", "updated_at"))
    return offer
