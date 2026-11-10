from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse

from .models import (
    Activity,
    CardDefinition,
    CardGift,
    CardInstance,
    Classroom,
    Enrollment,
    Profile,
    Spin,
    StudentSubmission,
    TradingOffer,
)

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

    def test_student_cannot_create_classroom_or_cards(self):
        self.client.force_login(self.student)
        classroom_count = Classroom.objects.count()

        classroom_response = self.client.post(
            reverse("create_classroom"), {"name": "Fraude", "description": ""}
        )
        card_count = CardDefinition.objects.count()
        card_response = self.client.post(
            reverse("create_card"),
            {"name": "Carta forjada", "description": "Não autorizada.", "rarity": "S+"},
        )

        self.assertEqual(classroom_response.status_code, 403)
        self.assertEqual(card_response.status_code, 403)
        self.assertEqual(Classroom.objects.count(), classroom_count)
        self.assertEqual(CardDefinition.objects.count(), card_count)

    def test_ranking_uses_collection_card_values_and_ignores_unclaimed_cards(self):
        definitions = {
            rarity: CardDefinition.objects.create(
                created_by=self.teacher,
                name=f"Carta {rarity}",
                description="Carta do ranking.",
                rarity=rarity,
            )
            for rarity in CardDefinition.Rarity.values
        }
        for definition in definitions.values():
            CardInstance.objects.create(
                definition=definition,
                owner=self.student,
                color="#3787c5",
            )
        pending_card = CardInstance.objects.create(
            definition=definitions[CardDefinition.Rarity.S_PLUS],
            owner=self.student,
            color="#d4af37",
        )
        Spin.objects.create(student=self.student, card=pending_card)

        self.client.force_login(self.student)
        response = self.client.get(reverse("ranking"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["students"][0].collection_value, 680)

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

    def test_opening_packages_ignores_client_card_and_color_and_spends_points(self):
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
        self.student.profile.points = 2
        self.student.profile.save(update_fields=("points",))
        self.client.force_login(self.student)
        url = reverse("spin")
        payload = {"definition_id": forged_definition.pk, "color": "#000000", "rarity": "S+"}

        first_response = self.client.post(url, payload)
        second_response = self.client.post(url, payload)

        self.assertEqual(first_response.status_code, 302)
        self.assertEqual(second_response.status_code, 302)
        spins = Spin.objects.filter(student=self.student).select_related("card__definition")
        self.assertEqual(spins.count(), 2)
        self.assertTrue(all(spin.release is None for spin in spins))
        self.assertTrue(all(spin.card.definition == definition for spin in spins))
        self.assertTrue(
            all(
                spin.card.color
                in ("#4f9d69", "#3787c5", "#9b59b6", "#d27a36", "#e05d73")
                for spin in spins
            )
        )
        self.student.profile.refresh_from_db()
        self.assertEqual(self.student.profile.points, 0)
        self.assertEqual(CardInstance.objects.filter(owner=self.student).count(), 2)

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
                self.student.profile.points = 1
                self.student.profile.save(update_fields=("points",))
                self.client.force_login(self.student)
                self.client.post(reverse("spin"), {"color": "#000000"})
                card = CardInstance.objects.get(owner=self.student)
                self.assertEqual(card.definition, definition)
                self.assertEqual(card.color, expected_color)
                Spin.objects.filter(card=card).delete()
                card.delete()

    def test_student_can_open_a_package_without_class_enrollment(self):
        outsider = self.make_user("outsider")
        outsider.profile.points = 1
        outsider.profile.save(update_fields=("points",))
        CardDefinition.objects.create(
            created_by=self.teacher,
            name="Carta do catálogo",
            description="Disponível no pacote global.",
            rarity=CardDefinition.Rarity.A,
        )
        self.client.force_login(outsider)

        response = self.client.post(reverse("spin"))

        self.assertEqual(response.status_code, 302)
        spin = Spin.objects.get(student=outsider)
        self.assertIsNone(spin.release)
        outsider.profile.refresh_from_db()
        self.assertEqual(outsider.profile.points, 0)

    def test_student_without_points_cannot_open_a_package(self):
        CardDefinition.objects.create(
            created_by=self.teacher,
            name="Carta do catálogo",
            description="Disponível no pacote global.",
            rarity=CardDefinition.Rarity.A,
        )
        self.client.force_login(self.student)

        response = self.client.post(reverse("spin"))

        self.assertRedirects(response, reverse("collection"))
        self.assertFalse(Spin.objects.exists())
        self.assertEqual(CardInstance.objects.filter(owner=self.student).count(), 0)

    def test_student_can_gift_a_card_to_a_classmate(self):
        classmate = self.make_user("classmate")
        Enrollment.objects.create(classroom=self.classroom, student=classmate)
        definition = CardDefinition.objects.create(
            created_by=self.teacher, name="Carta", description="Teste", rarity="A"
        )
        card = CardInstance.objects.create(
            definition=definition, owner=self.student, color="#3787c5"
        )
        self.client.force_login(self.student)

        response = self.client.post(
            reverse("send_gift"),
            {"card": card.pk, "recipient_username": classmate.username},
        )

        self.assertRedirects(response, reverse("collection"))
        card.refresh_from_db()
        self.assertEqual(card.owner, classmate)
        self.assertTrue(
            CardGift.objects.filter(card=card, sender=self.student, recipient=classmate).exists()
        )

    def test_gift_form_rejects_a_card_owned_by_another_student(self):
        classmate = self.make_user("classmate")
        Enrollment.objects.create(classroom=self.classroom, student=classmate)
        definition = CardDefinition.objects.create(
            created_by=self.teacher, name="Carta", description="Teste", rarity="A"
        )
        another_card = CardInstance.objects.create(
            definition=definition, owner=classmate, color="#c0c6d0"
        )
        self.client.force_login(self.student)

        response = self.client.post(
            reverse("send_gift"),
            {"card": another_card.pk, "recipient_username": classmate.username},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["gift_modal_open"])
        self.assertFalse(CardGift.objects.exists())
        self.assertEqual(another_card.owner, classmate)

    def test_student_cannot_gift_a_card_to_an_unrelated_account(self):
        outsider = self.make_user("outsider")
        other_classroom = Classroom.objects.create(teacher=self.teacher, name="Outra turma")
        Enrollment.objects.create(classroom=other_classroom, student=outsider)
        definition = CardDefinition.objects.create(
            created_by=self.teacher, name="Carta", description="Teste", rarity="A"
        )
        card = CardInstance.objects.create(
            definition=definition, owner=self.student, color="#3787c5"
        )
        self.client.force_login(self.student)

        response = self.client.post(
            reverse("send_gift"),
            {"card": card.pk, "recipient_username": outsider.username},
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(CardGift.objects.exists())
        card.refresh_from_db()
        self.assertEqual(card.owner, self.student)

    def test_collection_only_shows_cards_owned_by_the_student(self):
        classmate = self.make_user("classmate")
        definition = CardDefinition.objects.create(
            created_by=self.teacher, name="Carta", description="Teste", rarity="A"
        )
        CardInstance.objects.create(definition=definition, owner=classmate, color="#c0c6d0")
        own_card = CardInstance.objects.create(
            definition=definition, owner=self.student, color="#9b59b6"
        )
        self.client.force_login(self.student)

        response = self.client.get(reverse("collection"))

        self.assertContains(response, own_card.definition.name)
        self.assertNotContains(response, classmate.username)

    def test_gift_recipient_search_only_returns_classmates(self):
        classmate = self.make_user("classmate")
        outsider = self.make_user("classmate_outside")
        Enrollment.objects.create(classroom=self.classroom, student=classmate)
        other_classroom = Classroom.objects.create(teacher=self.teacher, name="Outra turma")
        Enrollment.objects.create(classroom=other_classroom, student=outsider)
        self.client.force_login(self.student)

        response = self.client.get(
            reverse("search_gift_recipients"), {"q": "class"}
        )

        self.assertEqual(response.json(), {"results": [classmate.username]})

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
