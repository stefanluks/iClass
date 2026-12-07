import warnings
import zipfile
from pathlib import Path

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.db.models import Q

from PIL import Image, UnidentifiedImageError

from .models import (
    Activity,
    CardDefinition,
    CardInstance,
    CardPack,
    Classroom,
    CRYSTAL_HUNTERS_V2,
    Profile,
    ShopItem,
    SpecialEvent,
    Spin,
    StudentSubmission,
    TradingOffer,
)

User = get_user_model()
MAX_SUBMISSION_FILE_SIZE = 200 * 1024 * 1024
MAX_VIDEO_SUBMISSION_FILE_SIZE = 500 * 1024 * 1024
MAX_CATALOG_IMAGE_SIZE = 8 * 1024 * 1024
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
DOCUMENT_EXTENSIONS = {".pdf", ".docx"}
VIDEO_TYPES = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".ogg": "video/ogg",
}


def validate_catalog_image(upload):
    if upload is None:
        return upload
    if upload.size > MAX_CATALOG_IMAGE_SIZE:
        raise forms.ValidationError("A imagem deve ter no máximo 8 MB.")

    extension = Path(upload.name).suffix.lower()
    if extension not in IMAGE_EXTENSIONS:
        raise forms.ValidationError("Envie uma imagem JPG, PNG ou WEBP.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(upload)
            allowed_extensions = {
                "JPEG": {".jpg", ".jpeg"},
                "PNG": {".png"},
                "WEBP": {".webp"},
            }
            if extension not in allowed_extensions.get(image.format, set()):
                raise forms.ValidationError("O conteúdo enviado não é uma imagem permitida.")
            image.verify()
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        UnidentifiedImageError,
        OSError,
    ) as error:
        raise forms.ValidationError("A imagem está inválida ou não pôde ser lida.") from error
    finally:
        upload.seek(0)
    return upload


class StudentRegistrationForm(UserCreationForm):
    email = forms.EmailField(required=True, label="E-mail")

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email")
        labels = {"username": "Nome de usuário"}


