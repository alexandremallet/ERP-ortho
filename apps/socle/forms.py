from django import forms
from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.validators import UnicodeUsernameValidator

from .models import ROLES, ModeDictee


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


def _valider_nouveau(form, mdp, conf, nom, champ="mot_de_passe"):
    if mdp and conf and mdp != conf:
        form.add_error("confirmation", "Les deux mots de passe diffèrent.")
    if mdp and nom:
        try:
            password_validation.validate_password(mdp, get_user_model()(username=nom))
        except forms.ValidationError as erreur:
            form.add_error(champ, erreur)


class CompteForm(forms.Form):
    """Nouveau compte (écran « Comptes », réservé à un administrateur)."""

    nom = PremierCompteForm.base_fields["nom"]
    role = PremierCompteForm.base_fields["role"]
    administrateur = forms.BooleanField(
        label="Administrateur : peut gérer les comptes", required=False,
        help_text="Laissez décoché pour un compte de travail ordinaire.",
    )
    mot_de_passe = PremierCompteForm.base_fields["mot_de_passe"]
    confirmation = PremierCompteForm.base_fields["confirmation"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["nom"].widget.attrs.pop("autofocus", None)

    def clean(self):
        donnees = super().clean()
        _valider_nouveau(self, donnees.get("mot_de_passe"), donnees.get("confirmation"),
                         donnees.get("nom"))
        return donnees


class MotDePasseForm(forms.Form):
    """« Changer mon mot de passe » : l'ancien est exigé."""

    ancien = forms.CharField(
        label="Mot de passe actuel", strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )
    mot_de_passe = forms.CharField(
        label="Nouveau mot de passe", strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text=password_validation.password_validators_help_text_html(),
    )
    confirmation = forms.CharField(
        label="Confirmation du nouveau mot de passe", strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def __init__(self, utilisateur, *args, **kwargs):
        self.utilisateur = utilisateur
        self.ancien_faux = False
        super().__init__(*args, **kwargs)

    def clean_ancien(self):
        ancien = self.cleaned_data["ancien"]
        if not self.utilisateur.check_password(ancien):
            self.ancien_faux = True
            raise forms.ValidationError("Mot de passe actuel incorrect.")
        return ancien

    def clean(self):
        donnees = super().clean()
        mdp = donnees.get("mot_de_passe")
        if mdp and donnees.get("ancien") and mdp == donnees["ancien"]:
            self.add_error("mot_de_passe", "Le nouveau mot de passe doit différer de l'actuel.")
        if mdp:
            try:
                password_validation.validate_password(mdp, self.utilisateur)
            except forms.ValidationError as erreur:
                self.add_error("mot_de_passe", erreur)
        conf = donnees.get("confirmation")
        if mdp and conf and mdp != conf:
            self.add_error("confirmation", "Les deux mots de passe diffèrent.")
        return donnees


class DicteeForm(forms.Form):
    """Réglage de la dictée à la voix (décision D105) : un choix parmi trois."""

    mode_dictee = forms.ChoiceField(label="Dictée à la voix", choices=ModeDictee.choices,
                                    widget=forms.RadioSelect)


class TacheLibreForm(forms.Form):
    libelle = forms.CharField(label="Nouvelle tâche", max_length=300,
                              widget=forms.TextInput(attrs={"autocomplete": "off"}))
    echeance = forms.DateField(label="Échéance", required=False,
                               widget=forms.DateInput(attrs={"type": "date"},
                                                      format="%Y-%m-%d"))
