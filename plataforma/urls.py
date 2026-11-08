from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("ranking/", views.ranking, name="ranking"),
    path("conta/cadastrar/", views.signup, name="signup"),
    path(
        "conta/entrar/",
        auth_views.LoginView.as_view(template_name="plataforma/login.html"),
        name="login",
    ),
    path("conta/sair/", auth_views.LogoutView.as_view(), name="logout"),
    path("turmas/criar/", views.create_classroom, name="create_classroom"),
    path("turmas/entrar/", views.join_classroom, name="join_classroom"),
    path("turmas/<int:classroom_id>/", views.classroom_detail, name="classroom_detail"),
    path(
        "turmas/<int:classroom_id>/atividades/criar/",
        views.create_activity,
        name="create_activity",
    ),
    path(
        "turmas/<int:classroom_id>/giro/liberar/",
        views.release_spin,
        name="release_spin",
    ),
    path("atividades/<int:activity_id>/", views.activity_detail, name="activity_detail"),
    path(
        "atividades/<int:activity_id>/enviar/",
        views.submit_activity,
        name="submit_activity",
    ),
    path(
        "respostas/<int:submission_id>/corrigir/",
        views.grade_submission,
        name="grade_submission",
    ),
    path("giro/<int:release_id>/", views.spin, name="spin"),
    path("cartas/criar/", views.create_card, name="create_card"),
    path("trocas/", views.trade_room, name="trade_room"),
    path("trocas/criar/", views.create_trade, name="create_trade"),
    path(
        "trocas/<int:offer_id>/<str:action>/",
        views.respond_to_trade,
        name="respond_to_trade",
    ),
]
