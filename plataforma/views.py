from functools import wraps
from pathlib import Path
import re
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from asgiref.sync import async_to_sync
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Case, Exists, IntegerField, OuterRef, Q, Sum, Value, When
from django.forms import formset_factory
from django.http import FileResponse, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .forms import (
    ActivityForm,
    CardDefinitionForm,
    CardPackForm,
    CardGiftForm,
    ClassroomForm,
    GradeForm,
    ProfileEditForm,
    ShopItemForm,
    SpecialEventForm,
    SpecialEventSubmissionForm,
    StudentRegistrationForm,
    SubmissionForm,
    VIDEO_TYPES,
    special_event_member_queryset,
)
from .models import (
    Activity,
    BoardPartyGame,
    BoardPartyPlayer,
    CardDefinition,
    CardInstance,
    CRYSTAL_GAME_TYPES,
    CRYSTAL_HUNTERS_V2,
    CrystalGame,
    CrystalGamePlayer,
    KahootGame,
    KahootPlayer,
    KahootQuestion,
    PicoParkGame,
    PicoParkGroup,
    PicoParkPlayer,
    CardPack,
    Classroom,
    Enrollment,
    Profile,
    ShopConfiguration,
    ShopItem,
    ShopItemPurchase,
    SpecialEvent,
    SpecialEventSubmission,
    Spin,
    StudentSubmission,
    TradingOffer,
)
from .services import (
    CARD_COIN_VALUES,
    PACK_POINT_PRICES,
    WorkflowError,
    abandon_pack as abandon_pack_service,
    approve_submission,
    cancel_submission as cancel_submission_service,
    claim_pack,
    forfeit_unresolved_spins,
    purchase_pack as purchase_pack_service,
    purchase_shop_item as purchase_shop_item_service,
    send_card_gift,
    sell_all_cards as sell_all_cards_service,
    sell_card as sell_card_service,
    sell_selected_cards as sell_selected_cards_service,
    start_pack_reveal,
    grade_special_event_submission as grade_special_event_submission_service,
)

def has_role(user, role):
    profile = getattr(user, "profile", None)
    return user.is_authenticated and profile is not None and profile.role == role


def role_required(role):
    def decorate(view):
        @login_required
        @wraps(view)
        def guarded(request, *args, **kwargs):
            if role == Profile.Role.TEACHER and request.user.is_staff:
                return view(request, *args, **kwargs)
            if not has_role(request.user, role):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return guarded

    return decorate


teacher_required = role_required(Profile.Role.TEACHER)
student_required = role_required(Profile.Role.STUDENT)


def home(request):
    context = {}
    if request.user.is_authenticated and (
        request.user.is_staff or has_role(request.user, Profile.Role.TEACHER)
    ):
        context["classrooms"] = Classroom.objects.filter(teacher=request.user)
        context["special_events"] = SpecialEvent.objects.filter(
            teacher=request.user, is_active=True
        )
    elif request.user.is_authenticated and has_role(request.user, Profile.Role.STUDENT):
        context["enrollments"] = Enrollment.objects.filter(student=request.user).select_related(
            "classroom"
        )
        context["special_events"] = SpecialEvent.objects.filter(
            teacher__classrooms__is_active=True,
            teacher__classrooms__enrollments__student=request.user,
            is_active=True,
        ).distinct()
    return render(request, "plataforma/home.html", context)


@login_required
def ranking(request):
    students = (
        Profile.objects.filter(
            role=Profile.Role.STUDENT,
            user__is_active=True,
            user__is_staff=False,
        )
        .select_related("user")
        .order_by("-total_points", "user__username")
    )
    return render(request, "plataforma/ranking.html", {"students": students})


CARD_RARITY_ORDER = (
    CardDefinition.Rarity.S_PLUS,
    CardDefinition.Rarity.S,
    CardDefinition.Rarity.A,
    CardDefinition.Rarity.B,
    CardDefinition.Rarity.C,
)


def order_card_inventory(inventory):
    return inventory.order_by(
        Case(
            *(
                When(definition__rarity=rarity, then=Value(order))
                for order, rarity in enumerate(CARD_RARITY_ORDER)
            ),
            default=Value(len(CARD_RARITY_ORDER)),
            output_field=IntegerField(),
        ),
        "definition__name",
        "definition_id",
        "pk",
    )


def card_coin_value_expression(rarity_field):
    return Case(
        *(
            When(**{rarity_field: rarity}, then=Value(value))
            for rarity, value in CARD_COIN_VALUES.items()
        ),
        default=Value(0),
        output_field=IntegerField(),
    )


def student_collection_inventory(student):
    return order_card_inventory(
        CardInstance.objects.filter(owner=student, is_sold=False)
        .filter(Q(spin__isnull=True) | Q(spin__status=Spin.Status.CLAIMED))
        .select_related("definition")
    )


def group_inventory_by_pack(inventory):
    sections_by_name = {}
    for card in inventory:
        pack = card.definition.pack
        name = pack.name if pack else "iClass"
        sections_by_name.setdefault(name, []).append(card)
    return [
        {"name": name, "cards": sections_by_name[name]}
        for name in sorted(sections_by_name, key=lambda value: (value != "iClass", value.casefold()))
    ]


@login_required
@never_cache
def ranking_student_collection(request, student_id):
    profile = get_object_or_404(
        Profile.objects.select_related("user"),
        user_id=student_id,
        role=Profile.Role.STUDENT,
        user__is_active=True,
        user__is_staff=False,
    )
    return render(
        request,
        "plataforma/student_collection.html",
        {
            "classroom": None,
            "student": profile.user,
            "sections": group_inventory_by_pack(student_collection_inventory(profile.user)),
        },
    )


@login_required
def available_cards(request):
    if not (
        request.user.is_staff
        or has_role(request.user, Profile.Role.TEACHER)
        or has_role(request.user, Profile.Role.STUDENT)
    ):
        raise PermissionDenied
    cards = CardDefinition.objects.annotate(
        coin_value=card_coin_value_expression("rarity")
    )
    default_cards = cards.filter(pack__isnull=True)
    packs = CardPack.objects.all()
    sections = [
        {"name": "iClass", "cards": default_cards}
    ] if default_cards.exists() or not packs.exists() else []
    sections.extend(
        {"name": pack.name, "cards": cards.filter(pack=pack)}
        for pack in packs
    )
    return render(
        request,
        "plataforma/available_cards.html",
        {"sections": sections, "has_cards": CardDefinition.objects.exists()},
    )


@login_required
def edit_profile(request):
    form = ProfileEditForm(request.POST or None, request.FILES or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        request.user.username = form.cleaned_data["username"]
        request.user.email = form.cleaned_data["email"]
        request.user.save(update_fields=("username", "email"))

        profile = request.user.profile
        old_avatar_name = profile.custom_avatar.name
        old_avatar_storage = profile.custom_avatar.storage
        profile.avatar = form.cleaned_data["avatar"]
        if profile.avatar == "custom":
            uploaded_avatar = form.cleaned_data["avatar_image"]
            if uploaded_avatar:
                profile.custom_avatar = uploaded_avatar
            profile.save(update_fields=("avatar", "custom_avatar"))
        else:
            profile.custom_avatar = ""
            profile.save(update_fields=("avatar", "custom_avatar"))
        if old_avatar_name and old_avatar_name != profile.custom_avatar.name:
            old_avatar_storage.delete(old_avatar_name)

        messages.success(request, "Seu perfil foi atualizado.")
        return redirect("edit_profile")
    return render(request, "plataforma/profile.html", {"form": form})


def signup(request):
    if request.user.is_authenticated:
        return redirect("home")
    form = StudentRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, "Conta criada! Entre em uma turma com o código do professor.")
        return redirect("home")
    return render(request, "plataforma/signup.html", {"form": form})


