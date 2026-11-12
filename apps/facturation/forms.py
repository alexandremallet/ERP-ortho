"""Formulaires des écrans de facturation (brief §1 « Règles sans exception » : toute
facture numérotée et tout avoir passent par un aperçu et une confirmation explicite).

La confirmation est une case à cocher envoyée avec le formulaire : jamais un
``confirm()`` JavaScript, qu'un doigt valide sans lire.
"""
from django import forms

from .models import StatutFacture

MOTIF_LONGUEUR_MAX = 500


class ConfirmationForm(forms.Form):
    """Seconde étape d'une action irréversible : la case doit être cochée."""

    confirmation = forms.BooleanField(
        required=True,
        error_messages={"required": "Cochez la case pour confirmer : rien n'a été fait."},
    )

    def __init__(self, *args, libelle: str = "Je confirme", **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["confirmation"].label = libelle


class AvoirForm(ConfirmationForm):
    motif = forms.CharField(
        label="Motif de l'avoir",
        max_length=MOTIF_LONGUEUR_MAX,
        widget=forms.Textarea(attrs={"rows": 3}),
        error_messages={"required": "Le motif de l'avoir est obligatoire."},
        help_text="Reporté sur l'avoir. Aucune donnée clinique.",
    )

    field_order = ["motif", "confirmation"]

    def clean_motif(self):
        motif = (self.cleaned_data.get("motif") or "").strip()
        if not motif:
            raise forms.ValidationError("Le motif de l'avoir est obligatoire.")
        return motif


STATUTS_FILTRABLES = [
    ("", "Tous les statuts"),
    (StatutFacture.EMISE, "Émise"),
    (StatutFacture.ENVOYEE, "Envoyée"),
    (StatutFacture.PAYEE, "Payée"),
    (StatutFacture.ANNULEE, "Annulée"),
]


PERIODE_JOURS_MAX = 366


class PeriodeEtablissementForm(forms.Form):
    """Lieu en dotation globale et période à facturer (lot 6, brief §6.8 « Sélection des
    actes à facturer par lieu et par période »)."""

    lieu = forms.ModelChoiceField(label="Établissement", queryset=None, required=False,
                                  empty_label="Choisir un établissement")
    debut = forms.DateField(label="Du", widget=forms.DateInput(attrs={"type": "date"},
                                                               format="%Y-%m-%d"))
    fin = forms.DateField(label="Au", widget=forms.DateInput(attrs={"type": "date"},
                                                             format="%Y-%m-%d"))

    def __init__(self, *args, lieux=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["lieu"].queryset = lieux

    def clean(self):
        donnees = super().clean()
        debut, fin = donnees.get("debut"), donnees.get("fin")
        if debut and fin:
            if debut > fin:
                raise forms.ValidationError("Le début de la période doit précéder sa fin.")
            if (fin - debut).days >= PERIODE_JOURS_MAX:
                raise forms.ValidationError("La période ne peut pas dépasser un an.")
        return donnees


class FiltreFacturesForm(forms.Form):
    statut = forms.ChoiceField(label="Statut", choices=STATUTS_FILTRABLES, required=False)
    q = forms.CharField(
        label="Numéro ou nom", max_length=100, required=False,
        widget=forms.TextInput(attrs={"type": "search", "autocomplete": "off"}),
    )
