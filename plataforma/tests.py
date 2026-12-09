from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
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
    PackPurchase,
    Profile,
    ShopItem,
    ShopItemPurchase,
    SpecialEvent,
    SpecialEventSubmission,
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
                "coins": 100000,
            },
        )

        self.assertEqual(response.status_code, 302)
        created = User.objects.get(username="newstudent")
        self.assertEqual(created.profile.role, Profile.Role.STUDENT)
        self.assertEqual(created.profile.coins, 0)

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
        item_count = ShopItem.objects.count()
        item_response = self.client.post(
            reverse("create_shop_item"),
            {"name": "Brinde forjado", "description": "Não autorizado.", "price": 1},
        )

        self.assertEqual(classroom_response.status_code, 403)
        self.assertEqual(card_response.status_code, 403)
        self.assertEqual(item_response.status_code, 403)
        self.assertEqual(Classroom.objects.count(), classroom_count)
        self.assertEqual(CardDefinition.objects.count(), card_count)
        self.assertEqual(ShopItem.objects.count(), item_count)

    def test_teacher_can_create_a_shop_item(self):
        self.client.force_login(self.teacher)

        response = self.client.post(
            reverse("create_shop_item"),
            {
                "name": "Bombom artesanal",
                "description": "Um brinde para a turma.",
                "price": 100,
                "stock": 3,
                "is_active": "on",
            },
        )

        self.assertRedirects(response, reverse("home"))
        item = ShopItem.objects.get(name="Bombom artesanal")
        self.assertEqual(item.created_by, self.teacher)
        self.assertTrue(item.is_active)
        self.assertEqual(item.stock, 3)

    def test_teacher_can_view_edit_and_remove_a_shop_item(self):
        item = ShopItem.objects.create(
            name="Brinde",
            description="Item antigo.",
            price=50,
            stock=2,
            created_by=self.teacher,
        )
        self.client.force_login(self.teacher)

        list_response = self.client.get(reverse("teacher_shop"))
        self.assertContains(list_response, "Brinde")
        self.assertContains(list_response, "2 unidades em estoque")

        edit_response = self.client.post(
            reverse("edit_shop_item", args=(item.pk,)),
            {
                "name": "Brinde atualizado",
                "description": "Descrição atualizada.",
                "price": 75,
                "stock": 4,
                "is_active": "on",
            },
        )
        self.assertRedirects(edit_response, reverse("teacher_shop"))
        item.refresh_from_db()
        self.assertEqual(item.name, "Brinde atualizado")
        self.assertEqual(item.price, 75)
        self.assertEqual(item.stock, 4)

        remove_response = self.client.post(reverse("remove_shop_item", args=(item.pk,)))
        self.assertRedirects(remove_response, reverse("teacher_shop"))
        item.refresh_from_db()
        self.assertFalse(item.is_active)
        self.assertContains(self.client.get(reverse("teacher_shop")), "Removido")
        self.assertNotContains(self.client.get(reverse("shop")), "Brinde atualizado")

    def test_student_cannot_manage_teacher_shop_items(self):
        item = ShopItem.objects.create(
            name="Brinde privado",
            price=100,
            created_by=self.teacher,
        )
        self.client.force_login(self.student)

        self.assertEqual(self.client.get(reverse("teacher_shop")).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("edit_shop_item", args=(item.pk,))).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(reverse("remove_shop_item", args=(item.pk,))).status_code,
            403,
        )
        item.refresh_from_db()
        self.assertTrue(item.is_active)

    def test_ranking_uses_accumulated_points_not_card_values(self):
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
        self.student.profile.total_points = 42
        self.student.profile.save(update_fields=("total_points",))
        response = self.client.get(reverse("ranking"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["students"][0].total_points, 42)
        self.assertContains(
            response,
            reverse("ranking_student_collection", args=(self.student.pk,)),
        )

        collection_response = self.client.get(
            reverse("ranking_student_collection", args=(self.student.pk,))
        )
        self.assertEqual(collection_response.status_code, 200)
        self.assertContains(collection_response, "Carta C")
        self.assertContains(collection_response, "Voltar para o ranking")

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

    def test_teacher_can_create_a_special_event(self):
        self.client.force_login(self.teacher)

        response = self.client.post(
            reverse("create_special_event"),
            {
                "title": "Mostra de projetos",
                "description": "Apresentem o projeto em grupo.",
                "max_points": 25,
            },
        )

        event = SpecialEvent.objects.get(title="Mostra de projetos")
        self.assertRedirects(
            response, reverse("special_event_detail", args=(event.pk,))
        )
        self.assertEqual(event.teacher, self.teacher)
        self.assertEqual(event.max_points, 25)
        self.assertContains(self.client.get(reverse("home")), "Mostra de projetos")

    def test_teacher_can_edit_a_special_event(self):
        event = SpecialEvent.objects.create(
            teacher=self.teacher,
            title="Evento original",
            description="Descrição original.",
        )
        self.client.force_login(self.teacher)

        manage_response = self.client.get(reverse("manage_special_events"))
        self.assertContains(
            manage_response, reverse("edit_special_event", args=(event.pk,))
        )
        self.assertContains(
            manage_response, reverse("delete_special_event", args=(event.pk,))
        )
        response = self.client.post(
            reverse("edit_special_event", args=(event.pk,)),
            {
                "title": "Evento atualizado",
                "description": "Descrição atualizada.",
                "max_points": 30,
                "game_type": "",
                "entry_card_rarity": "",
            },
        )

        self.assertRedirects(response, reverse("manage_special_events"))
        event.refresh_from_db()
        self.assertEqual(event.title, "Evento atualizado")
        self.assertEqual(event.description, "Descrição atualizada.")
        self.assertEqual(event.max_points, 30)

    def test_teacher_can_delete_a_special_event_and_its_submissions(self):
        event = SpecialEvent.objects.create(
            teacher=self.teacher,
            title="Evento a excluir",
            description="Entrega em grupo.",
        )
        submission = SpecialEventSubmission.objects.create(
            event=event,
            submitted_by=self.student,
        )
        self.client.force_login(self.teacher)

        confirm_response = self.client.get(
            reverse("delete_special_event", args=(event.pk,))
        )
        self.assertContains(confirm_response, "As entregas")
        response = self.client.post(
            reverse("delete_special_event", args=(event.pk,))
        )

        self.assertRedirects(response, reverse("manage_special_events"))
        self.assertFalse(SpecialEvent.objects.filter(pk=event.pk).exists())
        self.assertFalse(
            SpecialEventSubmission.objects.filter(pk=submission.pk).exists()
        )

    def test_teacher_cannot_edit_or_delete_another_teachers_event(self):
        event = SpecialEvent.objects.create(
            teacher=self.teacher,
            title="Evento privado",
            description="Somente o dono pode gerenciá-lo.",
        )
        other_teacher = self.make_user("eventoutsider")
        other_teacher.profile.role = Profile.Role.TEACHER
        other_teacher.profile.save(update_fields=("role",))
        self.client.force_login(other_teacher)

        edit_response = self.client.post(
            reverse("edit_special_event", args=(event.pk,)),
            {"title": "Alteração não autorizada"},
        )
        delete_response = self.client.post(
            reverse("delete_special_event", args=(event.pk,))
        )

        self.assertEqual(edit_response.status_code, 404)
        self.assertEqual(delete_response.status_code, 404)
        self.assertTrue(SpecialEvent.objects.filter(pk=event.pk).exists())

    def test_special_event_is_visible_to_class_students_and_accepts_cross_class_groups_once(self):
        event = SpecialEvent.objects.create(
            teacher=self.teacher,
            title="Mostra de projetos",
            description="Apresentem o projeto.",
        )
        other_teacher = self.make_user("anotherteacher")
        other_teacher.profile.role = Profile.Role.TEACHER
        other_teacher.profile.save(update_fields=("role",))
        other_classroom = Classroom.objects.create(teacher=other_teacher, name="Outra turma")
        other_student = self.make_user("otherstudent")
        Enrollment.objects.create(classroom=other_classroom, student=other_student)

        self.client.force_login(self.student)
        home_response = self.client.get(reverse("home"))
        self.assertContains(home_response, reverse("special_event_detail", args=(event.pk,)))
        self.assertContains(home_response, "EVENTO ESPECIAL")
        event_page = self.client.get(reverse("special_event_detail", args=(event.pk,)))
        self.assertContains(event_page, "Buscar integrantes do grupo")
        self.assertContains(
            event_page, reverse("search_special_event_members")
        )
        self.assertNotContains(event_page, "<select")
        search_response = self.client.get(
            reverse("search_special_event_members"), {"q": "otherstudent"}
        )
        self.assertEqual(
            search_response.json()["results"],
            [{"id": other_student.pk, "username": "otherstudent"}],
        )
        response = self.client.post(
            reverse("submit_special_event", args=(event.pk,)),
            {
                "attachment": SimpleUploadedFile(
                    "apresentacao.pdf", b"%PDF-1.4\nArquivo do grupo"
                ),
                "members": [str(other_student.pk)],
            },
        )

        submission = SpecialEventSubmission.objects.get(event=event)
        self.assertRedirects(response, reverse("special_event_detail", args=(event.pk,)))
        self.assertEqual(
            set(submission.members.values_list("pk", flat=True)),
            {self.student.pk, other_student.pk},
        )
        self.assertTrue(submission.attachment.name.endswith(".pdf"))
        self.client.force_login(self.teacher)
        teacher_attachment_response = self.client.get(
            reverse("special_event_submission_attachment", args=(submission.pk,))
        )
        self.assertEqual(teacher_attachment_response.status_code, 200)
        self.client.force_login(other_student)
        self.assertContains(
            self.client.get(reverse("special_event_detail", args=(event.pk,))),
            "Baixar documento do grupo",
        )
        attachment_response = self.client.get(
            reverse("special_event_submission_attachment", args=(submission.pk,))
        )
        self.assertEqual(attachment_response.status_code, 200)
        self.assertEqual(attachment_response["Content-Type"], "application/pdf")
        another_student = self.make_user("thirdstudent")
        Enrollment.objects.create(classroom=other_classroom, student=another_student)
        duplicate_response = self.client.post(
            reverse("submit_special_event", args=(event.pk,)),
            {
                "attachment": SimpleUploadedFile(
                    "segunda-entrega.pdf", b"%PDF-1.4\nOutra entrega"
                ),
                "members": [str(another_student.pk)],
            },
        )
        self.assertEqual(SpecialEventSubmission.objects.filter(event=event).count(), 1)
        self.assertRedirects(
            duplicate_response, reverse("special_event_detail", args=(event.pk,))
        )

    def test_special_event_requires_a_pdf_or_docx_attachment(self):
        event = SpecialEvent.objects.create(
            teacher=self.teacher,
            title="Evento com documento",
            description="Envie o documento do grupo.",
        )
        other_student = self.make_user("documentteammate")
        Enrollment.objects.create(classroom=self.classroom, student=other_student)
        self.client.force_login(self.student)

        response = self.client.post(
            reverse("submit_special_event", args=(event.pk,)),
            {
                "attachment": SimpleUploadedFile("resposta.txt", b"Somente texto"),
                "members": [str(other_student.pk)],
            },
        )

        self.assertRedirects(response, reverse("special_event_detail", args=(event.pk,)))
        self.assertFalse(SpecialEventSubmission.objects.filter(event=event).exists())

    def test_teacher_can_approve_special_event_and_award_points_to_every_group_member_once(self):
        event = SpecialEvent.objects.create(
            teacher=self.teacher,
            title="Evento com nota",
            description="Entrega em grupo.",
            max_points=20,
        )
        teammate = self.make_user("gradedteammate")
        submission = SpecialEventSubmission.objects.create(
            event=event,
            submitted_by=self.student,
        )
        submission.members.set((self.student, teammate))
        self.client.force_login(self.teacher)

        self.assertContains(
            self.client.get(reverse("special_event_detail", args=(event.pk,))),
            "Pontos (0–20)",
        )
        url = reverse("grade_special_event_submission", args=(submission.pk,))
        payload = {"action": "approve", "points_awarded": 17, "feedback": "Ótimo trabalho."}

        response = self.client.post(url, payload)
        duplicate_response = self.client.post(url, payload)

        self.assertRedirects(response, reverse("special_event_detail", args=(event.pk,)))
        self.assertRedirects(
            duplicate_response, reverse("special_event_detail", args=(event.pk,))
        )
        submission.refresh_from_db()
        self.student.profile.refresh_from_db()
        teammate.profile.refresh_from_db()
        self.assertEqual(submission.status, SpecialEventSubmission.Status.APPROVED)
        self.assertEqual(submission.points_awarded, 17)
        for profile in (self.student.profile, teammate.profile):
            self.assertEqual(profile.points, 17)
            self.assertEqual(profile.coins, 17)
            self.assertEqual(profile.total_points, 17)

    def test_teacher_cannot_award_more_than_special_event_maximum(self):
        event = SpecialEvent.objects.create(
            teacher=self.teacher,
            title="Evento limitado",
            description="Entrega em grupo.",
            max_points=6,
        )
        submission = SpecialEventSubmission.objects.create(
            event=event,
            submitted_by=self.student,
        )
        submission.members.add(self.student)
        self.client.force_login(self.teacher)

        response = self.client.post(
            reverse("grade_special_event_submission", args=(submission.pk,)),
            {"action": "approve", "points_awarded": 7},
        )

        self.assertRedirects(response, reverse("special_event_detail", args=(event.pk,)))
        submission.refresh_from_db()
        self.student.profile.refresh_from_db()
        self.assertEqual(submission.status, SpecialEventSubmission.Status.PENDING)
        self.assertEqual(self.student.profile.points, 0)

    def test_other_teacher_cannot_grade_special_event_submission(self):
        event = SpecialEvent.objects.create(
            teacher=self.teacher,
            title="Evento privado",
            description="Entrega em grupo.",
        )
        submission = SpecialEventSubmission.objects.create(
            event=event,
            submitted_by=self.student,
        )
        submission.members.add(self.student)
        other_teacher = self.make_user("unrelatedteacher")
        other_teacher.profile.role = Profile.Role.TEACHER
        other_teacher.profile.save(update_fields=("role",))
        self.client.force_login(other_teacher)

        response = self.client.post(
            reverse("grade_special_event_submission", args=(submission.pk,)),
            {"action": "approve", "points_awarded": 10},
        )

        self.assertEqual(response.status_code, 404)
        submission.refresh_from_db()
        self.assertEqual(submission.status, SpecialEventSubmission.Status.PENDING)

    def test_rejecting_special_event_submission_does_not_award_points(self):
        event = SpecialEvent.objects.create(
            teacher=self.teacher,
            title="Evento reprovado",
            description="Entrega em grupo.",
        )
        teammate = self.make_user("rejectedteammate")
        submission = SpecialEventSubmission.objects.create(
            event=event,
            submitted_by=self.student,
        )
        submission.members.set((self.student, teammate))
        self.client.force_login(self.teacher)

        self.client.post(
            reverse("grade_special_event_submission", args=(submission.pk,)),
            {"action": "reject", "points_awarded": 10},
        )

        submission.refresh_from_db()
        self.student.profile.refresh_from_db()
        teammate.profile.refresh_from_db()
        self.assertEqual(submission.status, SpecialEventSubmission.Status.REJECTED)
        self.assertEqual(submission.points_awarded, 0)
        self.assertEqual(self.student.profile.points, 0)
        self.assertEqual(teammate.profile.points, 0)

    def test_student_outside_teachers_classes_cannot_open_or_submit_special_event(self):
        event = SpecialEvent.objects.create(
            teacher=self.teacher,
            title="Evento restrito",
            description="Apenas para as turmas do professor.",
        )
        outsider = self.make_user("outsider")
        self.client.force_login(outsider)

        self.assertEqual(
            self.client.get(reverse("special_event_detail", args=(event.pk,))).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("submit_special_event", args=(event.pk,)),
                {"answer": "Resposta", "members": ""},
            ).status_code,
            403,
        )
        self.assertFalse(SpecialEventSubmission.objects.filter(event=event).exists())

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
        self.assertEqual(self.student.profile.coins, 0)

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
        self.assertEqual(self.student.profile.coins, 0)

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
        self.assertEqual(self.student.profile.coins, 0)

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
        self.assertEqual(self.student.profile.coins, 8)
        self.assertEqual(self.student.profile.total_points, 8)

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
        self.assertEqual(self.student.profile.coins, 0)

    def test_student_can_cancel_pending_response_and_submit_again(self):
        submission = StudentSubmission.objects.create(
            activity=self.activity,
            student=self.student,
            answer="Resposta inicial",
        )
        self.client.force_login(self.student)

        cancel_response = self.client.post(
            reverse("cancel_submission", args=(submission.pk,))
        )

        self.assertRedirects(
            cancel_response,
            reverse("activity_detail", args=(self.activity.pk,)),
        )
        self.assertFalse(StudentSubmission.objects.filter(pk=submission.pk).exists())
        self.client.post(
            reverse("submit_activity", args=(self.activity.pk,)),
            {"answer": "Nova resposta"},
        )
        self.assertEqual(
            StudentSubmission.objects.get(
                activity=self.activity,
                student=self.student,
            ).answer,
            "Nova resposta",
        )

    def test_teacher_can_delete_rejected_response_and_allow_resubmission(self):
        submission = StudentSubmission.objects.create(
            activity=self.activity,
            student=self.student,
            answer="Resposta reprovada",
            status=StudentSubmission.Status.REJECTED,
        )
        self.client.force_login(self.teacher)

        response = self.client.post(
            reverse("cancel_submission", args=(submission.pk,))
        )

        self.assertRedirects(
            response,
            reverse("activity_detail", args=(self.activity.pk,)),
        )
        self.assertFalse(StudentSubmission.objects.filter(pk=submission.pk).exists())
        self.client.force_login(self.student)
        self.client.post(
            reverse("submit_activity", args=(self.activity.pk,)),
            {"answer": "Resposta refeita"},
        )
        self.assertEqual(
            StudentSubmission.objects.get(
                activity=self.activity,
                student=self.student,
            ).answer,
            "Resposta refeita",
        )

    def test_approved_response_cannot_be_cancelled(self):
        submission = StudentSubmission.objects.create(
            activity=self.activity,
            student=self.student,
            answer="Resposta aprovada",
            status=StudentSubmission.Status.APPROVED,
            points_awarded=5,
        )
        self.student.profile.points = 5
        self.student.profile.coins = 5
        self.student.profile.total_points = 5
        self.student.profile.save(
            update_fields=("points", "coins", "total_points")
        )
        self.client.force_login(self.teacher)

        response = self.client.post(
            reverse("cancel_submission", args=(submission.pk,)),
            follow=True,
        )

        self.assertContains(
            response,
            "Respostas aprovadas não podem ser canceladas porque os pontos já foram concedidos.",
        )
        self.assertTrue(StudentSubmission.objects.filter(pk=submission.pk).exists())
        self.student.profile.refresh_from_db()
        self.assertEqual(self.student.profile.points, 5)
        self.assertEqual(self.student.profile.coins, 5)
        self.assertEqual(self.student.profile.total_points, 5)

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
        self.student.profile.coins = 200
        self.student.profile.save(update_fields=("points", "coins"))
        self.client.force_login(self.student)
        url = reverse("purchase_pack")
        payload = {
            "pack_size": 1,
            "definition_id": forged_definition.pk,
            "color": "#000000",
            "rarity": "S+",
        }

        first_response = self.client.post(url, payload)
        second_response = self.client.post(url, payload)

        self.assertEqual(first_response.status_code, 302)
        self.assertEqual(second_response.status_code, 302)
        spins = Spin.objects.filter(student=self.student).select_related("card__definition")
        self.assertEqual(spins.count(), 2)
        self.assertTrue(all(spin.release is None for spin in spins))
        self.assertEqual(PackPurchase.objects.filter(student=self.student).count(), 2)
        self.assertTrue(all(spin.pack_purchase_id is not None for spin in spins))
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
        self.assertEqual(self.student.profile.coins, 200)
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
                self.client.post(
                    reverse("purchase_pack"),
                    {"pack_size": 1, "color": "#000000"},
                )
                cards = CardInstance.objects.filter(owner=self.student)
                self.assertEqual(cards.count(), 1)
                self.assertTrue(all(card.definition == definition for card in cards))
                self.assertTrue(all(card.color == expected_color for card in cards))
                Spin.objects.filter(card__in=cards).delete()
                cards.delete()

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

        response = self.client.post(reverse("purchase_pack"), {"pack_size": 1})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(Spin.objects.filter(student=outsider).count(), 1)
        self.assertTrue(PackPurchase.objects.filter(student=outsider, pack_size=1).exists())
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

        response = self.client.post(reverse("purchase_pack"), {"pack_size": 1})

        self.assertRedirects(response, reverse("collection"))
        self.assertFalse(Spin.objects.exists())
        self.assertEqual(CardInstance.objects.filter(owner=self.student).count(), 0)

    def test_collection_purchases_and_claims_all_supported_pack_sizes(self):
        CardDefinition.objects.create(
            created_by=self.teacher,
            name="Carta do pacote",
            description="Carta disponível na loja.",
            rarity=CardDefinition.Rarity.C,
        )
        self.client.force_login(self.student)
        for pack_size, price in ((1, 1), (5, 3), (10, 8), (12, 6)):
            with self.subTest(pack_size=pack_size):
                self.student.profile.points = price
                self.student.profile.save(update_fields=("points",))
                response = self.client.post(
                    reverse("purchase_pack"),
                    {"pack_size": pack_size},
                )
                pack = PackPurchase.objects.latest("pk")
                self.assertEqual(pack.pack_size, pack_size)
                self.assertEqual(pack.points_spent, price)
                self.assertEqual(pack.spins.count(), pack_size)
                self.assertRedirects(
                    response,
                    f"{reverse('collection')}?opened_pack={pack.pk}",
                )
                self.student.profile.refresh_from_db()
                self.assertEqual(self.student.profile.points, 0)

                reveal = self.client.get(response.url)
                self.assertEqual(reveal.status_code, 200)
                self.assertEqual(reveal.context["opened_pack"].spins.count(), pack_size)
                self.assertEqual(
                    self.client.post(reverse("finish_pack", args=(pack.pk,))).status_code,
                    302,
                )
                pack.refresh_from_db()
                self.assertEqual(pack.status, PackPurchase.Status.CLAIMED)
                self.assertEqual(
                    pack.spins.filter(status=Spin.Status.CLAIMED).count(),
                    pack_size,
                )

    def test_rare_pack_costs_ten_points_and_only_draws_eligible_rarities(self):
        for rarity in (
            CardDefinition.Rarity.C,
            CardDefinition.Rarity.B,
            CardDefinition.Rarity.A,
            CardDefinition.Rarity.S,
            CardDefinition.Rarity.S_PLUS,
        ):
            CardDefinition.objects.create(
                created_by=self.teacher,
                name=f"Carta {rarity}",
                description="Carta para o pacote raro.",
                rarity=rarity,
            )
        self.student.profile.points = 20
        self.student.profile.save(update_fields=("points",))
        self.client.force_login(self.student)

        response = self.client.post(
            reverse("purchase_pack"),
            {"pack_size": 5, "pack_type": "rare"},
        )

        pack = PackPurchase.objects.get(student=self.student, pack_type="rare")
        rarities = set(
            Spin.objects.filter(pack_purchase=pack).values_list(
                "card__definition__rarity", flat=True
            )
        )
        self.assertEqual(pack.pack_size, 5)
        self.assertEqual(pack.points_spent, 20)
        self.assertEqual(pack.spins.count(), 5)
        self.assertLessEqual(rarities, {"A", "S", "S+"})
        self.student.profile.refresh_from_db()
        self.assertEqual(self.student.profile.points, 0)
        self.assertRedirects(
            response,
            f"{reverse('collection')}?opened_pack={pack.pk}",
        )

    def test_collection_offers_pack_purchases_and_card_sales(self):
        definition = CardDefinition.objects.create(
            created_by=self.teacher,
            name="Carta do aluno",
            description="Na coleção.",
            rarity=CardDefinition.Rarity.C,
        )
        CardInstance.objects.create(
            definition=definition,
            owner=self.student,
            color="#4f9d69",
        )
        self.client.force_login(self.student)

        collection_response = self.client.get(reverse("collection"))
        shop_response = self.client.get(reverse("shop"))

        self.assertContains(collection_response, "Carta do aluno")
        self.assertContains(collection_response, ">10</strong> moedas")
        self.assertContains(collection_response, ">Vender</button>")
        self.assertContains(collection_response, ">Dar carta de presente</button>")
        self.assertContains(collection_response, "sell-card-modal")
        self.assertContains(collection_response, "Pacote de 1 carta")
        self.assertContains(collection_response, "Pacote com 5 cartas")
        self.assertContains(collection_response, "Pacote com 12 cartas")
        self.assertContains(collection_response, "Pacote Raro")
        self.assertContains(collection_response, "5 cartas · 20 pontos")
        self.assertNotContains(collection_response, "Vender cartas")
        self.assertNotContains(shop_response, "Vender por")
        self.assertNotContains(shop_response, "1 carta")
        self.assertContains(shop_response, "Itens disponíveis")

    def test_collection_sorts_by_rarity_and_keeps_duplicate_cards_together(self):
        definitions = [
            CardDefinition.objects.create(
                created_by=self.teacher,
                name=name,
                description="Ordenação da coleção.",
                rarity=rarity,
            )
            for name, rarity in (
                ("Carta comum", CardDefinition.Rarity.C),
                ("Carta rara", CardDefinition.S_PLUS),
                ("Carta incomum", CardDefinition.A),
            )
        ]
        CardInstance.objects.create(
            definition=definitions[0], owner=self.student, color="#4f9d69"
        )
        CardInstance.objects.create(
            definition=definitions[2], owner=self.student, color="#9b59b6"
        )
        CardInstance.objects.create(
            definition=definitions[0], owner=self.student, color="#4f9d69"
        )
        CardInstance.objects.create(
            definition=definitions[1], owner=self.student, color="#d34b9b"
        )
        self.client.force_login(self.student)

        response = self.client.get(reverse("collection"))

        self.assertEqual(
            list(
                response.context["inventory"].values_list(
                    "definition__name", flat=True
                )
            ),
            ["Carta rara", "Carta incomum", "Carta comum", "Carta comum"],
        )

    def test_student_can_sell_a_card_once_for_its_rarity_value(self):
        definition = CardDefinition.objects.create(
            created_by=self.teacher,
            name="Carta classe A",
            description="Vale cinquenta moedas.",
            rarity=CardDefinition.Rarity.A,
        )
        card = CardInstance.objects.create(
            definition=definition,
            owner=self.student,
            color="#8655c8",
        )
        self.client.force_login(self.student)

        first_response = self.client.post(reverse("sell_card", args=(card.pk,)))
        second_response = self.client.post(reverse("sell_card", args=(card.pk,)))

        self.assertRedirects(first_response, reverse("collection"))
        self.assertRedirects(second_response, reverse("collection"))
        card.refresh_from_db()
        self.student.profile.refresh_from_db()
        self.assertTrue(card.is_sold)
        self.assertEqual(self.student.profile.coins, 50)
        self.assertFalse(
            CardInstance.objects.filter(
                pk=card.pk,
                owner=self.student,
                is_sold=False,
            ).exists()
        )

    def test_student_can_confirm_sale_of_all_available_cards(self):
        definitions = [
            CardDefinition.objects.create(
                created_by=self.teacher,
                name=f"Carta {rarity}",
                description="Venda em lote.",
                rarity=rarity,
            )
            for rarity in (CardDefinition.Rarity.C, CardDefinition.Rarity.A)
        ]
        cards = [
            CardInstance.objects.create(
                definition=definition,
                owner=self.student,
                color="#4f9d69",
            )
            for definition in definitions
        ]
        classmate = self.make_user("bulkclassmate")
        reserved_card = CardInstance.objects.create(
            definition=definitions[0],
            owner=self.student,
            color="#4f9d69",
        )
        requested_card = CardInstance.objects.create(
            definition=definitions[0],
            owner=classmate,
            color="#4f9d69",
        )
        TradingOffer.objects.create(
            sender=self.student,
            recipient=classmate,
            offered_card=reserved_card,
            requested_card=requested_card,
        )
        self.client.force_login(self.student)

        collection_response = self.client.get(reverse("collection"))
        response = self.client.post(reverse("sell_all_cards"))

        self.assertContains(collection_response, "Vender tudo")
        self.assertContains(collection_response, "Vender tudo · 60 moedas")
        self.assertContains(collection_response, "2 cartas disponíveis")
        self.assertContains(collection_response, "por 60 moedas no total")
        self.assertRedirects(response, reverse("collection"))
        self.student.profile.refresh_from_db()
        self.assertEqual(self.student.profile.coins, 60)
        for card in cards:
            card.refresh_from_db()
            self.assertTrue(card.is_sold)
        reserved_card.refresh_from_db()
        self.assertFalse(reserved_card.is_sold)

    def test_student_can_sell_multiple_selected_cards_for_their_total_value(self):
        definitions = [
            CardDefinition.objects.create(
                created_by=self.teacher,
                name=f"Carta {rarity}",
                description="Venda selecionada.",
                rarity=rarity,
            )
            for rarity in (CardDefinition.Rarity.C, CardDefinition.Rarity.A)
        ]
        selected_cards = [
            CardInstance.objects.create(
                definition=definition,
                owner=self.student,
                color="#4f9d69",
            )
            for definition in definitions
        ]
        unselected_card = CardInstance.objects.create(
            definition=definitions[0],
            owner=self.student,
            color="#4f9d69",
        )
        self.client.force_login(self.student)

        response = self.client.post(
            reverse("sell_selected_cards"),
            {"card_ids": [str(card.pk) for card in selected_cards]},
        )

        self.assertRedirects(response, reverse("collection"))
        self.student.profile.refresh_from_db()
        self.assertEqual(self.student.profile.coins, 60)
        for card in selected_cards:
            card.refresh_from_db()
            self.assertTrue(card.is_sold)
        unselected_card.refresh_from_db()
        self.assertFalse(unselected_card.is_sold)

    def test_selected_sale_rejects_reserved_card_without_selling_any_selection(self):
        definition = CardDefinition.objects.create(
            created_by=self.teacher,
            name="Carta reservada",
            description="Não pode ser vendida em uma troca pendente.",
            rarity=CardDefinition.Rarity.C,
        )
        available_card = CardInstance.objects.create(
            definition=definition,
            owner=self.student,
            color="#4f9d69",
        )
        reserved_card = CardInstance.objects.create(
            definition=definition,
            owner=self.student,
            color="#4f9d69",
        )
        classmate = self.make_user("reserved_sale_classmate")
        requested_card = CardInstance.objects.create(
            definition=definition,
            owner=classmate,
            color="#4f9d69",
        )
        TradingOffer.objects.create(
            sender=self.student,
            recipient=classmate,
            offered_card=reserved_card,
            requested_card=requested_card,
        )
        self.client.force_login(self.student)

        response = self.client.post(
            reverse("sell_selected_cards"),
            {"card_ids": [str(available_card.pk), str(reserved_card.pk)]},
            follow=True,
        )

        self.assertContains(
            response,
            "Uma ou mais cartas selecionadas não estão disponíveis para venda.",
        )
        for card in (available_card, reserved_card):
            card.refresh_from_db()
            self.assertFalse(card.is_sold)
        self.student.profile.refresh_from_db()
        self.assertEqual(self.student.profile.coins, 0)

    def test_teacher_can_toggle_shop_item_purchases(self):
        item = ShopItem.objects.create(
            name="Bombom de teste",
            description="Um brinde.",
            price=100,
            stock=3,
            created_by=self.teacher,
        )
        self.student.profile.coins = 100
        self.student.profile.save(update_fields=("coins",))
        self.client.force_login(self.student)

        response = self.client.post(reverse("buy_shop_item", args=(item.pk,)))

        self.assertRedirects(response, reverse("shop"))
        self.assertFalse(ShopItemPurchase.objects.filter(student=self.student, item=item).exists())
        self.assertContains(self.client.get(reverse("shop")), "Compras desativadas")
        item.refresh_from_db()
        self.assertEqual(item.stock, 3)
        self.student.profile.refresh_from_db()
        self.assertEqual(self.student.profile.coins, 100)

        self.client.force_login(self.teacher)
        toggle_response = self.client.post(reverse("toggle_shop_purchases"))
        self.assertRedirects(toggle_response, reverse("teacher_shop"))
        self.assertContains(self.client.get(reverse("teacher_shop")), "Desativar compras")

        self.client.force_login(self.student)
        purchase_response = self.client.post(reverse("buy_shop_item", args=(item.pk,)))
        self.assertRedirects(purchase_response, reverse("shop"))
        self.assertTrue(
            ShopItemPurchase.objects.filter(student=self.student, item=item).exists()
        )
        item.refresh_from_db()
        self.assertEqual(item.stock, 2)
        self.student.profile.refresh_from_db()
        self.assertEqual(self.student.profile.coins, 0)

        self.client.force_login(self.teacher)
        self.client.post(reverse("toggle_shop_purchases"))
        self.client.force_login(self.student)
        self.client.post(reverse("buy_shop_item", args=(item.pk,)))
        self.assertEqual(
            ShopItemPurchase.objects.filter(student=self.student, item=item).count(),
            1,
        )

    def test_student_cannot_sell_a_card_reserved_for_a_pending_trade(self):
        classmate = self.make_user("reservedclassmate")
        Enrollment.objects.create(classroom=self.classroom, student=classmate)
        definition = CardDefinition.objects.create(
            created_by=self.teacher,
            name="Carta reservada",
            description="Está em uma troca.",
            rarity=CardDefinition.Rarity.B,
        )
        offered = CardInstance.objects.create(
            definition=definition, owner=self.student, color="#3787c5"
        )
        requested = CardInstance.objects.create(
            definition=definition, owner=classmate, color="#3787c5"
        )
        TradingOffer.objects.create(
            sender=self.student,
            recipient=classmate,
            offered_card=offered,
            requested_card=requested,
        )
        self.client.force_login(self.student)

        response = self.client.post(reverse("sell_card", args=(offered.pk,)))

        self.assertRedirects(response, reverse("collection"))
        offered.refresh_from_db()
        self.student.profile.refresh_from_db()
        self.assertFalse(offered.is_sold)
        self.assertEqual(self.student.profile.coins, 0)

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