@teacher_required
def create_classroom(request):
    form = ClassroomForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        classroom = form.save(commit=False)
        classroom.teacher = request.user
        classroom.save()
        messages.success(request, f"Turma criada. Código de entrada: {classroom.join_code}")
        return redirect("classroom_detail", classroom_id=classroom.pk)
    return render(request, "plataforma/form_page.html", {
        "title": "Criar turma",
        "form": form,
        "submit_label": "Criar turma",
        "wide_form": True,
    })


@student_required
@require_POST
def join_classroom(request):
    code = request.POST.get("join_code", "").strip().upper()
    classroom = Classroom.objects.filter(join_code=code, is_active=True).first()
    if classroom is None:
        messages.error(request, "Não encontramos uma turma ativa com esse código.")
        return redirect("home")
    if Enrollment.objects.filter(classroom=classroom, student=request.user).exists():
        messages.info(request, "Você já está nesta turma.")
    else:
        try:
            with transaction.atomic():
                Enrollment.objects.create(classroom=classroom, student=request.user)
            messages.success(request, f"Você entrou na turma {classroom.name}.")
        except IntegrityError:
            messages.info(request, "Você já está nesta turma.")
    return redirect("classroom_detail", classroom_id=classroom.pk)


def classroom_for_user(request, classroom_id):
    classroom = get_object_or_404(Classroom, pk=classroom_id, is_active=True)
    if classroom.teacher_id == request.user.pk and (
        request.user.is_staff or has_role(request.user, Profile.Role.TEACHER)
    ):
        return classroom
    if has_role(request.user, Profile.Role.STUDENT) and Enrollment.objects.filter(
        classroom=classroom, student=request.user
    ).exists():
        return classroom
    raise PermissionDenied


@login_required
def classroom_detail(request, classroom_id):
    classroom = classroom_for_user(request, classroom_id)
    return render(
        request,
        "plataforma/classroom_detail.html",
        {
            "classroom": classroom,
            "activities": classroom.activities.all(),
            "students": classroom.enrollments.filter(
                student__profile__role=Profile.Role.STUDENT,
                student__is_active=True,
                student__is_staff=False,
            ).select_related("student").order_by("student__username"),
            "is_teacher": classroom.teacher_id == request.user.pk,
        },
    )


@login_required
@never_cache
def student_classroom_collection(request, classroom_id, student_id):
    classroom = classroom_for_user(request, classroom_id)
    enrollment = get_object_or_404(
        classroom.enrollments.select_related("student"),
        student_id=student_id,
        student__profile__role=Profile.Role.STUDENT,
        student__is_active=True,
        student__is_staff=False,
    )
    return render(
        request,
        "plataforma/student_collection.html",
        {
            "classroom": classroom,
            "student": enrollment.student,
            "sections": group_inventory_by_pack(student_collection_inventory(enrollment.student)),
        },
    )


@teacher_required
def create_activity(request, classroom_id):
    classroom = get_object_or_404(Classroom, pk=classroom_id, teacher=request.user, is_active=True)
    form = ActivityForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        activity = form.save(commit=False)
        activity.classroom = classroom
        activity.save()
        messages.success(request, "Atividade criada.")
        return redirect("classroom_detail", classroom_id=classroom.pk)
    return render(request, "plataforma/form_page.html", {
        "title": f"Nova atividade — {classroom.name}",
        "form": form,
        "submit_label": "Criar atividade",
    })


@teacher_required
def create_special_event(request):
    form = SpecialEventForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        event = form.save(commit=False)
        event.teacher = request.user
        event.save()
        messages.success(request, "Evento especial criado.")
        return redirect("special_event_detail", event_id=event.pk)
    return render(request, "plataforma/form_page.html", {
        "title": "Criar evento especial",
        "form": form,
        "submit_label": "Criar evento",
        "help_text": "O evento ficará disponível para os alunos das suas turmas.",
        "wide_form": True,
    })


@teacher_required
def edit_special_event(request, event_id):
    event = get_object_or_404(SpecialEvent, pk=event_id, teacher=request.user)
    form = SpecialEventForm(request.POST or None, instance=event)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Evento especial atualizado.")
        return redirect("manage_special_events")
    return render(request, "plataforma/form_page.html", {
        "title": f"Editar evento: {event.title}",
        "form": form,
        "submit_label": "Salvar alterações",
        "help_text": "Atualize os dados deste evento.",
        "wide_form": True,
        "back_url": reverse("manage_special_events"),
    })


@teacher_required
def manage_special_events(request):
    return render(
        request,
        "plataforma/manage_special_events.html",
        {"events": SpecialEvent.objects.filter(teacher=request.user)},
    )


@teacher_required
@require_http_methods(["GET", "POST"])
def delete_special_event(request, event_id):
    event = get_object_or_404(SpecialEvent, pk=event_id, teacher=request.user)
    if request.method == "POST":
        title = event.title
        event.delete()
        messages.success(request, f'Evento "{title}" e suas entregas foram excluídos.')
        return redirect("manage_special_events")
    return render(
        request,
        "plataforma/special_event_confirm_delete.html",
        {"event": event},
    )


@teacher_required
@require_POST
def toggle_special_event(request, event_id):
    event = get_object_or_404(SpecialEvent, pk=event_id, teacher=request.user)
    event.is_active = not event.is_active
    event.save(update_fields=("is_active",))
    status = "ativado" if event.is_active else "desativado"
    messages.success(request, f'Evento "{event.title}" {status}.')
    return redirect("manage_special_events")


@login_required
def special_event_detail(request, event_id):
    event = get_object_or_404(
        SpecialEvent.objects.select_related("teacher"), pk=event_id
    )
    teacher_view = (
        (request.user.is_staff or has_role(request.user, Profile.Role.TEACHER))
        and event.teacher_id == request.user.pk
    )
    student_view = (
        has_role(request.user, Profile.Role.STUDENT)
        and event.is_active
        and (
            event.teacher.classrooms.filter(
                is_active=True, enrollments__student=request.user
            ).exists()
            or event.submissions.filter(members=request.user).exists()
        )
    )
    if not teacher_view and not student_view:
        raise PermissionDenied

    if event.game_type in CRYSTAL_GAME_TYPES:
        return redirect("crystal_game_lobby", event_id=event.pk)
    if event.game_type == "board_party":
        return redirect("board_party_lobby", event_id=event.pk)
    if event.game_type == "kahoot_live":
        return redirect("kahoot_lobby", event_id=event.pk)
    if event.game_type == "pico_park":
        return redirect("pico_park_lobby", event_id=event.pk)

    context = {"event": event, "is_teacher": teacher_view}
    if teacher_view:
        context["submissions"] = event.submissions.select_related(
            "submitted_by"
        ).prefetch_related("members")
    else:
        submission = event.submissions.filter(members=request.user).prefetch_related(
            "members"
        ).first()
        context["submission"] = submission
        if submission is None:
            context["form"] = SpecialEventSubmissionForm(user=request.user)
    return render(request, "plataforma/special_event_detail.html", context)


CRYSTAL_COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")


def _crystal_game(event):
    return CrystalGame.objects.get_or_create(event=event)[0]


def _crystal_available_cards(student, rarity):
    return CardInstance.objects.filter(
        owner=student, is_sold=False, definition__rarity=rarity
    ).exclude(
        offers_made__status=TradingOffer.Status.PENDING
    ).exclude(
        offers_requested__status=TradingOffer.Status.PENDING
    ).select_related("definition").distinct()


def _crystal_card_session_key(event_id):
    return f"crystal_game_card_{event_id}"


