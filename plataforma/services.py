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
    PackPurchase,
    Profile,
    ShopConfiguration,
    ShopItem,
    ShopItemPurchase,
    SpecialEventSubmission,
    Spin,
    StudentSubmission,
    TradingOffer,
)

RARITY_WEIGHTS = {"C": 60, "B": 25, "A": 12, "S": 2, "S+": 1}
CARD_COIN_VALUES = {"C": 10, "B": 20, "A": 50, "S": 100, "S+": 500}
PACK_POINT_PRICES = {1: 1, 5: 3, 10: 8, 12: 6}
RARE_PACK_POINT_PRICE = 20
RARE_PACK_SIZE = 5
RARE_PACK_RARITIES = {
    CardDefinition.Rarity.A,
    CardDefinition.Rarity.S,
    CardDefinition.Rarity.S_PLUS,
}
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
                coins=F("coins") + points_awarded,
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


@transaction.atomic
def cancel_submission(*, submission_id, user):
    submission = (
        StudentSubmission.objects.select_for_update()
        .select_related("activity__classroom")
        .get(pk=submission_id)
    )
    activity = submission.activity
    classroom = activity.classroom
    teacher_can_manage = (
        (
            user.is_staff
            or Profile.objects.filter(user=user, role=Profile.Role.TEACHER).exists()
        )
        and classroom.teacher_id == user.pk
    )
    student_can_cancel = (
        Profile.objects.filter(user=user, role=Profile.Role.STUDENT).exists()
        and submission.student_id == user.pk
        and classroom.is_active
        and Enrollment.objects.filter(classroom=classroom, student=user).exists()
    )
    if not teacher_can_manage and not student_can_cancel:
        raise PermissionDenied
    if not activity.is_open:
        raise WorkflowError("Não é possível cancelar uma resposta de atividade encerrada.")
    if submission.status == StudentSubmission.Status.APPROVED:
        raise WorkflowError(
            "Respostas aprovadas não podem ser canceladas porque os pontos já foram concedidos."
        )
    if not teacher_can_manage and submission.status != StudentSubmission.Status.PENDING:
        raise WorkflowError("Alunos só podem cancelar respostas pendentes.")

    activity_id = activity.pk
    submission.delete()
    return activity_id, teacher_can_manage


def grade_special_event_submission(
    *, submission_id, teacher, action, points_awarded, feedback
):
    with transaction.atomic():
        submission = (
            SpecialEventSubmission.objects.select_for_update()
            .select_related("event__teacher")
            .get(pk=submission_id)
        )
        if submission.event.teacher_id != teacher.pk:
            raise PermissionDenied
        if submission.status != SpecialEventSubmission.Status.PENDING:
            raise WorkflowError("Esta entrega já foi corrigida.")

        if action == "approve":
            if points_awarded is None or not 0 <= points_awarded <= submission.event.max_points:
                raise WorkflowError("A pontuação precisa estar dentro do limite do evento.")
            submission.status = SpecialEventSubmission.Status.APPROVED
            submission.points_awarded = points_awarded
            member_ids = submission.members.values_list("pk", flat=True)
            Profile.objects.filter(
                user_id__in=member_ids,
                role=Profile.Role.STUDENT,
            ).update(
                points=F("points") + points_awarded,
                coins=F("coins") + points_awarded,
                total_points=F("total_points") + points_awarded,
            )
        elif action == "reject":
            submission.status = SpecialEventSubmission.Status.REJECTED
            submission.points_awarded = 0
        else:
            raise WorkflowError("Ação de correção inválida.")

        submission.feedback = feedback
        submission.reviewed_at = timezone.now()
        submission.save(
            update_fields=("status", "points_awarded", "feedback", "reviewed_at")
        )
        return submission


def _draw_definitions(*, rarities=None):
    definitions = list(available_card_definitions())
    if rarities is not None:
        definitions = [definition for definition in definitions if definition.rarity in rarities]
    if not definitions:
        if rarities is not None:
            raise WorkflowError(
                "Não há cartas de raridade A, S ou S+ disponíveis para o pacote raro."
            )
        raise WorkflowError("Ainda não há cartas cadastradas para abrir um pacote.")

    by_rarity = defaultdict(list)
    for definition in definitions:
        by_rarity[definition.rarity].append(definition)
    available_weights = {
        rarity: weight for rarity, weight in RARITY_WEIGHTS.items() if rarity in by_rarity
    }
    return by_rarity, available_weights


def available_card_definitions():
    return CardDefinition.objects.filter(
        Q(created_by__isnull=True)
        | Q(created_by__is_staff=True)
        | Q(created_by__profile__role=Profile.Role.TEACHER)
    )


