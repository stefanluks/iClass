"""HTTP control plane and session-bound tickets for Battle Royale."""

import hashlib
import mimetypes
import secrets
from datetime import timedelta
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.gzip import gzip_page
from django.views.decorators.http import require_GET, require_POST

from . import battle_royale as game
from .models import BattleRoyalePlayer, BattleRoyaleTicket
from .services import WorkflowError

TICKET_AGE = 30
TICKET_SALT = "iclass.battle-royale.websocket"
EXPORT_DIR = settings.BASE_DIR / "games" / "battle-royale" / "godot" / "export" / "web"


def student_only(view):
    @wraps(view)
    def guarded(request, *args, **kwargs):
        if not game.authorized(request.user):
            if request.user.is_authenticated:
                raise PermissionDenied
            return redirect_to_login(request.get_full_path())
        return view(request, *args, **kwargs)
    return guarded


@require_GET
@student_only
@never_cache
def lobby(request):
    game.maintain()
    player = BattleRoyalePlayer.objects.filter(student=request.user).select_related("match")
    current = player.filter(match__active=True).first()
    if current is None and "novo" not in request.GET:
        current = player.order_by("-match_id").first()
    return render(request, "plataforma/battle_royale.html", {
        "player": current,
        "cards": game.available_cards(request.user.pk).select_related("definition"),
        "minimum": game.minimum_players(),
        "export_ready": (EXPORT_DIR / "index.html").is_file(),
    })


@require_POST
@student_only
def join(request):
    if not (EXPORT_DIR / "index.html").is_file():
        raise Http404
    try:
        card_id = int(request.POST.get("card", ""))
        if not 0 < card_id <= 2**63 - 1:
            raise ValueError
        game.join(request.user.pk, card_id)
    except (ValueError, WorkflowError) as error:
        messages.error(request, str(error) if isinstance(error, WorkflowError) else "Selecione uma carta válida.")
        return redirect(reverse("battle_royale") + "?novo=1")
    return redirect("battle_royale")


@require_POST
@student_only
def leave(request, match_id):
    try:
        game.leave(request.user.pk, match_id)
    except WorkflowError as error:
        messages.error(request, str(error))
    return redirect(reverse("battle_royale") + "?novo=1")


def digest(nonce):
    return hashlib.sha256(nonce.encode()).hexdigest()


@require_POST
@student_only
@never_cache
def ticket(request, match_id):
    if not BattleRoyalePlayer.objects.filter(match_id=match_id, student=request.user).exists():
        raise PermissionDenied
    nonce = secrets.token_urlsafe(32)
    now = timezone.now()
    BattleRoyaleTicket.objects.filter(expires_at__lte=now).delete()
    BattleRoyaleTicket.objects.create(digest=digest(nonce), expires_at=now + timedelta(seconds=TICKET_AGE))
    return JsonResponse({"ticket": signing.dumps({
        "nonce": nonce, "student": request.user.pk, "match": match_id,
        "session": digest(request.session.session_key),
        "origin": request.build_absolute_uri("/").rstrip("/"),
    }, salt=TICKET_SALT)})


@require_GET
@student_only
@xframe_options_sameorigin
@gzip_page
def export(request, filename):
    if filename not in {
        "index.html", "index.js", "index.wasm", "index.pck", "index.png",
        "index.audio.worklet.js", "index.audio.position.worklet.js",
    }:
        raise Http404
    path = EXPORT_DIR / filename
    if not path.is_file():
        raise Http404
    content_type = {"wasm": "application/wasm", "pck": "application/octet-stream"}.get(
        path.suffix[1:], mimetypes.guess_type(path)[0],
    )
    response = FileResponse(path.open("rb"), content_type=content_type)
    response["Cache-Control"] = "private, no-cache"
    return response