@login_required
def crystal_game_lobby(request, event_id):
    event = get_object_or_404(
        SpecialEvent, pk=event_id, game_type__in=CRYSTAL_GAME_TYPES
    )
    teacher_view = event.teacher_id == request.user.pk and (
        request.user.is_staff or has_role(request.user, Profile.Role.TEACHER)
    )
    student_view = has_role(request.user, Profile.Role.STUDENT) and event.is_active and event.teacher.classrooms.filter(
        is_active=True, enrollments__student=request.user
    ).exists()
    if not teacher_view and not student_view:
        raise PermissionDenied

    game = _crystal_game(event)
    player = game.players.filter(student=request.user).first() if student_view else None
    winner = (
        game.players.select_related("student__profile").filter(student_id=game.winner_id).first()
        if game.winner_id
        else None
    )
    step = "finished" if game.status == CrystalGame.Status.FINISHED else "lobby"
    selected_card = None
    cards = []
    if student_view and player is None and game.status == CrystalGame.Status.LOBBY:
        if not event.entry_card_rarity:
            step = "colors"
        else:
            pending_id = request.session.get(_crystal_card_session_key(event.pk))
            if pending_id:
                selected_card = _crystal_available_cards(
                    request.user, event.entry_card_rarity
                ).filter(pk=pending_id).first()
            if selected_card:
                step = "colors"
            else:
                request.session.pop(_crystal_card_session_key(event.pk), None)
                step = "card"
                cards = _crystal_available_cards(request.user, event.entry_card_rarity)
    elif student_view and player is None and game.status != CrystalGame.Status.FINISHED:
        step = "closed"

    return render(request, "plataforma/crystal_game.html", {
        "event": event,
        "game": game,
        "is_teacher": teacher_view,
        "player": player,
        "winner": winner,
        "step": step,
        "selected_card": selected_card,
        "cards": cards,
        "players": game.players.select_related("student__profile").order_by("student__username"),
    })


@student_required
@require_POST
def crystal_game_choose_card(request, event_id):
    event = get_object_or_404(
        SpecialEvent,
        pk=event_id,
        game_type__in=CRYSTAL_GAME_TYPES,
        is_active=True,
    )
    if not event.teacher.classrooms.filter(is_active=True, enrollments__student=request.user).exists():
        raise PermissionDenied
    game = _crystal_game(event)
    if not event.entry_card_rarity:
        return redirect("crystal_game_lobby", event_id=event.pk)
    if game.status != CrystalGame.Status.LOBBY:
        messages.error(request, "As entradas para a partida foram fechadas.")
        return redirect("crystal_game_lobby", event_id=event.pk)
    if game.players.filter(student=request.user).exists():
        return redirect("crystal_game_lobby", event_id=event.pk)
    card = get_object_or_404(
        _crystal_available_cards(request.user, event.entry_card_rarity),
        pk=request.POST.get("card"),
    )
    request.session[_crystal_card_session_key(event.pk)] = card.pk
    return redirect("crystal_game_lobby", event_id=event.pk)


@student_required
@require_POST
def crystal_game_join(request, event_id):
    event = get_object_or_404(
        SpecialEvent,
        pk=event_id,
        game_type__in=CRYSTAL_GAME_TYPES,
        is_active=True,
    )
    if not event.teacher.classrooms.filter(is_active=True, enrollments__student=request.user).exists():
        raise PermissionDenied
    game = _crystal_game(event)
    session_key = _crystal_card_session_key(event.pk)
    card_id = request.session.get(session_key) if event.entry_card_rarity else None
    if event.entry_card_rarity and (
        not card_id or str(request.POST.get("card")) != str(card_id)
    ):
        messages.error(request, "Escolha uma carta antes de personalizar o quadrado.")
        return redirect("crystal_game_lobby", event_id=event.pk)
    if game.status != CrystalGame.Status.LOBBY:
        request.session.pop(session_key, None)
        messages.error(request, "O lobby ja foi fechado.")
        return redirect("crystal_game_lobby", event_id=event.pk)
    if game.players.filter(student=request.user).exists():
        request.session.pop(session_key, None)
        return redirect("crystal_game_lobby", event_id=event.pk)

    color = request.POST.get("color", "#118ab2")
    border_color = request.POST.get("border_color", "#17283c")
    if not CRYSTAL_COLOR_PATTERN.fullmatch(color) or not CRYSTAL_COLOR_PATTERN.fullmatch(border_color):
        messages.error(request, "Escolha cores validas para o quadrado.")
        return redirect("crystal_game_lobby", event_id=event.pk)

    try:
        with transaction.atomic():
            game = CrystalGame.objects.select_for_update().get(pk=game.pk)
            if game.status != CrystalGame.Status.LOBBY:
                raise ValueError("Lobby closed")
            card = None
            if event.entry_card_rarity:
                card = _crystal_available_cards(
                    request.user, event.entry_card_rarity
                ).select_for_update().get(pk=card_id)
                card.is_sold = True
                card.save(update_fields=("is_sold",))
            CrystalGamePlayer.objects.create(
                game=game,
                student=request.user,
                card=card,
                color=color,
                border_color=border_color,
                use_profile_avatar=request.POST.get("use_profile_avatar") == "on",
            )
    except (IntegrityError, CardInstance.DoesNotExist, ValueError):
        messages.error(request, "Nao foi possivel concluir a entrada. Escolha outra carta e tente novamente.")
        request.session.pop(session_key, None)
        return redirect("crystal_game_lobby", event_id=event.pk)
    request.session.pop(session_key, None)
    return redirect("crystal_game_lobby", event_id=event.pk)


@teacher_required
@require_POST
def crystal_game_duration(request, event_id):
    event = get_object_or_404(
        SpecialEvent,
        pk=event_id,
        teacher=request.user,
        game_type__in=CRYSTAL_GAME_TYPES,
    )
    game = _crystal_game(event)
    try:
        duration = int(request.POST.get("duration", ""))
    except ValueError:
        duration = 0
    if game.status != CrystalGame.Status.LOBBY or duration not in (1, 3, 5):
        messages.error(request, "Escolha 1, 3 ou 5 minutos enquanto o lobby estiver aberto.")
    else:
        game.duration_minutes = duration
        game.save(update_fields=("duration_minutes",))
        messages.success(request, "Duração atualizada.")
    return redirect("crystal_game_lobby", event_id=event.pk)


@teacher_required
@require_POST
def crystal_game_start(request, event_id):
    import random
    from datetime import timedelta
    from django.utils import timezone
    from .game_socket import _crystal_player_payload

    event = get_object_or_404(
        SpecialEvent,
        pk=event_id,
        teacher=request.user,
        game_type__in=CRYSTAL_GAME_TYPES,
        is_active=True,
    )
    game = _crystal_game(event)
    started = False
    runtime_players = []
    world_width = 300 if event.game_type == CRYSTAL_HUNTERS_V2 else 100
    world_height = 200 if event.game_type == CRYSTAL_HUNTERS_V2 else 100
    with transaction.atomic():
        game = CrystalGame.objects.select_for_update().get(pk=game.pk)
        if game.status == CrystalGame.Status.LOBBY and game.players.count() >= 2:
            game.status = CrystalGame.Status.PLAYING
            game.started_at = timezone.now()
            game.ends_at = game.started_at + timedelta(minutes=game.duration_minutes)
            game.crystals = [
                {"id": i, "x": random.randint(3, world_width - 3), "y": random.randint(3, world_height - 3)}
                for i in range(100)
            ]
            game.lightning = {
                "id": "lightning",
                "x": random.randint(5, world_width - 5),
                "y": random.randint(5, world_height - 5),
            }
            game.next_crystal_at = game.started_at + timedelta(seconds=3)
            game.next_lightning_at = game.started_at + timedelta(seconds=15)
            game.save(update_fields=("status", "started_at", "ends_at", "crystals", "lightning", "next_crystal_at", "next_lightning_at"))
            for player in game.players.all():
                player.x = random.uniform(5, world_width - 5)
                player.y = random.uniform(5, world_height - 5)
                player.score = 0
                player.hearts = 3
                player.speed_boost = False
                player.speed_boost_until = None
                player.save(update_fields=("x", "y", "score", "hearts", "speed_boost", "speed_boost_until"))
            runtime_players = [
                _crystal_player_payload(player)
                for player in game.players.select_related("student__profile")
            ]
            started = True
    if started:
        from .game_socket import initialize_crystal_runtime
        initialize_crystal_runtime(
            game.pk,
            game.duration_minutes,
            game.ends_at,
            event.max_points,
            runtime_players,
            game_type=event.game_type,
            crystals=game.crystals,
            lightning=game.lightning,
            next_crystal_at=game.next_crystal_at,
            next_lightning_at=game.next_lightning_at,
        )
        messages.success(request, "Partida iniciada!")
    else:
        messages.error(request, "Precisa haver pelo menos dois alunos no lobby para iniciar.")
    return redirect("crystal_game_lobby", event_id=event.pk)


