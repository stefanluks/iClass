from django.contrib.auth import views as auth_views
from django.urls import path
from django.views.generic import RedirectView

from . import battle_royale_views, views

urlpatterns = [
    path("battle-royale/", battle_royale_views.lobby, name="battle_royale"),
    path("battle-royale/entrar/", battle_royale_views.join, name="battle_royale_join"),
    path(
        "battle-royale/<int:match_id>/sair/", battle_royale_views.leave, name="battle_royale_leave",
    ),
    path(
        "battle-royale/<int:match_id>/ticket/", battle_royale_views.ticket, name="battle_royale_ticket",
    ),
    path(
        "battle-royale/web/<str:filename>", battle_royale_views.export, name="battle_royale_export",
    ),
    path("", views.home, name="home"),
    path("ranking/", views.ranking, name="ranking"),
    path(
        "ranking/alunos/<int:student_id>/colecao/",
        views.ranking_student_collection,
        name="ranking_student_collection",
    ),
    path("cartas-disponiveis/", views.available_cards, name="available_cards"),
    path("loja/", views.shop, name="shop"),
    path("loja/comprar/<int:item_id>/", views.buy_shop_item, name="buy_shop_item"),
    path("loja/gerenciar/", views.teacher_shop, name="teacher_shop"),
    path("loja/itens/<int:item_id>/editar/", views.edit_shop_item, name="edit_shop_item"),
    path("loja/itens/<int:item_id>/remover/", views.remove_shop_item, name="remove_shop_item"),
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
    path(
        "eventos/criar/",
        views.create_special_event,
        name="create_special_event",
    ),
    path(
        "eventos/gerenciar/",
        views.manage_special_events,
        name="manage_special_events",
    ),
    path(
        "eventos/<int:event_id>/alternar/",
        views.toggle_special_event,
        name="toggle_special_event",
    ),
    path(
        "eventos/<int:event_id>/",
        views.special_event_detail,
        name="special_event_detail",
    ),
    path("eventos/<int:event_id>/jogar/", views.crystal_game_lobby, name="crystal_game_lobby"),
    path("eventos/<int:event_id>/jogar/carta/", views.crystal_game_choose_card, name="crystal_game_choose_card"),
    path("eventos/<int:event_id>/jogar/entrar/", views.crystal_game_join, name="crystal_game_join"),
    path("eventos/<int:event_id>/jogar/iniciar/", views.crystal_game_start, name="crystal_game_start"),
    path("eventos/<int:event_id>/jogar/tempo/", views.crystal_game_duration, name="crystal_game_duration"),
    path("eventos/<int:event_id>/kahoot/", views.kahoot_lobby, name="kahoot_lobby"),
    path("eventos/<int:event_id>/kahoot/entrar/", views.kahoot_join, name="kahoot_join"),
    path("eventos/<int:event_id>/kahoot/perguntas/", views.kahoot_add_question, name="kahoot_add_question"),
    path("eventos/<int:event_id>/kahoot/iniciar/", views.kahoot_start, name="kahoot_start"),
    path("eventos/<int:event_id>/kahoot/proxima/", views.kahoot_next, name="kahoot_next"),
    path(
        "eventos/<int:event_id>/enviar/",
        views.submit_special_event,
        name="submit_special_event",
    ),
    path(
        "eventos/respostas/<int:submission_id>/corrigir/",
        views.grade_special_event_submission,
        name="grade_special_event_submission",
    ),
    path(
        "eventos/buscar-integrantes/",
        views.search_special_event_members,
        name="search_special_event_members",
    ),
    path(
        "eventos/respostas/<int:submission_id>/arquivo/",
        views.special_event_submission_attachment,
        name="special_event_submission_attachment",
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
    path(
        "respostas/<int:submission_id>/cancelar/",
        views.cancel_submission,
        name="cancel_submission",
    ),
    path("colecao/comprar-pacote/", views.purchase_pack, name="purchase_pack"),
    path(
        "colecao/abertura/<int:pack_id>/finalizar/",
        views.finish_pack,
        name="finish_pack",
    ),
    path(
        "colecao/abertura/<int:pack_id>/abandonar/",
        views.abandon_pack,
        name="abandon_pack",
    ),
    path("colecao/vender/<int:card_id>/", views.sell_card, name="sell_card"),
    path(
        "colecao/vender-selecionadas/",
        views.sell_selected_cards,
        name="sell_selected_cards",
    ),
    path("colecao/vender-tudo/", views.sell_all_cards, name="sell_all_cards"),
    path("cartas/criar/", views.create_card, name="create_card"),
    path("cartas/pacotes/criar/", views.create_card_pack, name="create_card_pack"),
    path("loja/itens/criar/", views.create_shop_item, name="create_shop_item"),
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
