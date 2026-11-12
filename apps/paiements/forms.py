"""Formulaires des écrans des paiements (brief §6.6, §7 « Rapprochement »).

Montants saisis à la française (« 35,35 ») et convertis en ``Decimal`` au centime, jamais
en ``float``. Les confirmations sont des cases à cocher envoyées avec le formulaire,
jamais un ``confirm()`` JavaScript.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django import forms

from apps.facturation.forms import ConfirmationForm
from apps.facturation.models import Debiteur

from .models import StatutTropPercu

TAILLE_MAX_RELEVE = 10 * 1024 * 1024  # un relevé bancaire tient en quelques dizaines de Ko
NOTE_LONGUEUR_MAX = 500
CENTIME = Decimal("0.01")


def lire_montant(texte, *, obligatoire: bool = True) -> Decimal | None:
    """« 1 234,56 », « 35.35 », « 35 » → Decimal au centime ; lève ValidationError.

    Refuse plus de deux décimales et les montants négatifs ou nuls."""
    brut = "".join(str(texte or "").split()).replace(" ", "").replace("€", "")
    if not brut:
        if obligatoire:
            raise forms.ValidationError("Indiquez un montant.")
        return None
    brut = brut.replace(",", ".")
    try:
        montant = Decimal(brut)
    except InvalidOperation:
        raise forms.ValidationError(f"Montant illisible : « {texte} ».") from None
    if not montant.is_finite() or montant != montant.quantize(CENTIME):
        raise forms.ValidationError("Un montant s'écrit au centime près (deux décimales).")
    if montant <= 0:
        raise forms.ValidationError("Le montant doit être positif.")
    return montant.quantize(CENTIME)


class ChampMontant(forms.CharField):
    """Montant saisi au doigt, clavier décimal ; nettoyé en Decimal."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("max_length", 20)
        kwargs.setdefault("widget", forms.TextInput(attrs={"inputmode": "decimal",
                                                           "autocomplete": "off"}))
        super().__init__(*args, **kwargs)

    def clean(self, value):
        texte = super().clean(value)
        return lire_montant(texte, obligatoire=self.required)


class ImportReleveForm(forms.Form):
    fichier = forms.FileField(
        label="Fichier du relevé (OFX ou CSV)",
        error_messages={"required": "Choisissez le fichier du relevé exporté par la banque."},
        widget=forms.ClearableFileInput(attrs={"accept": ".ofx,.qfx,.csv,.txt"}),
    )

    def clean_fichier(self):
        fichier = self.cleaned_data["fichier"]
        if fichier.size > TAILLE_MAX_RELEVE:
            raise forms.ValidationError("Fichier trop volumineux pour un relevé bancaire (10 Mo au plus).")
        if fichier.size == 0:
            raise forms.ValidationError("Le fichier est vide.")
        return fichier


class NoteLigneForm(forms.Form):
    note = forms.CharField(label="Note", max_length=NOTE_LONGUEUR_MAX, required=False,
                           widget=forms.TextInput(attrs={"autocomplete": "off"}))


class NoteObligatoireForm(forms.Form):
    note = forms.CharField(
        label="Pourquoi ignorer cette ligne ?", max_length=NOTE_LONGUEUR_MAX,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
        error_messages={"required": "Une ligne ignorée porte une note qui explique pourquoi."},
    )


DEBITEURS_RECHERCHE = [("", "Tous les débiteurs"), *Debiteur.choices]


class RechercheCreancesForm(forms.Form):
    q = forms.CharField(
        label="Patient, payeur ou n° de facture", max_length=100, required=False,
        widget=forms.TextInput(attrs={"type": "search", "autocomplete": "off"}),
    )
    debiteur = forms.ChoiceField(label="Débiteur", choices=DEBITEURS_RECHERCHE, required=False)


class ChequeForm(forms.Form):
    date = forms.DateField(label="Date du chèque",
                           widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    montant = ChampMontant(label="Montant du chèque (€)")
    numero_cheque = forms.CharField(label="Numéro du chèque", max_length=40, required=False,
                                    widget=forms.TextInput(attrs={"autocomplete": "off",
                                                                  "inputmode": "numeric"}))
    note = forms.CharField(label="Note", max_length=NOTE_LONGUEUR_MAX, required=False,
                           widget=forms.TextInput(attrs={"autocomplete": "off"}))


class RemiseForm(forms.Form):
    date = forms.DateField(label="Date de la remise",
                           widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))


class AnnulationPaiementForm(ConfirmationForm):
    motif = forms.CharField(
        label="Motif de l'annulation", max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
        error_messages={"required": "Le motif de l'annulation est obligatoire."},
    )

    field_order = ["motif", "confirmation"]

    def clean_motif(self):
        motif = (self.cleaned_data.get("motif") or "").strip()
        if not motif:
            raise forms.ValidationError("Le motif de l'annulation est obligatoire.")
        return motif


class TropPercuForm(forms.Form):
    statut = forms.ChoiceField(
        label="Traitement",
        choices=[(StatutTropPercu.REMBOURSE, "Remboursé au payeur"),
                 (StatutTropPercu.IMPUTE, "Imputé sur une créance ouverte")],
        widget=forms.RadioSelect,
    )
    creance = forms.IntegerField(label="Créance", required=False, min_value=1)
    note = forms.CharField(label="Note", max_length=NOTE_LONGUEUR_MAX, required=False,
                           widget=forms.TextInput(attrs={"autocomplete": "off"}))

    def clean(self):
        donnees = super().clean()
        if donnees.get("statut") == StatutTropPercu.IMPUTE and not donnees.get("creance"):
            raise forms.ValidationError("Choisissez la créance sur laquelle imputer le trop-perçu.")
        return donnees


class AnneeForm(forms.Form):
    annee = forms.IntegerField(label="Année", min_value=2000, max_value=2100)
