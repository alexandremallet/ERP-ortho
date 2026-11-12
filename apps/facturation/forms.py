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


class FiltreFacturesForm(forms.Form):
    statut = forms.ChoiceField(label="Statut", choices=STATUTS_FILTRABLES, required=False)
    q = forms.CharField(
        label="Numéro ou nom", max_length=100, required=False,
        widget=forms.TextInput(attrs={"type": "search", "autocomplete": "off"}),
    )
