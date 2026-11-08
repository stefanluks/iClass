from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse

from .models import (
    Activity,
    CardDefinition,
    CardInstance,
    Classroom,
    Enrollment,
    Profile,
    Spin,
    SpinRelease,
    StudentSubmission,
    TradingOffer,
)
from .services import resolve_trade

User = get_user_model()


class PlatformSecurityTests(TestCase):
    def setUp(self):
        self.teacher = self.make_user("teacher")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))
        self.student = self.make_user("student")
        self.classroom = Classroom.objects.create(teacher=self.teacher, name="Python")
        Enrollment.objects.create(classroom=self.classroom, student=self.student)
        self.activity = Activity.objects.create(
            classroom=self.classroom,
            title="Primeira atividade",
            description="Explique seu código.",
            max_points=10,
        )
        CardDefinition.objects.filter(created_by__isnull=True).delete()

    @staticmethod
    def make_user(username):
        return User.objects.create_user(username=username, password="Safe-test-pass-314")

    def test_public_registration_cannot_assign_teacher_role(self):
        response = Client().post(
            reverse("signup"),
            {
                "username": "newstudent",
                "email": "newstudent@example.test",
                "password1": "Strong-test-password-2026",
                "password2": "Strong-test-password-2026",
                "role": Profile.Role.TEACHER,
                "points": 100000,
            },
        )

        self.assertEqual(response.status_code, 302)
        created = User.objects.get(username="newstudent")
        self.assertEqual(created.profile.role, Profile.Role.STUDENT)
        self.assertEqual(created.profile.points, 0)

    def test_signup_rejects_post_without_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(reverse("signup"), {})
        self.assertEqual(response.status_code, 403)

    def test_student_cannot_create_classroom_or_release_rewards(self):
        self.client.force_login(self.student)
        classroom_count = Classroom.objects.count()

        classroom_response = self.client.post(
            reverse("create_classroom"), {"name": "Fraude", "description": ""}
        )
        spin_response = self.client.post(reverse("release_spin", args=(self.classroom.pk,)))

        self.assertEqual(classroom_response.status_code, 403)
        self.assertEqual(spin_response.status_code, 403)
        self.assertEqual(Classroom.objects.count(), classroom_count)
        self.assertFalse(SpinRelease.objects.exists())

    def test_student_can_join_a_class_with_its_code(self):
        joining_student = self.make_user("joiningstudent")
        self.client.force_login(joining_student)

        response = self.client.post(
            reverse("join_classroom"),
            {"join_code": self.classroom.join_code.lower()},
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            Enrollment.objects.filter(
                classroom=self.classroom, student=joining_student
            ).exists()
        )

    def test_teacher_can_create_a_class_and_activity(self):
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("create_classroom"),
            {"name": "Nova turma", "description": "Turma de testes"},
        )
        classroom = Classroom.objects.get(name="Nova turma")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(classroom.join_code), 16)

        response = self.client.post(
            reverse("create_activity", args=(classroom.pk,)),
            {
                "title": "Desafio inicial",
                "description": "Escreva um programa.",
                "max_points": 20,
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(Activity.objects.filter(classroom=classroom).exists())

    def test_staff_user_can_create_and_open_a_classroom_from_the_platform(self):
        admin = self.make_user("admin")
        admin.is_staff = True
        admin.save(update_fields=("is_staff",))
        self.client.force_login(admin)

        self.assertContains(self.client.get(reverse("home")), reverse("create_classroom"))
        response = self.client.post(
            reverse("create_classroom"),
            {"name": "Turma do administrador", "description": "Criada pela plataforma."},
        )

        classroom = Classroom.objects.get(name="Turma do administrador")
        self.assertRedirects(
            response,
            reverse("classroom_detail", args=(classroom.pk,)),
        )
        self.assertEqual(self.client.get(response.url).status_code, 200)

    def test_student_submission_ignores_forged_score_and_status(self):
        self.client.force_login(self.student)
        response = self.client.post(
            reverse("submit_activity", args=(self.activity.pk,)),
            {
                "answer": "Minha resposta",
                "status": StudentSubmission.Status.APPROVED,
                "points_awarded": 100000,
                "student": self.teacher.pk,
            },
        )

        self.assertEqual(response.status_code, 302)
        submission = StudentSubmission.objects.get(activity=self.activity)
        self.assertEqual(submission.student, self.student)
        self.assertEqual(submission.status, StudentSubmission.Status.PENDING)
        self.assertEqual(submission.points_awarded, 0)
        self.assertEqual(self.student.profile.points, 0)

    def test_student_can_submit_only_once(self):
        self.client.force_login(self.student)
        url = reverse("submit_activity", args=(self.activity.pk,))

        self.client.post(url, {"answer": "Primeira"})
        self.client.post(url, {"answer": "Tentativa duplicada", "points_awarded": 10})

        self.assertEqual(StudentSubmission.objects.filter(activity=self.activity).count(), 1)
        self.assertEqual(StudentSubmission.objects.get().answer, "Primeira")

    def test_unenrolled_student_cannot_submit_or_read_activity(self):
        outsider = self.make_user("outsider")
        self.client.force_login(outsider)

        submit_response = self.client.post(
            reverse("submit_activity", args=(self.activity.pk,)), {"answer": "Invadindo"}
        )
        detail_response = self.client.get(reverse("activity_detail", args=(self.activity.pk,)))

        self.assertEqual(submit_response.status_code, 403)
        self.assertEqual(detail_response.status_code, 403)
        self.assertFalse(StudentSubmission.objects.exists())

    def test_student_cannot_grade_or_award_points(self):
        submission = StudentSubmission.objects.create(
            activity=self.activity, student=self.student, answer="Resposta"
        )
        self.client.force_login(self.student)

        response = self.client.post(
            reverse("grade_submission", args=(submission.pk,)),
            {"action": "approve", "points_awarded": 100000, "feedback": ""},
        )

        self.assertEqual(response.status_code, 403)
        submission.refresh_from_db()
        self.student.profile.refresh_from_db()
        self.assertEqual(submission.status, StudentSubmission.Status.PENDING)
        self.assertEqual(self.student.profile.points, 0)

    def test_other_teacher_cannot_grade_submission(self):
        other_teacher = self.make_user("otherteacher")
        other_teacher.profile.role = Profile.Role.TEACHER
        other_teacher.profile.save(update_fields=("role",))
        submission = StudentSubmission.objects.create(
            activity=self.activity, student=self.student, answer="Resposta"
        )
        self.client.force_login(other_teacher)

        response = self.client.post(
            reverse("grade_submission", args=(submission.pk,)),
            {"action": "approve", "points_awarded": 5},
        )

        self.assertEqual(response.status_code, 404)
        submission.refresh_from_db()
        self.assertEqual(submission.status, StudentSubmission.Status.PENDING)

    def test_teacher_cannot_award_more_than_activity_maximum(self):
        submission = StudentSubmission.objects.create(
            activity=self.activity, student=self.student, answer="Resposta"
        )
        self.client.force_login(self.teacher)

        response = self.client.post(
            reverse("grade_submission", args=(submission.pk,)),
            {"action": "approve", "points_awarded": 11},
        )

        self.assertEqual(response.status_code, 302)
        submission.refresh_from_db()
        self.student.profile.refresh_from_db()
        self.assertEqual(submission.status, StudentSubmission.Status.PENDING)
        self.assertEqual(self.student.profile.points, 0)

    def test_submission_approval_awards_points_once(self):
        submission = StudentSubmission.objects.create(
            activity=self.activity, student=self.student, answer="Resposta"
        )
        self.client.force_login(self.teacher)
        url = reverse("grade_submission", args=(submission.pk,))
        payload = {"action": "approve", "points_awarded": 8, "feedback": "Muito bem"}

        first_response = self.client.post(url, payload)
        second_response = self.client.post(url, payload)

        self.assertEqual(first_response.status_code, 302)
        self.assertEqual(second_response.status_code, 302)
        submission.refresh_from_db()
        self.student.profile.refresh_from_db()
        self.assertEqual(submission.status, StudentSubmission.Status.APPROVED)
        self.assertEqual(submission.points_awarded, 8)
        self.assertEqual(self.student.profile.points, 8)

    def test_rejection_ignores_forged_award(self):
        submission = StudentSubmission.objects.create(
            activity=self.activity, student=self.student, answer="Resposta"
        )
        self.client.force_login(self.teacher)

        self.client.post(
            reverse("grade_submission", args=(submission.pk,)),
            {"action": "reject", "points_awarded": 10},
        )

        submission.refresh_from_db()
        self.student.profile.refresh_from_db()
        self.assertEqual(submission.status, StudentSubmission.Status.REJECTED)
        self.assertEqual(submission.points_awarded, 0)
        self.assertEqual(self.student.profile.points, 0)

    def test_spin_ignores_client_card_and_color_and_cannot_repeat(self):
        definition = CardDefinition.objects.create(
            created_by=self.teacher,
            name="Carta comum",
            description="Carta controlada pelo servidor.",
            rarity=CardDefinition.Rarity.C,
        )
        forged_definition = CardDefinition.objects.create(
            created_by=self.student,
            name="Carta forjada",
            description="Não pertence ao catálogo desta turma.",
            rarity=CardDefinition.Rarity.S_PLUS,
        )
        release = SpinRelease.objects.create(classroom=self.classroom)
        self.client.force_login(self.student)
        url = reverse("spin", args=(release.pk,))
        payload = {"definition_id": forged_definition.pk, "color": "#000000", "rarity": "S+"}

        first_response = self.client.post(url, payload)
        second_response = self.client.post(url, payload)

        self.assertEqual(first_response.status_code, 302)
        self.assertEqual(second_response.status_code, 302)
        spin = Spin.objects.get(release=release, student=self.student)
        self.assertEqual(spin.card.definition, definition)
        self.assertIn(spin.card.color, ("#4f9d69", "#3787c5", "#9b59b6", "#d27a36", "#e05d73"))
        self.assertEqual(CardInstance.objects.filter(owner=self.student).count(), 1)

    def test_spin_enforces_silver_and_gold_colors(self):
        for rarity, expected_color in (
            (CardDefinition.Rarity.S, "#c0c6d0"),
            (CardDefinition.Rarity.S_PLUS, "#d4af37"),
        ):
            with self.subTest(rarity=rarity):
                CardDefinition.objects.filter(created_by=self.teacher).delete()
                definition = CardDefinition.objects.create(
                    created_by=self.teacher,
                    name=f"Carta {rarity}",
                    description="Cor definida pelo servidor.",
                    rarity=rarity,
                )
                release = SpinRelease.objects.create(classroom=self.classroom)
                self.client.force_login(self.student)
                self.client.post(
                    reverse("spin", args=(release.pk,)), {"color": "#000000"}
                )
                card = CardInstance.objects.get(owner=self.student)
                self.assertEqual(card.definition, definition)
                self.assertEqual(card.color, expected_color)
                Spin.objects.filter(card=card).delete()
                card.delete()
                release.delete()

    def test_spin_requires_class_enrollment(self):
        outsider = self.make_user("outsider")
        release = SpinRelease.objects.create(classroom=self.classroom)
        self.client.force_login(outsider)

        response = self.client.post(reverse("spin", args=(release.pk,)))

        self.assertEqual(response.status_code, 403)
        self.assertFalse(Spin.objects.exists())

    def test_trade_rejects_cards_not_owned_by_selected_people(self):
        classmate = self.make_user("classmate")
        Enrollment.objects.create(classroom=self.classroom, student=classmate)
        definition = CardDefinition.objects.create(
            created_by=self.teacher, name="Carta", description="Teste", rarity="A"
        )
        mine = CardInstance.objects.create(definition=definition, owner=self.student, color="#3787c5")
        theirs = CardInstance.objects.create(definition=definition, owner=classmate, color="#c0c6d0")
        self.client.force_login(self.student)

        response = self.client.post(
            reverse("create_trade"),
            {
                "offered_card": mine.pk,
                "recipient": classmate.pk,
                "requested_card": mine.pk,
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(TradingOffer.objects.exists())
        self.assertEqual(theirs.owner, classmate)

    def test_trade_cannot_offer_another_students_card(self):
        classmate = self.make_user("classmate")
        Enrollment.objects.create(classroom=self.classroom, student=classmate)
        definition = CardDefinition.objects.create(
            created_by=self.teacher, name="Carta", description="Teste", rarity="A"
        )
        another_card = CardInstance.objects.create(
            definition=definition, owner=classmate, color="#c0c6d0"
        )
        requested = CardInstance.objects.create(
            definition=definition, owner=classmate, color="#3787c5"
        )
        self.client.force_login(self.student)

        self.client.post(
            reverse("create_trade"),
            {
                "offered_card": another_card.pk,
                "recipient": classmate.pk,
                "requested_card": requested.pk,
            },
        )

        self.assertFalse(TradingOffer.objects.exists())
        self.assertEqual(another_card.owner, classmate)

    def test_trade_room_does_not_expose_cards_of_unrelated_students(self):
        classmate = self.make_user("classmate")
        outsider = self.make_user("outsider")
        Enrollment.objects.create(classroom=self.classroom, student=classmate)
        other_classroom = Classroom.objects.create(teacher=self.teacher, name="Outra turma")
        Enrollment.objects.create(classroom=other_classroom, student=outsider)
        definition = CardDefinition.objects.create(
            created_by=self.teacher, name="Carta", description="Teste", rarity="A"
        )
        CardInstance.objects.create(definition=definition, owner=classmate, color="#c0c6d0")
        CardInstance.objects.create(
            definition=definition, owner=outsider, color="#9b59b6"
        )
        self.client.force_login(self.student)

        response = self.client.get(reverse("trade_room"))

        self.assertContains(response, "classmate")
        self.assertNotContains(response, "outsider")

    def test_only_recipient_can_accept_trade_and_both_cards_move(self):
        classmate = self.make_user("classmate")
        Enrollment.objects.create(classroom=self.classroom, student=classmate)
        definition = CardDefinition.objects.create(
            created_by=self.teacher, name="Carta", description="Teste", rarity="A"
        )
        mine = CardInstance.objects.create(definition=definition, owner=self.student, color="#3787c5")
        theirs = CardInstance.objects.create(definition=definition, owner=classmate, color="#c0c6d0")
        offer = TradingOffer.objects.create(
            sender=self.student,
            recipient=classmate,
            offered_card=mine,
            requested_card=theirs,
        )

        with self.assertRaises(PermissionDenied):
            resolve_trade(offer_id=offer.pk, user=self.make_user("outsider"), action="accept")

        offer.refresh_from_db()
        self.assertEqual(offer.status, TradingOffer.Status.PENDING)
        self.assertEqual(mine.owner, self.student)
        self.assertEqual(theirs.owner, classmate)

        self.client.force_login(classmate)
        response = self.client.post(
            reverse("respond_to_trade", args=(offer.pk, "accept"))
        )

        self.assertEqual(response.status_code, 302)
        offer.refresh_from_db()
        mine.refresh_from_db()
        theirs.refresh_from_db()
        self.assertEqual(offer.status, TradingOffer.Status.ACCEPTED)
        self.assertEqual(mine.owner, classmate)
        self.assertEqual(theirs.owner, self.student)

    def test_database_prevents_a_card_from_having_two_pending_offers(self):
        classmate = self.make_user("classmate")
        second_classmate = self.make_user("secondclassmate")
        Enrollment.objects.create(classroom=self.classroom, student=classmate)
        Enrollment.objects.create(classroom=self.classroom, student=second_classmate)
        definition = CardDefinition.objects.create(
            created_by=self.teacher, name="Carta", description="Teste", rarity="A"
        )
        offered = CardInstance.objects.create(
            definition=definition, owner=self.student, color="#3787c5"
        )
        first_request = CardInstance.objects.create(
            definition=definition, owner=classmate, color="#c0c6d0"
        )
        second_request = CardInstance.objects.create(
            definition=definition, owner=second_classmate, color="#9b59b6"
        )
        TradingOffer.objects.create(
            sender=self.student,
            recipient=classmate,
            offered_card=offered,
            requested_card=first_request,
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                TradingOffer.objects.create(
                    sender=self.student,
                    recipient=second_classmate,
                    offered_card=offered,
                    requested_card=second_request,
                )

        self.assertEqual(
            TradingOffer.objects.filter(
                offered_card=offered, status=TradingOffer.Status.PENDING
            ).count(),
            1,
        )
