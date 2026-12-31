"""Formulaires de l'écran Sauvegarde : dossier de destination et mot de passe."""
from pathlib import Path

from django import forms

from .management.commands.sauvegarder import LONGUEUR_MIN_PHRASE, MESSAGE_CARACTERES
from .mot_de_passe import est_mot_de_passe_genere
from .zip_aes import mot_de_passe_portable


class DestinationForm(forms.Form):
    chemin = forms.CharField(
        label="Dossier de destination", max_length=500,
        help_text="Chemin complet d'un dossier qui existe déjà, par exemple "
                  "G:\\Mon Drive\\Sauvegardes (Google Drive) ou E:\\Sauvegardes (clé USB). "
                  "Le dossier n'est jamais créé à partir de ce champ.",
        widget=forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false"}),
    )

    def clean_chemin(self) -> Path:
        brut = self.cleaned_data["chemin"].strip().strip('"')
        chemin = Path(brut)
        if not chemin.is_absolute():
            raise forms.ValidationError(
                "Indiquez un chemin complet, avec la lettre du lecteur (par exemple "
                "G:\\Mon Drive\\Sauvegardes).")
        if not chemin.is_dir():
            raise forms.ValidationError(
                "Dossier introuvable : vérifiez que Google Drive est ouvert (ou la clé "
                "branchée), ou créez d'abord le dossier.")
        return chemin


class PhraseForm(forms.Form):
    """Deux saisies, jamais réaffichées (render_value=False), jamais journalisées."""

    phrase = forms.CharField(
        label="Nouveau mot de passe", strip=False, min_length=LONGUEUR_MIN_PHRASE,
        widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"}),
        help_text=f"{LONGUEUR_MIN_PHRASE} caractères au moins. Lettres sans accent, chiffres, "
                  "espaces et signes du clavier : la sauvegarde s'ouvrira avec n'importe quel "
                  "logiciel.",
        error_messages={"min_length": f"Mot de passe trop court : {LONGUEUR_MIN_PHRASE} "
                                      "caractères au moins."},
    )
    confirmation = forms.CharField(
        label="Confirmez le mot de passe", strip=False,
        widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"}),
    )

    def clean_phrase(self):
        phrase = self.cleaned_data["phrase"]
        if not mot_de_passe_portable(phrase):
            raise forms.ValidationError(MESSAGE_CARACTERES)
        return phrase

    def clean(self):
        donnees = super().clean()
        phrase, confirmation = donnees.get("phrase"), donnees.get("confirmation")
        if phrase and confirmation is not None and phrase != confirmation:
            raise forms.ValidationError("Les deux saisies diffèrent : rien n'a été enregistré.")
        return donnees


class PhraseGenereeForm(forms.Form):
    """Étape « Je l'ai enregistré » d'un mot de passe fabriqué par le logiciel (D113).

    Le mot de passe revient du champ en lecture seule de la page qui l'affiche : il n'est
    gardé ni en session ni ailleurs entre les deux étapes. Seule la forme exacte d'un mot de
    passe fabriqué ici est acceptée. Jamais journalisé.
    """

    phrase = forms.CharField(strip=False, required=True)
    enregistre = forms.BooleanField(
        label="Je l'ai enregistré dans mon gestionnaire de mots de passe",
        required=True,
        error_messages={"required": "Cochez la case une fois le mot de passe rangé dans votre "
                                    "gestionnaire de mots de passe : rien n'a été enregistré."},
    )

    def clean_phrase(self):
        phrase = self.cleaned_data["phrase"]
        if not est_mot_de_passe_genere(phrase):
            raise forms.ValidationError("Ce mot de passe n'est pas celui fabriqué par le "
                                        "logiciel : rien n'a été enregistré.")
        return phrase