@teacher_required
@require_POST
def crystal_game_restart(request, event_id):
    event = get_object_or_404(
        SpecialEvent,
        pk=event_id,
        teacher=request.user,
        game_type__in=CRYSTAL_GAME_TYPES,
        is_active=True,
    )
    game = _crystal_game(event)
    from .game_socket import reset_crystal_runtime

    finished = async_to_sync(reset_crystal_runtime)(game.pk)
    if finished:
        messages.success(
            request,
            "A partida foi reiniciada. Os pontos da partida concluída foram mantidos.",
        )
    else:
        messages.success(
            request,
            "A partida foi interrompida e reiniciada sem distribuir pontos.",
        )
    return redirect("crystal_game_lobby", event_id=event.pk)


def _party_event_access(request, event, allowed_type):
    teacher = event.teacher_id == request.user.pk and (
        request.user.is_staff or has_role(request.user, Profile.Role.TEACHER)
    )
    student = has_role(request.user, Profile.Role.STUDENT) and event.is_active and event.teacher.classrooms.filter(
        is_active=True, enrollments__student=request.user
    ).exists()
    if event.game_type != allowed_type or (not teacher and not student):
        raise PermissionDenied
    return teacher, student


def _event_game_cards(student, rarity):
    return CardInstance.objects.filter(
        owner=student, is_sold=False, definition__rarity=rarity
    ).exclude(offers_made__status=TradingOffer.Status.PENDING).exclude(
        offers_requested__status=TradingOffer.Status.PENDING
    ).select_related("definition").distinct()


@login_required
def board_party_lobby(request, event_id):
    event = get_object_or_404(SpecialEvent.objects.select_related("teacher"), pk=event_id)
    teacher, student = _party_event_access(request, event, "board_party")
    game, _ = BoardPartyGame.objects.get_or_create(event=event)
    player = game.players.filter(student=request.user).first() if student else None
    step = "lobby"
    cards = []
    selected = None
    if student and player is None and game.status == BoardPartyGame.Status.LOBBY:
        card_id = request.session.get(f"board_party_card_{event.pk}")
        selected = _event_game_cards(request.user, CardDefinition.Rarity.A).filter(pk=card_id).first() if card_id else None
        if selected:
            step = "colors"
        else:
            request.session.pop(f"board_party_card_{event.pk}", None)
            cards = _event_game_cards(request.user, CardDefinition.Rarity.A)
            step = "card"
    elif student and player is None and game.status != BoardPartyGame.Status.FINISHED:
        step = "closed"
    return render(request, "plataforma/board_party.html", {
        "event": event, "game": game, "is_teacher": teacher, "player": player,
        "step": step, "cards": cards, "selected_card": selected,
        "players": game.players.select_related("student").order_by("student__username"),
    })


@student_required
@require_POST
def board_party_choose_card(request, event_id):
    event = get_object_or_404(SpecialEvent, pk=event_id, game_type="board_party", is_active=True)
    _, student = _party_event_access(request, event, "board_party")
    game, _ = BoardPartyGame.objects.get_or_create(event=event)
    if not student or game.status != BoardPartyGame.Status.LOBBY or game.players.filter(student=request.user).exists():
        return redirect("board_party_lobby", event_id=event.pk)
    card = get_object_or_404(_event_game_cards(request.user, CardDefinition.Rarity.A), pk=request.POST.get("card"))
    request.session[f"board_party_card_{event.pk}"] = card.pk
    return redirect("board_party_lobby", event_id=event.pk)


@student_required
@require_POST
def board_party_join(request, event_id):
    event = get_object_or_404(SpecialEvent, pk=event_id, game_type="board_party", is_active=True)
    _party_event_access(request, event, "board_party")
    game, _ = BoardPartyGame.objects.get_or_create(event=event)
    key = f"board_party_card_{event.pk}"
    card_id = request.session.get(key)
    color, border = request.POST.get("color", "#118ab2"), request.POST.get("border_color", "#17283c")
    if game.status != BoardPartyGame.Status.LOBBY or not card_id or not CRYSTAL_COLOR_PATTERN.fullmatch(color) or not CRYSTAL_COLOR_PATTERN.fullmatch(border):
        messages.error(request, "Não foi possível entrar. Confira as cores e tente novamente.")
        return redirect("board_party_lobby", event_id=event.pk)
    try:
        with transaction.atomic():
            game = BoardPartyGame.objects.select_for_update().get(pk=game.pk)
            if game.status != BoardPartyGame.Status.LOBBY:
                raise ValueError
            card = _event_game_cards(request.user, CardDefinition.Rarity.A).select_for_update().get(pk=card_id)
            card.is_sold = True
            card.save(update_fields=("is_sold",))
            BoardPartyPlayer.objects.create(game=game, student=request.user, card=card, color=color, border_color=border)
    except (IntegrityError, CardInstance.DoesNotExist, ValueError):
        messages.error(request, "A carta não está mais disponível ou o lobby foi fechado.")
    request.session.pop(key, None)
    return redirect("board_party_lobby", event_id=event.pk)


@teacher_required
@require_POST
def board_party_start(request, event_id):
    event = get_object_or_404(SpecialEvent, pk=event_id, teacher=request.user, game_type="board_party", is_active=True)
    game, _ = BoardPartyGame.objects.get_or_create(event=event)
    with transaction.atomic():
        game = BoardPartyGame.objects.select_for_update().get(pk=game.pk)
        if game.status == BoardPartyGame.Status.LOBBY and game.players.count() >= 2:
            game.status = BoardPartyGame.Status.PLAYING
            game.phase = "roll"
            game.round_number = 1
            game.state = {"spaces": [{"kind": "bonus" if i % 5 == 0 else "penalty" if i % 7 == 0 else "normal"} for i in range(28)], "minigame": "", "actions": {}, "alive": []}
            game.save(update_fields=("status", "phase", "round_number", "state"))
    return redirect("board_party_lobby", event_id=event.pk)


@login_required
def kahoot_lobby(request, event_id):
    event = get_object_or_404(SpecialEvent.objects.select_related("teacher"), pk=event_id)
    teacher, student = _party_event_access(request, event, "kahoot_live")
    game, _ = KahootGame.objects.get_or_create(event=event)
    player = game.players.filter(student=request.user).first() if student else None
    needs_card = bool(event.entry_card_rarity)
    cards = _event_game_cards(request.user, event.entry_card_rarity) if (
        student and player is None and game.status == KahootGame.Status.LOBBY and needs_card
    ) else []
    return render(request, "plataforma/kahoot.html", {
        "event": event, "game": game, "is_teacher": teacher, "player": player,
        "cards": cards, "needs_card": needs_card, "questions": event.kahoot_questions.all(),
        "players": game.players.select_related("student").order_by("-score", "student__username"),
    })


