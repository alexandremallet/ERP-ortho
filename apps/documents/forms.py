"""Formulaires de l'écran Messagerie et de l'écran Envois."""
from django import forms

from .models import CanalEnvoi, StatutEnvoi


class MotDePasseForm(forms.Form):
    """Deux saisies, jamais réaffichées (render_value=False), jamais journalisées."""

    mot_de_passe = forms.CharField(
        label="Mot de passe de la messagerie", strip=False, max_length=500,
        widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"}),
        help_text="Rangé dans le gestionnaire d'identifiants de Windows, jamais affiché.",
    )
    confirmation = forms.CharField(
        label="Confirmez le mot de passe", strip=False, max_length=500,
        widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"}),
    )

    def clean(self):
        donnees = super().clean()
        mot, confirmation = donnees.get("mot_de_passe"), donnees.get("confirmation")
        if mot and confirmation is not None and mot != confirmation:
            raise forms.ValidationError("Les deux saisies diffèrent : rien n'a été enregistré.")
        return donnees


class ConfirmationEssaiForm(forms.Form):
    confirme = forms.BooleanField(
        label="Je confirme l'envoi de ce message d'essai à ma propre adresse.", required=True,
        error_messages={"required": "Cochez la case pour confirmer l'envoi."},
    )


class FiltreEnvoisForm(forms.Form):
    statut = forms.ChoiceField(label="Statut", required=False,
                               choices=[("", "Tous les statuts"), *StatutEnvoi.choices])
    canal = forms.ChoiceField(label="Canal", required=False,
                              choices=[("", "Tous les canaux"), *CanalEnvoi.choices])
