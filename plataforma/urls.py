from django.contrib.auth import views as auth_views
from django.urls import path
from django.views.generic import RedirectView

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("ranking/", views.ranking, name="ranking"),
    path("cartas-disponiveis/", views.available_cards, name="available_cards"),
    path("conta/cadastrar/", views.signup, name="signup"),
    path("conta/perfil/", views.edit_profile, name="edit_profile"),
    path(
        "conta/entrar/",
        auth_views.LoginView.as_view(template_name="plataforma/login.html"),
        name="login",
    ),
    path("conta/sair/", auth_views.LogoutView.as_view(), name="logout"),
    path("turmas/criar/", views.create_classroom, name="create_classroom"),
    path("turmas/entrar/", views.join_classroom, name="join_classroom"),
    path(
        "turmas/<int:classroom_id>/alunos/<int:student_id>/colecao/",
        views.student_classroom_collection,
        name="student_classroom_collection",
    ),
    path("turmas/<int:classroom_id>/", views.classroom_detail, name="classroom_detail"),
    path(
        "turmas/<int:classroom_id>/atividades/criar/",
        views.create_activity,
        name="create_activity",
    ),
    path("atividades/<int:activity_id>/", views.activity_detail, name="activity_detail"),
    path(
        "atividades/<int:activity_id>/enviar/",
        views.submit_activity,
        name="submit_activity",
    ),
    path(
        "respostas/<int:submission_id>/arquivo/",
        views.submission_attachment,
        name="submission_attachment",
    ),
    path(
        "respostas/<int:submission_id>/corrigir/",
        views.grade_submission,
        name="grade_submission",
    ),
    path("colecao/abrir-pacote/", views.spin, name="spin"),
    path(
        "colecao/abertura/<int:spin_id>/finalizar/",
        views.finish_spin,
        name="finish_spin",
    ),
    path(
        "colecao/abertura/<int:spin_id>/abandonar/",
        views.abandon_spin,
        name="abandon_spin",
    ),
    path("cartas/criar/", views.create_card, name="create_card"),
    path("colecao/", views.collection, name="collection"),
    path("colecao/presentear/", views.send_gift, name="send_gift"),
    path(
        "colecao/buscar-destinatarios/",
        views.search_gift_recipients,
        name="search_gift_recipients",
    ),
    path(
        "trocas/",
        RedirectView.as_view(pattern_name="collection", permanent=True),
        name="trade_room",
    ),
]
