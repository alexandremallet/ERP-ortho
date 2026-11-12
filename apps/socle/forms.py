from django import forms
from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.validators import UnicodeUsernameValidator

from .models import ROLES


class PremierCompteForm(forms.Form):
    nom = forms.CharField(
        label="Nom d'utilisateur", max_length=150, validators=[UnicodeUsernameValidator()],
        help_text="Sert à se connecter. Lettres, chiffres et @ . + - _ uniquement.",
        widget=forms.TextInput(attrs={"autocomplete": "username", "autofocus": True}),
    )
    role = forms.ChoiceField(label="Rôle", choices=[(r, r) for r in ROLES],
                             widget=forms.RadioSelect)
    mot_de_passe = forms.CharField(
        label="Mot de passe", strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text=password_validation.password_validators_help_text_html(),
    )
    confirmation = forms.CharField(
        label="Confirmation du mot de passe", strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def clean(self):
        donnees = super().clean()
        mdp, conf = donnees.get("mot_de_passe"), donnees.get("confirmation")
        if mdp and conf and mdp != conf:
            self.add_error("confirmation", "Les deux mots de passe diffèrent.")
        if mdp and donnees.get("nom"):
            utilisateur = get_user_model()(username=donnees["nom"])
            try:
                password_validation.validate_password(mdp, utilisateur)
            except forms.ValidationError as erreur:
                self.add_error("mot_de_passe", erreur)
        return donnees


class DeverrouillageForm(forms.Form):
    mot_de_passe = forms.CharField(
        label="Mot de passe", strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password",
                                          "autofocus": True}),
    )

    def __init__(self, utilisateur, *args, **kwargs):
        self.utilisateur = utilisateur
        super().__init__(*args, **kwargs)

    def clean_mot_de_passe(self):
        mdp = self.cleaned_data["mot_de_passe"]
        if not self.utilisateur.check_password(mdp):
            raise forms.ValidationError("Mot de passe incorrect.")
        return mdp


class TacheLibreForm(forms.Form):
    libelle = forms.CharField(label="Nouvelle tâche", max_length=300,
                              widget=forms.TextInput(attrs={"autocomplete": "off"}))
    echeance = forms.DateField(label="Échéance", required=False,
                               widget=forms.DateInput(attrs={"type": "date"},
                                                      format="%Y-%m-%d"))