def _draw_definition(draw_data):
    by_rarity, available_weights = draw_data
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
def purchase_pack(*, student, pack_size, pack_type=PackPurchase.Type.NORMAL):
    if pack_type == PackPurchase.Type.RARE:
        if pack_size != RARE_PACK_SIZE:
            raise WorkflowError("O pacote raro deve conter exatamente 5 cartas.")
        price = RARE_PACK_POINT_PRICE
        draw_data = _draw_definitions(rarities=RARE_PACK_RARITIES)
    elif pack_type == PackPurchase.Type.NORMAL:
        price = PACK_POINT_PRICES.get(pack_size)
        if price is None:
            raise WorkflowError("Selecione um pacote válido.")
        draw_data = _draw_definitions()
    else:
        raise WorkflowError("Selecione um pacote válido.")

    profile = (
        Profile.objects.select_for_update()
        .filter(user=student, role=Profile.Role.STUDENT)
        .first()
    )
    if profile is None:
        raise PermissionDenied
    if profile.points < price:
        raise WorkflowError("Você não tem pontos suficientes para este pacote.")

    profile.points -= price
    profile.save(update_fields=("points",))
    pack = PackPurchase.objects.create(
        student=student,
        pack_size=pack_size,
        pack_type=pack_type,
        points_spent=price,
    )
    for _ in range(pack_size):
        definition = _draw_definition(draw_data)
        card = CardInstance.objects.create(
            definition=definition,
            owner=student,
            color=_card_color(definition.rarity),
        )
        Spin.objects.create(student=student, card=card, pack_purchase=pack)
    return pack


@transaction.atomic
def purchase_shop_item(*, student, item_id):
    if not ShopConfiguration.get_solo().purchases_enabled:
        raise WorkflowError("As compras da loja estão desativadas no momento.")
    item = ShopItem.objects.select_for_update().filter(pk=item_id, is_active=True).first()
    if item is None:
        raise WorkflowError("Este item não está disponível na loja.")
    if item.stock == 0:
        raise WorkflowError("Este item está esgotado.")
    profile = (
        Profile.objects.select_for_update()
        .filter(user=student, role=Profile.Role.STUDENT)
        .first()
    )
    if profile is None:
        raise PermissionDenied
    if profile.coins < item.price:
        raise WorkflowError("Você não tem moedas suficientes para este item.")

    profile.coins -= item.price
    profile.save(update_fields=("coins",))
    item.stock -= 1
    item.save(update_fields=("stock",))
    purchase = ShopItemPurchase.objects.create(
        item=item,
        student=student,
        coins_spent=item.price,
    )
    from .game_socket import broadcast_shop_stock_update

    transaction.on_commit(
        lambda: broadcast_shop_stock_update(item.pk, item.stock)
    )
    return purchase


def _forfeit_spin(spin):
    card = spin.card
    spin.status = Spin.Status.FORFEITED
    spin.save(update_fields=("status",))
    if card is not None:
        card.delete()


@transaction.atomic
def start_pack_reveal(*, student, pack_id):
    pack = (
        PackPurchase.objects.select_for_update()
        .filter(pk=pack_id, student=student)
        .first()
    )
    if pack is None:
        return None, False
    if pack.status == PackPurchase.Status.PENDING:
        spins = list(
            pack.spins.select_for_update().select_related("card__definition").all()
        )
        if len(spins) != pack.pack_size or any(spin.card_id is None for spin in spins):
            _forfeit_pack(pack, spins)
            return None, True
        pack.status = PackPurchase.Status.OPENING
        pack.save(update_fields=("status",))
        pack.spins.update(status=Spin.Status.OPENING)
        return pack, False
    if pack.status == PackPurchase.Status.OPENING:
        _forfeit_pack(
            pack,
            list(pack.spins.select_for_update().select_related("card").all()),
        )
        return None, True
    return None, False


@transaction.atomic
def claim_pack(*, student, pack_id):
    pack = (
        PackPurchase.objects.select_for_update()
        .filter(pk=pack_id, student=student, status=PackPurchase.Status.OPENING)
        .first()
    )
    if pack is None:
        return False
    spins = list(pack.spins.select_for_update().all())
    if len(spins) != pack.pack_size or any(
        spin.status != Spin.Status.OPENING or spin.card_id is None for spin in spins
    ):
        return False
    pack.spins.update(status=Spin.Status.CLAIMED)
    pack.status = PackPurchase.Status.CLAIMED
    pack.save(update_fields=("status",))
    return True


@transaction.atomic
def abandon_pack(*, student, pack_id):
    pack = (
        PackPurchase.objects.select_for_update()
        .filter(
            pk=pack_id,
            student=student,
            status__in=(PackPurchase.Status.PENDING, PackPurchase.Status.OPENING),
        )
        .first()
    )
    if pack is None:
        return False
    _forfeit_pack(pack, list(pack.spins.select_for_update().select_related("card").all()))
    return True


