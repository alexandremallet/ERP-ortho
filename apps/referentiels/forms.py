"""Formulaires de création rapide (brief §3 : on crée le minimum, puis on complète la
fiche en ligne) et détection des doublons probables."""
from django import forms
from django.db.models import Q

from .models import Contact, EntiteFacturation, Lieu, Patient, RoleContact
from .normalisation import cle


class _Tactile:
    """Contrôles sans autocomplétion du navigateur (poste partagé à deux)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for champ in self.fields.values():
            if isinstance(champ.widget, forms.TextInput):
                champ.widget.attrs.setdefault("autocomplete", "off")


class CreationLieuForm(_Tactile, forms.ModelForm):
    class Meta:
        model = Lieu
        fields = ["nom_affichage", "type"]


class CreationPatientForm(_Tactile, forms.ModelForm):
    class Meta:
        model = Patient
        fields = ["nom", "prenom", "lieu_de_vie", "date_naissance"]
        widgets = {"date_naissance": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["lieu_de_vie"].queryset = Lieu.objects.actifs()


class CreationContactForm(_Tactile, forms.ModelForm):
    class Meta:
        model = Contact
        fields = ["nom", "prenom", "type"]


class CreationContactLieForm(CreationContactForm):
    """Nouveau contact créé depuis une fiche patient, avec son rôle auprès du patient."""

    role = forms.ChoiceField(label="Rôle auprès du patient", choices=RoleContact.choices)


class CreationContactRattacheForm(CreationContactForm):
    """Nouveau contact créé depuis une fiche lieu, avec sa fonction sur place."""

    fonction = forms.CharField(label="Fonction sur place", max_length=120, required=False)


class LienPatientForm(forms.Form):
    contact = forms.ModelChoiceField(queryset=Contact.objects.actifs())
    role = forms.ChoiceField(label="Rôle", choices=RoleContact.choices)


class RattachementForm(forms.Form):
    contact = forms.ModelChoiceField(queryset=Contact.objects.actifs())
    fonction = forms.CharField(max_length=120, required=False)


class EntiteForm(_Tactile, forms.ModelForm):
    class Meta:
        model = EntiteFacturation
        fields = ["nom"]

    def __init__(self, *args, lieu=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.lieu = lieu

    def clean_nom(self):
        nom = self.cleaned_data["nom"].strip()
        if self.lieu is not None and EntiteFacturation.objects.filter(
                lieu=self.lieu, nom__iexact=nom).exists():
            raise forms.ValidationError("Ce lieu porte déjà une entité de ce nom.")
        return nom


# --- Doublons probables ---------------------------------------------------------------

def doublons_probables(objet):
    """Objets existants (archivés compris) de même clé de rapprochement que `objet`.

    DÉCISION PROVISOIRE : les parties de la clé que la création rapide ne demande pas
    (code postal d'un lieu, date de naissance absente d'un patient) ne départagent pas.
    """
    if isinstance(objet, Lieu):
        nom = cle(objet.nom_simple or objet.nom_affichage)
        return Lieu.objects.filter(cle_rapprochement__startswith=f"{nom}|")
    if isinstance(objet, Patient):
        debut = f"{cle(objet.nom)}|{cle(objet.prenom)}|"
        qs = Patient.objects.filter(cle_rapprochement__startswith=debut)
        if objet.date_naissance:
            qs = qs.filter(Q(cle_rapprochement=debut + objet.date_naissance.isoformat())
                           | Q(cle_rapprochement=debut))
        return qs.select_related("lieu_de_vie")
    if isinstance(objet, Contact):
        return Contact.objects.filter(cle_rapprochement=objet.calculer_cle())
    raise TypeError(type(objet))

