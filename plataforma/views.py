from functools import wraps
from pathlib import Path
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Case, IntegerField, Q, Sum, Value, When
from django.db.models.functions import Coalesce
from django.http import FileResponse, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from .forms import (
    ActivityForm,
    CardDefinitionForm,
    CardGiftForm,
    ClassroomForm,
    GradeForm,
    ProfileEditForm,
    StudentRegistrationForm,
    SubmissionForm,
)
from .models import (
    Activity,
    CardDefinition,
    CardInstance,
    Classroom,
    Enrollment,
    Profile,
    Spin,
    StudentSubmission,
)
from .services import (
    WorkflowError,
    approve_submission,
    claim_spin as claim_spin_service,
    draw_card,
    forfeit_spin as forfeit_spin_service,
    forfeit_unresolved_spins,
    send_card_gift,
    start_spin_reveal,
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
        context["enrollments"] = Enrollment.objects.filter(student=request.user).select_related(
            "classroom"
        )
    return render(request, "plataforma/home.html", context)


@login_required
def ranking(request):
    students = (
        Profile.objects.filter(
            role=Profile.Role.STUDENT,
            user__is_active=True,
            user__is_staff=False,
        )
        .annotate(
            collection_value=Coalesce(
                Sum(
                    Case(
                        When(
                            user__cards__definition__rarity=CardDefinition.Rarity.C,
                            then=Value(10),
                        ),
                        When(
                            user__cards__definition__rarity=CardDefinition.Rarity.B,
                            then=Value(20),
                        ),
                        When(
                            user__cards__definition__rarity=CardDefinition.Rarity.A,
                            then=Value(50),
                        ),
                        When(
                            user__cards__definition__rarity=CardDefinition.Rarity.S,
                            then=Value(100),
                        ),
                        When(
                            user__cards__definition__rarity=CardDefinition.Rarity.S_PLUS,
                            then=Value(500),
                        ),
                        default=Value(0),
                        output_field=IntegerField(),
                    ),
                    filter=Q(user__cards__spin__isnull=True)
                    | Q(user__cards__spin__status=Spin.Status.CLAIMED),
                ),
                Value(0),
            )
        )
        .select_related("user")
        .order_by("-collection_value", "user__username")
    )
    return render(request, "plataforma/ranking.html", {"students": students})


@login_required
def available_cards(request):
    if not (
        request.user.is_staff
        or has_role(request.user, Profile.Role.TEACHER)
        or has_role(request.user, Profile.Role.STUDENT)
    ):
        raise PermissionDenied
    return render(
        request,
        "plataforma/available_cards.html",
        {
            "cards": CardDefinition.objects.annotate(
                coin_value=Case(
                    When(rarity=CardDefinition.Rarity.C, then=Value(10)),
                    When(rarity=CardDefinition.Rarity.B, then=Value(20)),
                    When(rarity=CardDefinition.Rarity.A, then=Value(50)),
                    When(rarity=CardDefinition.Rarity.S, then=Value(100)),
                    When(rarity=CardDefinition.Rarity.S_PLUS, then=Value(500)),
                    default=Value(0),
                    output_field=IntegerField(),
                )
            )
        },
    )


@login_required
def edit_profile(request):
    form = ProfileEditForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        request.user.username = form.cleaned_data["username"]
        request.user.email = form.cleaned_data["email"]
        request.user.profile.avatar = form.cleaned_data["avatar"]
        request.user.save(update_fields=("username", "email"))
        request.user.profile.save(update_fields=("avatar",))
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
    inventory = (
        CardInstance.objects.filter(owner=enrollment.student)
        .filter(Q(spin__isnull=True) | Q(spin__status=Spin.Status.CLAIMED))
        .select_related("definition")
    )
    return render(
        request,
        "plataforma/student_collection.html",
        {
            "classroom": classroom,
            "student": enrollment.student,
            "inventory": inventory,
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

    content_type = image_types.get(extension, "application/octet-stream")
    response = FileResponse(
        submission.attachment.open("rb"),
        as_attachment=extension not in image_types and extension != ".pdf",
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


@student_required
@require_POST
def spin(request):
    try:
        result = draw_card(student=request.user)
    except WorkflowError as error:
        messages.error(request, str(error))
        return redirect("collection")
    return redirect(f"{reverse('collection')}?opened={result.pk}")


@student_required
@require_POST
@never_cache
def finish_spin(request, spin_id):
    if not claim_spin_service(student=request.user, spin_id=spin_id):
        messages.error(request, "Esta abertura não está mais disponível.")
    else:
        messages.success(request, "Carta adicionada à sua coleção.")
    return redirect("collection")


@student_required
@require_POST
@never_cache
def abandon_spin(request, spin_id):
    if forfeit_spin_service(student=request.user, spin_id=spin_id):
        messages.error(
            request,
            "A abertura foi interrompida. O ponto gasto e a carta foram perdidos.",
        )
    return HttpResponse(status=204)


@teacher_required
def create_card(request):
    form = CardDefinitionForm(request.POST or None)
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
        "help_text": "As cores são definidas automaticamente quando a carta é sorteada.",
        "wide_form": True,
    })


@student_required
@never_cache
def collection(request, gift_form=None, gift_modal_open=False):
    opened_spin = None
    try:
        opened_spin_id = int(request.GET.get("opened", ""))
    except ValueError:
        opened_spin_id = None
    if opened_spin_id:
        opened_spin, forfeited = start_spin_reveal(
            student=request.user,
            spin_id=opened_spin_id,
        )
        if opened_spin is None:
            if forfeited:
                messages.error(
                    request,
                    "A abertura foi repetida ou interrompida. O ponto gasto e a carta foram perdidos.",
                )
            return redirect("collection")
    elif forfeit_unresolved_spins(student=request.user):
        messages.error(
            request,
            "A abertura foi interrompida. O ponto gasto e a carta foram perdidos.",
        )

    return render(
        request,
        "plataforma/collection.html",
        {
            "gift_form": gift_form or CardGiftForm(user=request.user),
            "gift_modal_open": gift_modal_open,
            "opened_spin": opened_spin,
            "points": request.user.profile.points,
            "inventory": CardInstance.objects.filter(owner=request.user)
            .filter(Q(spin__isnull=True) | Q(spin__status=Spin.Status.CLAIMED))
            .select_related("definition"),
        },
    )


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
