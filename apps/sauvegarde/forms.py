"""Formulaires de l'écran Sauvegarde : dossier de destination et phrase secrète."""
from pathlib import Path

from django import forms

from .management.commands.sauvegarder import LONGUEUR_MIN_PHRASE


class DestinationForm(forms.Form):
    chemin = forms.CharField(
        label="Dossier de destination", max_length=500,
        help_text="Chemin complet d'un dossier du support externe, par exemple "
                  "E:\\Sauvegardes. Le dossier doit déjà exister : il n'est jamais créé.",
        widget=forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false"}),
    )

    def clean_chemin(self) -> Path:
        brut = self.cleaned_data["chemin"].strip().strip('"')
        chemin = Path(brut)
        if not chemin.is_absolute():
            raise forms.ValidationError(
                "Indiquez un chemin complet, avec la lettre du lecteur (par exemple E:\\Sauvegardes).")
        if not chemin.is_dir():
            raise forms.ValidationError(
                "Dossier introuvable : branchez le support externe ou créez d'abord le dossier.")
        return chemin


class PhraseForm(forms.Form):
    """Deux saisies, jamais réaffichées (render_value=False), jamais journalisées."""

    phrase = forms.CharField(
        label="Nouvelle phrase secrète", strip=False, min_length=LONGUEUR_MIN_PHRASE,
        widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"}),
        help_text=f"{LONGUEUR_MIN_PHRASE} caractères au moins ; une phrase de plusieurs mots "
                  "est plus facile à retenir.",
        error_messages={"min_length": f"Phrase trop courte : {LONGUEUR_MIN_PHRASE} caractères "
                                      "au moins."},
    )
    confirmation = forms.CharField(
        label="Confirmez la phrase", strip=False,
        widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"}),
    )

    def clean(self):
        donnees = super().clean()
        phrase, confirmation = donnees.get("phrase"), donnees.get("confirmation")
        if phrase and confirmation is not None and phrase != confirmation:
            raise forms.ValidationError("Les deux saisies diffèrent : rien n'a été enregistré.")
        return donnees
