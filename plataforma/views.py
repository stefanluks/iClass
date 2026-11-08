from functools import wraps

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import (
    ActivityForm,
    CardDefinitionForm,
    ClassroomForm,
    GradeForm,
    StudentRegistrationForm,
    SubmissionForm,
    TradingOfferForm,
)
from .models import (
    Activity,
    CardInstance,
    Classroom,
    Enrollment,
    Profile,
    Spin,
    SpinRelease,
    StudentSubmission,
    TradingOffer,
)
from .services import (
    WorkflowError,
    approve_submission,
    draw_card,
    offer_trade,
    resolve_trade,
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
    elif request.user.is_authenticated and has_role(request.user, Profile.Role.STUDENT):
        classroom_ids = Enrollment.objects.filter(student=request.user).values_list(
            "classroom_id", flat=True
        )
        context["enrollments"] = Enrollment.objects.filter(student=request.user).select_related(
            "classroom"
        )
        context["open_releases"] = (
            SpinRelease.objects.filter(classroom_id__in=classroom_ids, is_open=True)
            .exclude(spins__student=request.user)
            .select_related("classroom")
        )
        context["last_spin"] = (
            Spin.objects.filter(student=request.user)
            .select_related("card__definition", "release__classroom")
            .first()
        )
        context["card_count"] = CardInstance.objects.filter(owner=request.user).count()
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
        .order_by("-points", "user__username")
    )
    return render(request, "plataforma/ranking.html", {"students": students})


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
    })


@student_required
@require_POST
def join_classroom(request):
    code = request.POST.get("join_code", "").strip().upper()
    classroom = get_object_or_404(Classroom, join_code=code, is_active=True)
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
            "is_teacher": classroom.teacher_id == request.user.pk,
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
        context["submissions"] = activity.submissions.select_related("student").all()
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

    form = SubmissionForm(request.POST)
    if form.is_valid():
        try:
            with transaction.atomic():
                submission = form.save(commit=False)
                submission.activity = activity
                submission.student = request.user
                submission.save()
            messages.success(request, "Resposta enviada para correção.")
        except IntegrityError:
            messages.error(request, "Você já enviou uma resposta para esta atividade.")
    else:
        messages.error(request, "Revise sua resposta antes de enviar.")
    return redirect("activity_detail", activity_id=activity.pk)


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


@teacher_required
@require_POST
def release_spin(request, classroom_id):
    classroom = get_object_or_404(Classroom, pk=classroom_id, teacher=request.user, is_active=True)
    title = request.POST.get("title", "").strip()[:100] or "Giro de cartas"
    with transaction.atomic():
        SpinRelease.objects.filter(classroom=classroom, is_open=True).update(is_open=False)
        SpinRelease.objects.create(classroom=classroom, title=title)
    messages.success(request, f"Giro liberado para {classroom.name}.")
    return redirect("home")


@student_required
@require_POST
def spin(request, release_id):
    get_object_or_404(SpinRelease, pk=release_id)
    try:
        result = draw_card(student=request.user, release_id=release_id)
    except WorkflowError as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request,
            f"Você tirou {result.card.definition.name} — raridade {result.card.definition.rarity}!",
        )
    return redirect("home")


@teacher_required
def create_card(request):
    form = CardDefinitionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        card = form.save(commit=False)
        card.created_by = request.user
        card.save()
        messages.success(request, "Carta adicionada ao catálogo das suas turmas.")
        return redirect("home")
    return render(request, "plataforma/form_page.html", {
        "title": "Criar carta de recompensa",
        "form": form,
        "submit_label": "Adicionar carta",
        "help_text": "As cores são definidas automaticamente quando a carta é sorteada.",
    })


@student_required
def trade_room(request):
    return render(
        request,
        "plataforma/trade_room.html",
        {
            "form": TradingOfferForm(user=request.user),
            "inventory": CardInstance.objects.filter(owner=request.user).select_related(
                "definition"
            ),
            "incoming": TradingOffer.objects.filter(
                recipient=request.user, status=TradingOffer.Status.PENDING
            ).select_related("sender", "offered_card__definition", "requested_card__definition"),
            "outgoing": TradingOffer.objects.filter(
                sender=request.user, status=TradingOffer.Status.PENDING
            ).select_related("recipient", "offered_card__definition", "requested_card__definition"),
        },
    )


@student_required
@require_POST
def create_trade(request):
    form = TradingOfferForm(request.POST, user=request.user)
    if form.is_valid():
        try:
            offer_trade(
                sender=request.user,
                recipient=form.cleaned_data["recipient"],
                offered_card=form.cleaned_data["offered_card"],
                requested_card=form.cleaned_data["requested_card"],
            )
            messages.success(request, "Oferta enviada. A troca só acontece se o colega aceitar.")
        except WorkflowError as error:
            messages.error(request, str(error))
        except PermissionDenied:
            raise
    else:
        messages.error(request, "Revise os dados da troca.")
    return redirect("trade_room")


@student_required
@require_POST
def respond_to_trade(request, offer_id, action):
    if action not in ("accept", "decline", "cancel"):
        raise Http404
    get_object_or_404(TradingOffer, pk=offer_id)
    try:
        resolve_trade(offer_id=offer_id, user=request.user, action=action)
    except WorkflowError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Troca concluída." if action == "accept" else "Oferta encerrada.")
    return redirect("trade_room")