class ProfileEditForm(forms.Form):
    username = forms.CharField(
        max_length=User._meta.get_field("username").max_length,
        validators=User._meta.get_field("username").validators,
        label="Nome de usuário",
    )
    email = forms.EmailField(label="E-mail")
    avatar = forms.ChoiceField(
        choices=Profile.AVATAR_CHOICES,
        widget=forms.RadioSelect,
        label="Ícone de perfil",
    )
    avatar_image = forms.ImageField(
        required=False,
        label="Enviar uma imagem",
        help_text="JPG, PNG ou WEBP; até 8 MB.",
        widget=forms.ClearableFileInput(
            attrs={
                "accept": ".jpg,.jpeg,.png,.webp",
                "class": "avatar-upload-input",
            }
        ),
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["username"].initial = user.username
        self.fields["email"].initial = user.email
        self.fields["avatar"].initial = user.profile.avatar

    def clean_avatar_image(self):
        return validate_catalog_image(self.cleaned_data.get("avatar_image"))

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("avatar_image"):
            cleaned_data["avatar"] = "custom"
        elif (
            cleaned_data.get("avatar") == "custom"
            and not self.user.profile.custom_avatar
        ):
            self.add_error("avatar", "Envie uma imagem para usar como ícone de perfil.")
        return cleaned_data

    def clean_username(self):
        username = self.cleaned_data["username"]
        if User.objects.filter(username=username).exclude(pk=self.user.pk).exists():
            raise forms.ValidationError("Este nome de usuário já está em uso.")
        return username


class ClassroomForm(forms.ModelForm):
    class Meta:
        model = Classroom
        fields = ("name", "description")
        labels = {"name": "Nome da turma", "description": "Descrição"}
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


class ActivityForm(forms.ModelForm):
    class Meta:
        model = Activity
        fields = ("title", "description", "max_points", "answer_type")
        labels = {
            "title": "Título",
            "description": "Instruções",
            "max_points": "Pontuação do evento (0 = sem pontos)",
            "answer_type": "Tipo de resposta",
        }
        widgets = {
            "description": forms.Textarea(attrs={"rows": 5}),
            "max_points": forms.NumberInput(attrs={"min": 1, "max": 1000}),
        }

    def clean_max_points(self):
        points = self.cleaned_data["max_points"]
        if not 1 <= points <= 1000:
            raise forms.ValidationError("A pontuação máxima deve ficar entre 1 e 1000.")
        return points


class SpecialEventForm(forms.ModelForm):
    game_type = forms.ChoiceField(
        label="Tipo de evento",
        choices=(("", "Evento de entrega"), ("crystal_rush", "Minigame: Caça aos cristais")),
        required=False,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["game_type"].choices = (
            ("", "Evento de entrega"),
            ("crystal_rush", "Minigame: Caça aos cristais"),
            (CRYSTAL_HUNTERS_V2, "Minigame: Caçadores de cristais v2"),
            ("board_party", "Minigame: Placa Party (carta A)"),
            ("kahoot_live", "Quiz ao vivo"),
            ("pico_park", "Minigame cooperativo: Pico Park (carta A)"),
        )
        self.fields["entry_card_rarity"].label = "Carta para entrar no minigame"
        self.fields["entry_card_rarity"].help_text = (
            "Escolha a raridade exigida ou Sem carta."
        )

    class Meta:
        model = SpecialEvent
        fields = ("title", "description", "max_points", "game_type", "entry_card_rarity")
        labels = {
            "title": "Título",
            "description": "Descrição",
            "max_points": "Pontuacao do evento (0 = sem pontos)",
            "game_type": "Tipo de evento",
            "entry_card_rarity": "Carta para entrar no minigame",
        }
        widgets = {
            "description": forms.Textarea(attrs={"rows": 5}),
            "max_points": forms.NumberInput(attrs={"min": 0, "max": 1000}),
        }

    def clean_max_points(self):
        points = self.cleaned_data["max_points"]
        if not 0 <= points <= 1000:
            raise forms.ValidationError("A pontuacao deve ficar entre 0 e 1000.")
        return points


def special_event_member_queryset(user):
    return (
        User.objects.filter(
            profile__role=Profile.Role.STUDENT,
            enrollments__classroom__is_active=True,
            is_active=True,
            is_staff=False,
        )
        .exclude(pk=user.pk)
        .order_by("username")
        .distinct()
    )


class SpecialEventSubmissionForm(forms.Form):
    attachment = forms.FileField(
        label="Documento do grupo",
        widget=forms.ClearableFileInput(attrs={"accept": ".pdf,.docx"}),
    )
    members = forms.ModelMultipleChoiceField(
        queryset=User.objects.none(),
        required=True,
        label="Integrantes do grupo",
        help_text="Selecione ao menos um colega. Você será incluído automaticamente e os demais podem ser de qualquer turma.",
        widget=forms.SelectMultiple(attrs={"size": 8}),
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["members"].queryset = special_event_member_queryset(user)

    def clean_attachment(self):
        attachment = self.cleaned_data["attachment"]
        if attachment.size > MAX_SUBMISSION_FILE_SIZE:
            raise forms.ValidationError("O arquivo deve ter no máximo 200 MB.")
        return validate_document_attachment(attachment)


class SubmissionForm(forms.ModelForm):
    answer = forms.CharField(
        required=False,
        max_length=5000,
        label="Sua resposta",
        widget=forms.Textarea(attrs={"rows": 7, "maxlength": 5000}),
    )
    attachment = forms.FileField(required=False, label="Arquivo da resposta")
    video_file = forms.FileField(required=False, label="Vídeo da resposta")

    class Meta:
        model = StudentSubmission
        fields = ("answer", "attachment")

    def __init__(self, *args, activity, **kwargs):
        super().__init__(*args, **kwargs)
        self.activity = activity
        if activity.answer_type == Activity.AnswerType.TEXT:
            self.fields["answer"].required = True
            self.fields.pop("attachment")
            self.fields.pop("video_file")
        else:
            self.fields.pop("answer")
            if activity.answer_type == Activity.AnswerType.VIDEO:
                self.fields.pop("attachment")
                self.fields["video_file"].required = True
                self.fields["video_file"].widget.attrs["accept"] = ".mp4,.mov,.webm,.ogg"
            else:
                self.fields.pop("video_file")
                self.fields["attachment"].required = True
                extensions = (
                    ".jpg,.jpeg,.png,.webp"
                    if activity.answer_type == Activity.AnswerType.IMAGE
                    else ".pdf,.docx"
                )
                self.fields["attachment"].widget.attrs["accept"] = extensions

    def clean_video_file(self):
        video = self.cleaned_data.get("video_file")
        if video is None:
            return video
        if video.size > MAX_VIDEO_SUBMISSION_FILE_SIZE:
            raise forms.ValidationError("O vídeo deve ter no máximo 500 MB.")

        extension = Path(video.name).suffix.lower()
        if extension not in VIDEO_TYPES:
            raise forms.ValidationError("Envie um vídeo MP4, MOV, WEBM ou OGG.")
        signatures = {".webm": b"\x1aE\xdf\xa3", ".ogg": b"OggS"}
        if extension in signatures:
            valid_video = video.read(4).startswith(signatures[extension])
        else:
            valid_video = b"ftyp" in video.read(64)
        video.seek(0)
        if not valid_video:
            raise forms.ValidationError("O arquivo enviado não parece ser um vídeo válido.")
        return video

    def clean_attachment(self):
        attachment = self.cleaned_data.get("attachment")
        if attachment is None:
            return attachment
        if attachment.size > MAX_SUBMISSION_FILE_SIZE:
            raise forms.ValidationError("O arquivo deve ter no máximo 200 MB.")

        extension = Path(attachment.name).suffix.lower()
        if self.activity.answer_type == Activity.AnswerType.IMAGE:
            if extension not in IMAGE_EXTENSIONS:
                raise forms.ValidationError("Envie uma imagem JPG, PNG ou WEBP.")
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error", Image.DecompressionBombWarning)
                    image = Image.open(attachment)
                    allowed_extensions = {
                        "JPEG": {".jpg", ".jpeg"},
                        "PNG": {".png"},
                        "WEBP": {".webp"},
                    }
                    if extension not in allowed_extensions.get(image.format, set()):
                        raise forms.ValidationError("O conteúdo enviado não é uma imagem permitida.")
                    image.verify()
            except (
                Image.DecompressionBombError,
                Image.DecompressionBombWarning,
                UnidentifiedImageError,
                OSError,
            ) as error:
                raise forms.ValidationError("A imagem está inválida ou não pôde ser lida.") from error
            finally:
                attachment.seek(0)
        elif self.activity.answer_type == Activity.AnswerType.DOCUMENT:
            return validate_document_attachment(attachment)
        return attachment


def validate_document_attachment(attachment):
    extension = Path(attachment.name).suffix.lower()
    try:
        if extension == ".pdf":
            if not attachment.read(5).startswith(b"%PDF-"):
                raise forms.ValidationError("O arquivo não parece ser um PDF válido.")
        elif extension == ".docx":
            try:
                with zipfile.ZipFile(attachment) as document:
                    entries = document.infolist()
                    if (
                        len(entries) > 2000
                        or sum(entry.file_size for entry in entries) > 100 * 1024 * 1024
                        or "[Content_Types].xml" not in document.namelist()
                        or "word/document.xml" not in document.namelist()
                    ):
                        raise forms.ValidationError("O arquivo DOCX é inválido.")
                    if document.testzip() is not None:
                        raise forms.ValidationError("O arquivo DOCX está corrompido.")
            except (zipfile.BadZipFile, OSError, RuntimeError) as error:
                raise forms.ValidationError("O arquivo não parece ser um DOCX válido.") from error
        else:
            raise forms.ValidationError("Envie um documento PDF ou DOCX.")
    finally:
        attachment.seek(0)
    return attachment


class GradeForm(forms.Form):
    action = forms.ChoiceField(
        choices=(("approve", "Aprovar"), ("reject", "Rejeitar")),
        widget=forms.HiddenInput,
    )
    points_awarded = forms.IntegerField(
        required=False,
        min_value=0,
        label="Pontos concedidos",
        widget=forms.NumberInput(attrs={"min": 0}),
    )
    feedback = forms.CharField(
        required=False,
        max_length=500,
        label="Comentário para o aluno",
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("action") == "approve" and cleaned_data.get("points_awarded") is None:
            self.add_error("points_awarded", "Informe os pontos da atividade.")
        return cleaned_data


class CardDefinitionForm(forms.ModelForm):
    uploaded_image = forms.ImageField(
        required=False,
        label="Imagem da carta",
        widget=forms.ClearableFileInput(attrs={"accept": ".jpg,.jpeg,.png,.webp"}),
    )

    class Meta:
        model = CardDefinition
        fields = ("name", "description", "rarity", "uploaded_image")
        labels = {
            "name": "Nome da carta",
            "description": "Descrição",
            "rarity": "Raridade",
        }
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}

    def clean_uploaded_image(self):
        return validate_catalog_image(self.cleaned_data.get("uploaded_image"))


class CardPackForm(forms.ModelForm):
    class Meta:
        model = CardPack
        fields = ("name",)
        labels = {"name": "Nome da coleção"}


class ShopItemForm(forms.ModelForm):
    image = forms.ImageField(
        required=False,
        label="Imagem do item",
        widget=forms.ClearableFileInput(attrs={"accept": ".jpg,.jpeg,.png,.webp"}),
    )

    class Meta:
        model = ShopItem
        fields = ("name", "description", "image", "price", "stock", "is_active")
        labels = {
            "name": "Nome do item",
            "description": "Descrição",
            "price": "Preço em moedas",
            "stock": "Quantidade em estoque",
            "is_active": "Disponível na loja",
        }
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "price": forms.NumberInput(attrs={"min": 1}),
            "stock": forms.NumberInput(attrs={"min": 0}),
        }

    def clean_image(self):
        return validate_catalog_image(self.cleaned_data.get("image"))

    def clean_price(self):
        price = self.cleaned_data["price"]
        if price < 1:
            raise forms.ValidationError("O preço deve ser de pelo menos 1 moeda.")
        return price


class CardGiftForm(forms.Form):
    card = forms.ModelChoiceField(
        queryset=CardInstance.objects.none(),
        label="Carta para presentear",
        empty_label="Selecione uma carta",
    )
    recipient_username = forms.CharField(
        label="Nome de usuário do colega",
        max_length=150,
        widget=forms.TextInput(
            attrs={
                "list": "gift-recipient-suggestions",
                "autocomplete": "off",
                "placeholder": "Digite pelo menos 2 caracteres",
            }
        ),
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["card"].queryset = (
            CardInstance.objects.filter(
                owner=user, is_sold=False, battle_royale_reservation__isnull=True,
            ).filter(
                Q(spin__isnull=True) | Q(spin__status=Spin.Status.CLAIMED)
            )
            .exclude(
                Q(offers_made__status=TradingOffer.Status.PENDING)
                | Q(offers_requested__status=TradingOffer.Status.PENDING)
            )
            .select_related("definition")
        )

    def clean_recipient_username(self):
        return self.cleaned_data["recipient_username"].strip()