def _forfeit_pack(pack, spins):
    for spin in spins:
        _forfeit_spin(spin)
    pack.status = PackPurchase.Status.FORFEITED
    pack.save(update_fields=("status",))


@transaction.atomic
def forfeit_unresolved_spins(*, student):
    packs = PackPurchase.objects.select_for_update().filter(
        student=student,
        status__in=(PackPurchase.Status.PENDING, PackPurchase.Status.OPENING),
    )
    count = 0
    for pack in packs:
        spins = list(pack.spins.select_for_update().select_related("card").all())
        _forfeit_pack(pack, spins)
        count += len(spins)

    spins = Spin.objects.select_for_update().filter(
        student=student,
        pack_purchase__isnull=True,
        status__in=(Spin.Status.PENDING, Spin.Status.OPENING),
    )
    for spin in spins:
        _forfeit_spin(spin)
        count += 1
    return count


@transaction.atomic
def sell_card(*, student, card_id):
    card = (
        CardInstance.objects.select_for_update()
        .select_related("definition")
        .filter(pk=card_id, owner=student, is_sold=False)
        .filter(battle_royale_reservation__isnull=True)
        .filter(Q(spin__isnull=True) | Q(spin__status=Spin.Status.CLAIMED))
        .first()
    )
    if card is None:
        raise WorkflowError("Esta carta não está disponível para venda.")
    if not Profile.objects.filter(user=student, role=Profile.Role.STUDENT).exists():
        raise PermissionDenied

    pending_trade = TradingOffer.objects.filter(status=TradingOffer.Status.PENDING).filter(
        Q(offered_card=card) | Q(requested_card=card)
    )
    if pending_trade.exists():
        raise WorkflowError("Não é possível vender uma carta reservada em uma troca.")

    coin_value = CARD_COIN_VALUES.get(card.definition.rarity)
    if coin_value is None:
        raise WorkflowError("Não foi possível determinar o valor desta carta.")
    profile = Profile.objects.select_for_update().get(user=student)
    profile.coins += coin_value
    profile.save(update_fields=("coins",))
    card.is_sold = True
    card.save(update_fields=("is_sold",))
    return coin_value


@transaction.atomic
def sell_selected_cards(*, student, card_ids):
    card_ids = set(card_ids)
    if not card_ids:
        raise WorkflowError("Selecione ao menos uma carta para vender.")

    cards = list(
        CardInstance.objects.select_for_update()
        .select_related("definition")
        .filter(pk__in=card_ids, owner=student, is_sold=False)
        .filter(battle_royale_reservation__isnull=True)
        .filter(Q(spin__isnull=True) | Q(spin__status=Spin.Status.CLAIMED))
        .exclude(offers_made__status=TradingOffer.Status.PENDING)
        .exclude(offers_requested__status=TradingOffer.Status.PENDING)
        .distinct()
    )
    if len(cards) != len(card_ids):
        raise WorkflowError(
            "Uma ou mais cartas selecionadas não estão disponíveis para venda."
        )
    return _sell_cards(student=student, cards=cards)


def _sell_cards(*, student, cards):
    if not cards:
        raise WorkflowError("Você não tem cartas disponíveis para vender.")
    if not Profile.objects.filter(user=student, role=Profile.Role.STUDENT).exists():
        raise PermissionDenied
    profile = Profile.objects.select_for_update().get(user=student)

    coin_value = 0
    for card in cards:
        value = CARD_COIN_VALUES.get(card.definition.rarity)
        if value is None:
            raise WorkflowError("Não foi possível determinar o valor de uma das cartas.")
        coin_value += value

    profile.coins += coin_value
    profile.save(update_fields=("coins",))
    CardInstance.objects.filter(pk__in=[card.pk for card in cards]).update(is_sold=True)
    return len(cards), coin_value


@transaction.atomic
def sell_all_cards(*, student):
    cards = list(
        CardInstance.objects.select_for_update()
        .select_related("definition")
        .filter(owner=student, is_sold=False)
        .filter(battle_royale_reservation__isnull=True)
        .filter(Q(spin__isnull=True) | Q(spin__status=Spin.Status.CLAIMED))
        .exclude(offers_made__status=TradingOffer.Status.PENDING)
        .exclude(offers_requested__status=TradingOffer.Status.PENDING)
        .distinct()
    )
    return _sell_cards(student=student, cards=cards)


@transaction.atomic
def send_card_gift(*, sender, card_id, recipient_username):
    card = (
        CardInstance.objects.select_for_update()
        .select_related("owner", "definition")
        .filter(pk=card_id, is_sold=False)
        .filter(battle_royale_reservation__isnull=True)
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
