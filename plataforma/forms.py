from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.db.models import Q

from .models import (
    Activity,
    CardDefinition,
    CardInstance,
    Classroom,
    Spin,
    StudentSubmission,
    TradingOffer,
)

User = get_user_model()


class StudentRegistrationForm(UserCreationForm):
    email = forms.EmailField(required=True, label="E-mail")

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email")
        labels = {"username": "Nome de usuário"}


class ClassroomForm(forms.ModelForm):
    class Meta:
        model = Classroom
        fields = ("name", "description")
        labels = {"name": "Nome da turma", "description": "Descrição"}
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


class ActivityForm(forms.ModelForm):
    class Meta:
        model = Activity
        fields = ("title", "description", "max_points")
        labels = {
            "title": "Título",
            "description": "Instruções",
            "max_points": "Pontuação máxima",
        }
        widgets = {"description": forms.Textarea(attrs={"rows": 5}), "max_points": forms.NumberInput(attrs={"min": 1, "max": 1000})}

    def clean_max_points(self):
        points = self.cleaned_data["max_points"]
        if not 1 <= points <= 1000:
            raise forms.ValidationError("A pontuação máxima deve ficar entre 1 e 1000.")
        return points


class SubmissionForm(forms.ModelForm):
    class Meta:
        model = StudentSubmission
        fields = ("answer",)
        labels = {"answer": "Sua resposta"}
        widgets = {"answer": forms.Textarea(attrs={"rows": 7, "maxlength": 5000})}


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
    class Meta:
        model = CardDefinition
        fields = ("name", "description", "rarity")
        labels = {"name": "Nome da carta", "description": "Descrição", "rarity": "Raridade"}
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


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
            CardInstance.objects.filter(owner=user).filter(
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