@student_required
@require_POST
def kahoot_join(request, event_id):
    event = get_object_or_404(SpecialEvent, pk=event_id, game_type="kahoot_live", is_active=True)
    _party_event_access(request, event, "kahoot_live")
    game, _ = KahootGame.objects.get_or_create(event=event)
    if game.status != KahootGame.Status.LOBBY or game.players.filter(student=request.user).exists():
        return redirect("kahoot_lobby", event_id=event.pk)
    try:
        with transaction.atomic():
            game = KahootGame.objects.select_for_update().get(pk=game.pk)
            if game.status != KahootGame.Status.LOBBY:
                raise ValueError
            card = None
            if event.entry_card_rarity:
                card = _event_game_cards(
                    request.user, event.entry_card_rarity
                ).select_for_update().get(pk=request.POST.get("card"))
                card.is_sold = True
                card.save(update_fields=("is_sold",))
            KahootPlayer.objects.create(game=game, student=request.user, card=card)
    except (IntegrityError, CardInstance.DoesNotExist, ValueError):
        messages.error(request, "Não foi possível reservar essa carta para o quiz.")
    return redirect("kahoot_lobby", event_id=event.pk)


@teacher_required
@require_POST
def kahoot_add_question(request, event_id):
    event = get_object_or_404(SpecialEvent, pk=event_id, teacher=request.user, game_type="kahoot_live", is_active=True)
    game, _ = KahootGame.objects.get_or_create(event=event)
    choices = [request.POST.get(f"choice_{i}", "").strip() for i in range(4)]
    try:
        correct = int(request.POST.get("correct", ""))
    except ValueError:
        correct = -1
    prompt = request.POST.get("prompt", "").strip()
    if game.status != KahootGame.Status.LOBBY or not prompt or any(not choice for choice in choices) or correct not in range(4):
        messages.error(request, "Preencha a pergunta, as quatro opções e a resposta correta antes de iniciar.")
    else:
        KahootQuestion.objects.create(event=event, prompt=prompt, choices=choices, correct_index=correct, order=event.kahoot_questions.count())
        messages.success(request, "Pergunta adicionada ao quiz.")
    return redirect("kahoot_lobby", event_id=event.pk)


@teacher_required
@require_POST
def kahoot_start(request, event_id):
    event = get_object_or_404(SpecialEvent, pk=event_id, teacher=request.user, game_type="kahoot_live", is_active=True)
    game, _ = KahootGame.objects.get_or_create(event=event)
    if event.kahoot_questions.exists() and game.players.exists() and game.status == KahootGame.Status.LOBBY:
        game.status = KahootGame.Status.PLAYING
        game.current_question = 0
        game.save(update_fields=("status", "current_question"))
        KahootPlayer.objects.filter(game=game).update(last_answer=None)
    else:
        messages.error(request, "Adicione pelo menos uma pergunta e aguarde um aluno entrar.")
    return redirect("kahoot_lobby", event_id=event.pk)


@teacher_required
@require_POST
def kahoot_next(request, event_id):
    event = get_object_or_404(SpecialEvent, pk=event_id, teacher=request.user, game_type="kahoot_live")
    with transaction.atomic():
        game = get_object_or_404(KahootGame.objects.select_for_update(), event=event)
        if game.status == KahootGame.Status.PLAYING:
            if game.current_question + 1 < event.kahoot_questions.count():
                game.current_question += 1
                KahootPlayer.objects.filter(game=game).update(last_answer=None)
                game.save(update_fields=("current_question",))
            else:
                game.status = KahootGame.Status.FINISHED
                game.save(update_fields=("status",))
                winner = game.players.select_related("student__profile").order_by("-score", "student__username").first()
                if winner:
                    profile = winner.student.profile
                    profile.points += event.max_points
                    profile.total_points += event.max_points
                    profile.save(update_fields=("points", "total_points"))
    return redirect("kahoot_lobby", event_id=event.pk)


def _pico_card_session_key(event_id):
    return f"pico_park_card_{event_id}"


@login_required
def pico_park_lobby(request, event_id):
    event = get_object_or_404(SpecialEvent.objects.select_related("teacher"), pk=event_id)
    teacher, student = _party_event_access(request, event, "pico_park")
    game, _ = PicoParkGame.objects.get_or_create(event=event)
    player = game.players.filter(student=request.user).select_related("group").first() if student else None
    step, cards, selected = "lobby", [], None
    if student and player is None and game.status == PicoParkGame.Status.LOBBY:
        pending = request.session.get(_pico_card_session_key(event.pk))
        selected = _event_game_cards(request.user, CardDefinition.Rarity.A).filter(pk=pending).first() if pending else None
        if selected:
            step = "colors"
        else:
            request.session.pop(_pico_card_session_key(event.pk), None)
            cards, step = _event_game_cards(request.user, CardDefinition.Rarity.A), "card"
    elif student and player is None and game.status != PicoParkGame.Status.LOBBY:
        step = "closed"
    return render(request, "plataforma/pico_park.html", {
        "event": event, "game": game, "is_teacher": teacher, "player": player,
        "step": step, "cards": cards, "selected_card": selected,
        "players": game.players.select_related("student", "group").order_by("student__username"),
        "groups": game.groups.prefetch_related("players__student").order_by("number"),
    })


@student_required
@require_POST
def pico_park_choose_card(request, event_id):
    event = get_object_or_404(SpecialEvent, pk=event_id, game_type="pico_park", is_active=True)
    _party_event_access(request, event, "pico_park")
    game, _ = PicoParkGame.objects.get_or_create(event=event)
    if game.status != PicoParkGame.Status.LOBBY or game.players.filter(student=request.user).exists():
        return redirect("pico_park_lobby", event_id=event.pk)
    card = get_object_or_404(_event_game_cards(request.user, CardDefinition.Rarity.A), pk=request.POST.get("card"))
    request.session[_pico_card_session_key(event.pk)] = card.pk
    return redirect("pico_park_lobby", event_id=event.pk)


@student_required
@require_POST
def pico_park_join(request, event_id):
    event = get_object_or_404(SpecialEvent, pk=event_id, game_type="pico_park", is_active=True)
    _party_event_access(request, event, "pico_park")
    game, _ = PicoParkGame.objects.get_or_create(event=event)
    key = _pico_card_session_key(event.pk)
    card_id = request.session.get(key)
    color, border = request.POST.get("color", "#f04ac8"), request.POST.get("border_color", "#ffffff")
    if game.status != PicoParkGame.Status.LOBBY or not card_id or not CRYSTAL_COLOR_PATTERN.fullmatch(color) or not CRYSTAL_COLOR_PATTERN.fullmatch(border):
        messages.error(request, "Confira a carta e as cores e tente entrar novamente.")
        return redirect("pico_park_lobby", event_id=event.pk)
    try:
        with transaction.atomic():
            game = PicoParkGame.objects.select_for_update().get(pk=game.pk)
            if game.status != PicoParkGame.Status.LOBBY:
                raise ValueError
            card = _event_game_cards(request.user, CardDefinition.Rarity.A).select_for_update().get(pk=card_id)
            card.is_sold = True
            card.save(update_fields=("is_sold",))
            PicoParkPlayer.objects.create(game=game, student=request.user, card=card, color=color, border_color=border)
    except (IntegrityError, CardInstance.DoesNotExist, ValueError):
        messages.error(request, "A carta não está mais disponível ou as inscrições fecharam.")
    request.session.pop(key, None)
    return redirect("pico_park_lobby", event_id=event.pk)


