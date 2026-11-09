import secrets
from collections import defaultdict

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from .models import (
    CardDefinition,
    CardGift,
    CardInstance,
    Enrollment,
    Profile,
    Spin,
    StudentSubmission,
    TradingOffer,
)

RARITY_WEIGHTS = {"C": 60, "B": 25, "A": 12, "S": 2, "S+": 1}
COMMON_COLORS = ("#4f9d69", "#3787c5", "#9b59b6", "#d27a36", "#e05d73")
User = get_user_model()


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
                points=F("points") + points_awarded,
                total_points=F("total_points") + points_awarded,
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


def _draw_definition():
    definitions = list(
        CardDefinition.objects.filter(
            Q(created_by__isnull=True)
            | Q(created_by__is_staff=True)
            | Q(created_by__profile__role=Profile.Role.TEACHER)
        )
    )
    if not definitions:
        raise WorkflowError("Ainda não há cartas cadastradas para abrir um pacote.")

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
def draw_card(*, student):
    definition = _draw_definition()
    points_spent = Profile.objects.filter(
        user=student,
        role=Profile.Role.STUDENT,
        points__gte=1,
    ).update(points=F("points") - 1)
    if not points_spent:
        raise WorkflowError("Você precisa de pelo menos 1 ponto para abrir um pacote.")

    card = CardInstance.objects.create(
        definition=definition,
        owner=student,
        color=_card_color(definition.rarity),
    )
    return Spin.objects.create(student=student, card=card)


def _forfeit_spin(spin):
    card = spin.card
    spin.status = Spin.Status.FORFEITED
    spin.save(update_fields=("status",))
    if card is not None:
        card.delete()


@transaction.atomic
def start_spin_reveal(*, student, spin_id):
    spin = (
        Spin.objects.select_for_update()
        .select_related("card__definition")
        .filter(pk=spin_id, student=student)
        .first()
    )
    if spin is None:
        return None, False
    if spin.status == Spin.Status.PENDING:
        spin.status = Spin.Status.OPENING
        spin.save(update_fields=("status",))
        return spin, False
    if spin.status == Spin.Status.OPENING:
        _forfeit_spin(spin)
        return None, True
    if spin.status == Spin.Status.FORFEITED:
        return None, False
    return None, False


@transaction.atomic
def claim_spin(*, student, spin_id):
    spin = (
        Spin.objects.select_for_update()
        .filter(pk=spin_id, student=student, status=Spin.Status.OPENING)
        .first()
    )
    if spin is None or spin.card_id is None:
        return False
    spin.status = Spin.Status.CLAIMED
    spin.save(update_fields=("status",))
    return True


@transaction.atomic
def forfeit_spin(*, student, spin_id):
    spin = (
        Spin.objects.select_for_update()
        .filter(
            pk=spin_id,
            student=student,
            status__in=(Spin.Status.PENDING, Spin.Status.OPENING),
        )
        .first()
    )
    if spin is None:
        return False
    _forfeit_spin(spin)
    return True


@transaction.atomic
def forfeit_unresolved_spins(*, student):
    spins = Spin.objects.select_for_update().filter(
        student=student,
        status__in=(Spin.Status.PENDING, Spin.Status.OPENING),
    )
    count = 0
    for spin in spins:
        _forfeit_spin(spin)
        count += 1
    return count


@transaction.atomic
def send_card_gift(*, sender, card_id, recipient_username):
    card = (
        CardInstance.objects.select_for_update()
        .select_related("owner", "definition")
        .filter(pk=card_id)
        .filter(Q(spin__isnull=True) | Q(spin__status=Spin.Status.CLAIMED))
        .first()
    )
    if card is None:
        raise WorkflowError("A carta selecionada não está disponível.")
    if card.owner_id != sender.pk:
        raise PermissionDenied
    if not Profile.objects.filter(user=sender, role=Profile.Role.STUDENT).exists():
        raise PermissionDenied

    recipient = (
        User.objects.select_for_update()
        .filter(
            username=recipient_username,
            is_active=True,
            is_staff=False,
            profile__role=Profile.Role.STUDENT,
        )
        .first()
    )
    if recipient is None or recipient.pk == sender.pk:
        raise WorkflowError("Escolha um colega válido para receber o presente.")

    shared_classroom = Enrollment.objects.filter(
        student=sender,
        classroom__is_active=True,
        classroom__enrollments__student=recipient,
    ).exists()
    if not shared_classroom:
        raise WorkflowError("Só é possível presentear um colega da sua turma.")

    pending_trade = TradingOffer.objects.filter(status=TradingOffer.Status.PENDING).filter(
        Q(offered_card=card) | Q(requested_card=card)
    )
    if pending_trade.exists():
        raise WorkflowError("Esta carta está reservada em uma oferta de troca existente.")

    gift = CardGift.objects.create(card=card, sender=sender, recipient=recipient)
    CardInstance.objects.filter(pk=card.pk, owner=sender).update(owner=recipient)
    return gift