@teacher_required
@require_POST
def pico_park_start(request, event_id):
    import random
    from django.utils import timezone
    event = get_object_or_404(SpecialEvent, pk=event_id, teacher=request.user, game_type="pico_park", is_active=True)
    game, _ = PicoParkGame.objects.get_or_create(event=event)
    started = False
    with transaction.atomic():
        game = PicoParkGame.objects.select_for_update().get(pk=game.pk)
        players = list(game.players.select_related("student").filter(group__isnull=True).order_by("pk"))
        if game.status == PicoParkGame.Status.LOBBY and players:
            from .game_socket import _pico_initial_state
            random.shuffle(players)
            game.status = PicoParkGame.Status.PLAYING
            game.started_at = timezone.now()
            game.save(update_fields=("status", "started_at"))
            for number, offset in enumerate(range(0, len(players), 5), start=1):
                team = players[offset:offset + 5]
                group = PicoParkGroup.objects.create(game=game, number=number, state=_pico_initial_state(1, [p.student_id for p in team]))
                PicoParkPlayer.objects.filter(pk__in=[p.pk for p in team]).update(group=group)
            started = True
    if started:
        messages.success(request, "Grupos sorteados! Cada equipe pode começar as cinco fases.")
    else:
        messages.error(request, "É necessário ao menos um aluno inscrito para iniciar.")
    return redirect("pico_park_lobby", event_id=event.pk)


@student_required
@require_POST
def submit_special_event(request, event_id):
    event = get_object_or_404(
        SpecialEvent.objects.select_related("teacher"), pk=event_id, is_active=True
    )
    if not event.teacher.classrooms.filter(
        is_active=True, enrollments__student=request.user
    ).exists():
        raise PermissionDenied

    form = SpecialEventSubmissionForm(request.POST, request.FILES, user=request.user)
    if not form.is_valid():
        errors = [
            str(error)
            for field_errors in form.errors.values()
            for error in field_errors
        ]
        messages.error(
            request,
            " ".join(errors) if errors else "Revise a entrega antes de enviar.",
        )
        return redirect("special_event_detail", event_id=event.pk)

    member_ids = [member.pk for member in form.cleaned_data["members"]]
    member_ids.append(request.user.pk)
    submission = None
    try:
        with transaction.atomic():
            locked_event = SpecialEvent.objects.select_for_update().get(pk=event.pk)
            if SpecialEventSubmission.objects.filter(
                event=locked_event, members__in=member_ids
            ).exists():
                messages.error(
                    request,
                    "Um integrante do grupo já enviou uma entrega para este evento.",
                )
                return redirect("special_event_detail", event_id=event.pk)
            submission = SpecialEventSubmission(
                event=locked_event,
                submitted_by=request.user,
                attachment=form.cleaned_data["attachment"],
            )
            submission.save()
            submission.members.set(member_ids)
    except IntegrityError:
        if submission and submission.attachment:
            submission.attachment.delete(save=False)
        messages.error(
            request,
            "Um integrante do grupo já enviou uma entrega para este evento.",
        )
        return redirect("special_event_detail", event_id=event.pk)

    messages.success(request, "Entrega do grupo enviada.")
    return redirect("special_event_detail", event_id=event.pk)


@teacher_required
@require_POST
def grade_special_event_submission(request, submission_id):
    submission = get_object_or_404(
        SpecialEventSubmission.objects.select_related("event"),
        pk=submission_id,
        event__teacher=request.user,
    )
    form = GradeForm(request.POST)
    if form.is_valid():
        try:
            grade_special_event_submission_service(
                submission_id=submission.pk,
                teacher=request.user,
                action=form.cleaned_data["action"],
                points_awarded=form.cleaned_data.get("points_awarded"),
                feedback=form.cleaned_data["feedback"],
            )
            messages.success(request, "Entrega do grupo corrigida.")
        except WorkflowError as error:
            messages.error(request, str(error))
    else:
        messages.error(request, "Dados de correção inválidos.")
    return redirect("special_event_detail", event_id=submission.event_id)


@student_required
@require_GET
def search_special_event_members(request):
    query = request.GET.get("q", "").strip()
    if len(query) < 2:
        return JsonResponse({"results": []})

    users = (
        special_event_member_queryset(request.user)
        .filter(username__icontains=query)
        .values("id", "username")[:10]
    )
    return JsonResponse({"results": list(users)})


@login_required
@require_GET
def special_event_submission_attachment(request, submission_id):
    submission = get_object_or_404(
        SpecialEventSubmission.objects.select_related("event__teacher"),
        pk=submission_id,
    )
    teacher_view = (
        (request.user.is_staff or has_role(request.user, Profile.Role.TEACHER))
        and submission.event.teacher_id == request.user.pk
    )
    student_view = (
        has_role(request.user, Profile.Role.STUDENT)
        and submission.members.filter(pk=request.user.pk).exists()
    )
    if not teacher_view and not student_view:
        raise PermissionDenied
    if not submission.attachment:
        raise PermissionDenied

    extension = Path(submission.attachment.name).suffix.lower()
    content_types = {
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
    if extension not in content_types:
        raise PermissionDenied

    response = FileResponse(
        submission.attachment.open("rb"),
        as_attachment=True,
        filename=f"entrega{extension}",
        content_type=content_types[extension],
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
def activity_detail(request, activity_id):
    activity = get_object_or_404(Activity.objects.select_related("classroom"), pk=activity_id)
    teacher_view = (
        (request.user.is_staff or has_role(request.user, Profile.Role.TEACHER))
        and activity.classroom.teacher_id == request.user.pk
    )
    student_view = (
        has_role(request.user, Profile.Role.STUDENT)
        and activity.classroom.is_active
        and Enrollment.objects.filter(classroom=activity.classroom, student=request.user).exists()
    )
    if not teacher_view and not student_view:
        raise PermissionDenied

    context = {"activity": activity, "is_teacher": teacher_view}
    if teacher_view:
        submissions = list(activity.submissions.select_related("student").all())
        context["pending_submissions"] = [
            submission
            for submission in submissions
            if submission.status == StudentSubmission.Status.PENDING
        ]
        context["reviewed_submissions"] = [
            submission
            for submission in submissions
            if submission.status != StudentSubmission.Status.PENDING
        ]
    else:
        context["submission"] = activity.submissions.filter(student=request.user).first()
    return render(request, "plataforma/activity_detail.html", context)


@student_required
@require_POST
def submit_activity(request, activity_id):
    activity = get_object_or_404(
        Activity.objects.select_related("classroom"),
        pk=activity_id,
        is_open=True,
        classroom__is_active=True,
    )
    if not Enrollment.objects.filter(classroom=activity.classroom, student=request.user).exists():
        raise PermissionDenied
    if StudentSubmission.objects.filter(activity=activity, student=request.user).exists():
        messages.error(request, "Você já enviou uma resposta para esta atividade.")
        return redirect("activity_detail", activity_id=activity.pk)

    form = SubmissionForm(request.POST, request.FILES, activity=activity)
    if form.is_valid():
        submission = form.save(commit=False)
        if activity.answer_type == Activity.AnswerType.VIDEO:
            submission.attachment = form.cleaned_data["video_file"]
        submission.activity = activity
        submission.student = request.user
        try:
            with transaction.atomic():
                submission.save()
            messages.success(request, "Resposta enviada para correção.")
        except IntegrityError:
            if submission.attachment:
                submission.attachment.delete(save=False)
            messages.error(request, "Você já enviou uma resposta para esta atividade.")
    else:
        errors = [
            str(error)
            for field_errors in form.errors.values()
            for error in field_errors
        ]
        messages.error(
            request,
            " ".join(errors) if errors else "Revise sua resposta antes de enviar.",
        )
    return redirect("activity_detail", activity_id=activity.pk)


@login_required
@require_GET
def submission_attachment(request, submission_id):
    submission = get_object_or_404(
        StudentSubmission.objects.select_related("activity__classroom"),
        pk=submission_id,
    )
    classroom = submission.activity.classroom
    teacher_view = (
        (request.user.is_staff or has_role(request.user, Profile.Role.TEACHER))
        and classroom.teacher_id == request.user.pk
    )
    student_view = (
        has_role(request.user, Profile.Role.STUDENT)
        and submission.student_id == request.user.pk
        and classroom.is_active
        and Enrollment.objects.filter(classroom=classroom, student=request.user).exists()
    )
    if not teacher_view and not student_view:
        raise PermissionDenied
    if not submission.attachment:
        raise PermissionDenied

    extension = Path(submission.attachment.name).suffix.lower()
    image_types = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
    if extension == ".docx" and request.GET.get("preview") == "1":
        try:
            with submission.attachment.open("rb") as attachment_file:
                with ZipFile(attachment_file) as document:
                    root = ElementTree.fromstring(document.read("word/document.xml"))
        except (BadZipFile, KeyError, ElementTree.ParseError, OSError):
            return HttpResponse(
                "Não foi possível gerar uma prévia deste documento.",
                status=422,
                content_type="text/plain; charset=utf-8",
            )

        word_namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        paragraphs = []
        for paragraph in root.iter(f"{word_namespace}p"):
            parts = []
            for element in paragraph.iter():
                if element.tag == f"{word_namespace}t":
                    parts.append(element.text or "")
                elif element.tag == f"{word_namespace}tab":
                    parts.append("\t")
                elif element.tag == f"{word_namespace}br":
                    parts.append("\n")
            paragraphs.append("".join(parts))
        response = HttpResponse(
            "\n\n".join(paragraphs),
            content_type="text/plain; charset=utf-8",
        )
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response

    content_type = image_types.get(
        extension, VIDEO_TYPES.get(extension, "application/octet-stream")
    )
    response = FileResponse(
        submission.attachment.open("rb"),
        as_attachment=(
            extension not in image_types
            and extension not in VIDEO_TYPES
            and extension != ".pdf"
        ),
        filename=f"resposta{extension}",
        content_type="application/pdf" if extension == ".pdf" else content_type,
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@teacher_required
@require_POST
def grade_submission(request, submission_id):
    submission = get_object_or_404(
        StudentSubmission.objects.select_related("activity__classroom"),
        pk=submission_id,
        activity__classroom__teacher=request.user,
    )
    form = GradeForm(request.POST)
    if form.is_valid():
        try:
            approve_submission(
                submission_id=submission.pk,
                teacher=request.user,
                action=form.cleaned_data["action"],
                points_awarded=form.cleaned_data.get("points_awarded"),
                feedback=form.cleaned_data["feedback"],
            )
            messages.success(request, "Resposta corrigida.")
        except WorkflowError as error:
            messages.error(request, str(error))
    else:
        messages.error(request, "Dados de correção inválidos.")
    return redirect("activity_detail", activity_id=submission.activity_id)


@login_required
@require_POST
def cancel_submission(request, submission_id):
    submission = get_object_or_404(
        StudentSubmission.objects.select_related("activity__classroom"),
        pk=submission_id,
    )
    try:
        activity_id, cancelled_by_teacher = cancel_submission_service(
            submission_id=submission.pk,
            user=request.user,
        )
        if cancelled_by_teacher:
            messages.success(
                request,
                "Resposta removida. O aluno poderá enviá-la novamente.",
            )
        else:
            messages.success(
                request,
                "Sua resposta foi cancelada. Você poderá enviá-la novamente.",
            )
    except WorkflowError as error:
        activity_id = submission.activity_id
        messages.error(request, str(error))
    return redirect("activity_detail", activity_id=activity_id)


@student_required
@require_POST
def purchase_pack(request):
    try:
        pack_size = int(request.POST.get("pack_size", ""))
        pack_type = request.POST.get("pack_type", "normal")
        pack = purchase_pack_service(
            student=request.user,
            pack_size=pack_size,
            pack_type=pack_type,
        )
    except WorkflowError as error:
        messages.error(request, str(error))
        return redirect("collection")
    except ValueError:
        messages.error(request, "Selecione um pacote válido.")
        return redirect("collection")
    messages.success(request, f"Pacote comprado por {pack.points_spent} pontos.")
    return redirect(f"{reverse('collection')}?opened_pack={pack.pk}")


@student_required
@require_POST
@never_cache
def finish_pack(request, pack_id):
    if not claim_pack(student=request.user, pack_id=pack_id):
        messages.error(request, "Esta abertura não está mais disponível.")
    else:
        messages.success(request, "Cartas adicionadas à sua coleção.")
    return redirect("collection")


@student_required
@require_POST
@never_cache
def abandon_pack(request, pack_id):
    if abandon_pack_service(student=request.user, pack_id=pack_id):
        messages.error(
            request,
            "A abertura foi interrompida. As cartas foram perdidas e os pontos não foram reembolsados.",
        )
    return HttpResponse(status=204)


@student_required
@require_POST
def sell_card(request, card_id):
    try:
        coin_value = sell_card_service(student=request.user, card_id=card_id)
        messages.success(request, f"Carta vendida por {coin_value} moedas.")
    except WorkflowError as error:
        messages.error(request, str(error))
    return redirect("collection")


@student_required
@require_POST
def sell_selected_cards(request):
    try:
        card_ids = [int(card_id) for card_id in request.POST.getlist("card_ids")]
        count, coin_value = sell_selected_cards_service(
            student=request.user,
            card_ids=card_ids,
        )
        messages.success(
            request,
            f"{count} cartas vendidas por {coin_value} moedas.",
        )
    except ValueError:
        messages.error(request, "A seleção de cartas é inválida.")
    except WorkflowError as error:
        messages.error(request, str(error))
    return redirect("collection")


@student_required
@require_POST
def sell_all_cards(request):
    try:
        count, coin_value = sell_all_cards_service(student=request.user)
        messages.success(
            request,
            f"{count} cartas vendidas por {coin_value} moedas.",
        )
    except WorkflowError as error:
        messages.error(request, str(error))
    return redirect("collection")


@teacher_required
def create_card(request):
    form = CardDefinitionForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        card = form.save(commit=False)
        card.created_by = request.user
        card.save()
        messages.success(request, "Carta adicionada ao catálogo de pacotes.")
        return redirect("home")
    return render(request, "plataforma/form_page.html", {
        "title": "Criar carta de recompensa",
        "form": form,
        "submit_label": "Adicionar carta",
        "help_text": "Envie uma imagem JPG, PNG ou WEBP de até 8 MB. As cores são definidas automaticamente quando a carta é sorteada.",
        "wide_form": True,
    })


@teacher_required
def create_card_pack(request):
    CardFormSet = formset_factory(CardDefinitionForm, extra=1, min_num=1, validate_min=True)
    pack_form = CardPackForm(request.POST or None)
    card_formset = CardFormSet(
        request.POST or None,
        request.FILES or None,
        prefix="cards",
    )
    pack_form_valid = pack_form.is_valid()
    card_formset_valid = card_formset.is_valid()
    if request.method == "POST" and pack_form_valid and card_formset_valid:
        card_count = sum(card_form.has_changed() for card_form in card_formset)
        with transaction.atomic():
            pack = pack_form.save(commit=False)
            pack.created_by = request.user
            pack.save()
            for card_form in card_formset:
                if not card_form.has_changed():
                    continue
                card = card_form.save(commit=False)
                card.created_by = request.user
                card.pack = pack
                card.save()

        messages.success(
            request,
            f'Coleção "{pack.name}" criada com {card_count} cartas.',
        )
        return redirect("available_cards")
    return render(
        request,
        "plataforma/card_pack_form.html",
        {"pack_form": pack_form, "card_formset": card_formset},
    )


@teacher_required
def create_shop_item(request):
    form = ShopItemForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        item.created_by = request.user
        item.save()
        messages.success(request, "Item adicionado à loja.")
        return redirect("home")
    return render(request, "plataforma/form_page.html", {
        "title": "Cadastrar item na loja",
        "form": form,
        "submit_label": "Adicionar item",
        "help_text": "Envie uma imagem JPG, PNG ou WEBP de até 8 MB. Os alunos poderão comprar este item usando moedas.",
        "wide_form": True,
    })


@teacher_required
def teacher_shop(request):
    if request.user.is_staff:
        items = ShopItem.objects.all()
    else:
        items = ShopItem.objects.filter(
            Q(created_by=request.user) | Q(created_by__isnull=True)
        )
    purchases = (
        ShopItemPurchase.objects.filter(item__in=items)
        .select_related("item", "student")
        .order_by("-created_at")
    )
    return render(
        request,
        "plataforma/teacher_shop.html",
        {
            "items": items,
            "purchases": purchases,
            "purchases_enabled": ShopConfiguration.get_solo().purchases_enabled,
        },
    )


@teacher_required
@require_POST
def toggle_shop_purchases(request):
    from .game_socket import broadcast_shop_purchase_status

    with transaction.atomic():
        configuration, _ = ShopConfiguration.objects.select_for_update().get_or_create(
            pk=1
        )
        configuration.purchases_enabled = not configuration.purchases_enabled
        configuration.save(update_fields=("purchases_enabled",))
        transaction.on_commit(
            lambda: broadcast_shop_purchase_status(configuration.purchases_enabled)
        )
    if configuration.purchases_enabled:
        messages.success(request, "As compras da loja foram liberadas.")
    else:
        messages.success(request, "As compras da loja foram desativadas.")
    return redirect("teacher_shop")


@teacher_required
def edit_shop_item(request, item_id):
    item_query = ShopItem.objects.all()
    if not request.user.is_staff:
        item_query = item_query.filter(
            Q(created_by=request.user) | Q(created_by__isnull=True)
        )
    item = get_object_or_404(item_query, pk=item_id)
    form = ShopItemForm(request.POST or None, request.FILES or None, instance=item)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Item da loja atualizado.")
        return redirect("teacher_shop")
    return render(
        request,
        "plataforma/form_page.html",
        {
            "title": f"Editar item: {item.name}",
            "form": form,
            "submit_label": "Salvar alterações",
            "help_text": "Atualize os dados, o estoque ou a imagem do item.",
            "wide_form": True,
            "back_url": reverse("teacher_shop"),
        },
    )


@teacher_required
@require_POST
def remove_shop_item(request, item_id):
    item_query = ShopItem.objects.all()
    if not request.user.is_staff:
        item_query = item_query.filter(
            Q(created_by=request.user) | Q(created_by__isnull=True)
        )
    item = get_object_or_404(item_query, pk=item_id)
    if item.is_active:
        item.is_active = False
        item.save(update_fields=("is_active",))
        messages.success(request, f"{item.name} foi removido da loja.")
    else:
        messages.info(request, f"{item.name} já não está disponível na loja.")
    return redirect("teacher_shop")


@student_required
@never_cache
def collection(request, gift_form=None, gift_modal_open=False):
    opened_pack = None
    try:
        opened_pack_id = int(request.GET.get("opened_pack", ""))
    except ValueError:
        opened_pack_id = None
    if opened_pack_id:
        opened_pack, forfeited = start_pack_reveal(
            student=request.user,
            pack_id=opened_pack_id,
        )
        if opened_pack is None:
            if forfeited:
                messages.error(
                    request,
                    "A abertura foi repetida ou interrompida. As cartas foram perdidas e os pontos não foram reembolsados.",
                )
            return redirect("collection")
    elif forfeit_unresolved_spins(student=request.user):
        messages.error(
            request,
            "Uma abertura foi interrompida. As cartas foram perdidas e os pontos não foram reembolsados.",
        )

    sellable_cards = (
        CardInstance.objects.filter(
            owner=request.user, is_sold=False, battle_royale_reservation__isnull=True,
        )
        .filter(Q(spin__isnull=True) | Q(spin__status=Spin.Status.CLAIMED))
        .exclude(offers_made__status=TradingOffer.Status.PENDING)
        .exclude(offers_requested__status=TradingOffer.Status.PENDING)
        .distinct()
        .annotate(coin_value=card_coin_value_expression("definition__rarity"))
    )
    pending_card_trades = TradingOffer.objects.filter(
        status=TradingOffer.Status.PENDING
    ).filter(
        Q(offered_card_id=OuterRef("pk")) | Q(requested_card_id=OuterRef("pk"))
    )
    inventory = student_collection_inventory(request.user).annotate(
        coin_value=card_coin_value_expression("definition__rarity"),
        has_pending_trade=Exists(pending_card_trades),
    )
    collection_sections = group_inventory_by_pack(inventory)
    return render(
        request,
        "plataforma/collection.html",
        {
            "opened_pack": opened_pack,
            "points": request.user.profile.points,
            "pack_options": [
                {
                    "size": size,
                    "price": price,
                    "can_afford": request.user.profile.points >= price,
                }
                for size, price in PACK_POINT_PRICES.items()
                if size != 10
            ],
            "gift_form": gift_form or CardGiftForm(user=request.user),
            "gift_modal_open": gift_modal_open,
            "collection_sections": collection_sections,
            "sellable_card_count": sellable_cards.count(),
            "sellable_card_value": sellable_cards.aggregate(
                total=Sum("coin_value")
            )["total"]
            or 0,
            "inventory": inventory,
        },
    )


@student_required
@never_cache
def shop(request):
    return render(
        request,
        "plataforma/shop.html",
        {
            "coins": request.user.profile.coins,
            "items": ShopItem.objects.filter(is_active=True),
            "purchases_enabled": ShopConfiguration.get_solo().purchases_enabled,
            "purchases": ShopItemPurchase.objects.filter(student=request.user)
            .select_related("item"),
        },
    )


@student_required
def my_items(request):
    purchases = (
        ShopItemPurchase.objects.filter(student=request.user)
        .select_related("item")
        .order_by("-created_at")
    )
    return render(request, "plataforma/my_items.html", {"purchases": purchases})


@student_required
@require_POST
def buy_shop_item(request, item_id):
    try:
        purchase_shop_item_service(student=request.user, item_id=item_id)
    except WorkflowError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Item comprado. Combine a retirada com seu professor.")
    return redirect("shop")


@student_required
@require_POST
def send_gift(request):
    form = CardGiftForm(request.POST, user=request.user)
    if form.is_valid():
        try:
            send_card_gift(
                sender=request.user,
                recipient_username=form.cleaned_data["recipient_username"],
                card_id=form.cleaned_data["card"].pk,
            )
            messages.success(request, "Presente enviado! A carta já está na coleção do seu colega.")
            return redirect("collection")
        except WorkflowError as error:
            form.add_error(None, str(error))
        except PermissionDenied:
            raise
    return collection(request, gift_form=form, gift_modal_open=True)


@student_required
@require_GET
@never_cache
def search_gift_recipients(request):
    query = request.GET.get("q", "").strip()
    if len(query) < 2:
        return JsonResponse({"results": []})

    classroom_ids = Enrollment.objects.filter(
        student=request.user, classroom__is_active=True
    ).values("classroom_id")
    usernames = (
        Profile.objects.filter(
            role=Profile.Role.STUDENT,
            user__is_active=True,
            user__is_staff=False,
            user__enrollments__classroom_id__in=classroom_ids,
            user__username__icontains=query,
        )
        .exclude(user=request.user)
        .order_by("user__username")
        .values_list("user__username", flat=True)
        .distinct()[:10]
    )
    return JsonResponse({"results": list(usernames)})
