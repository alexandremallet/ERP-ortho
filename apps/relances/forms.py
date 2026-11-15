"""Formulaires des écrans des relances (brief §1 : tout envoi passe par un aperçu et une
confirmation ; les relances se valident par lot, destinataires choisis ; §6.7).

Les confirmations sont des cases à cocher envoyées avec le formulaire, jamais un
``confirm()`` JavaScript.
"""
from django import forms

from apps.facturation.forms import ConfirmationForm

from .models import DecisionFinale

MOTIF_LONGUEUR_MAX = 500
TAILLE_MAX_AVIS = 15 * 1024 * 1024

LIBELLE_LOT = ("Je confirme l'envoi des relances cochées, telles qu'elles sont affichées "
               "ci-dessus, à leurs seuls destinataires.")
LIBELLE_FORCAGE = ("Je continue sans relevé de la semaine : un virement reçu cette semaine "
                   "et pas encore importé ne sera pas vu, la relance partirait quand même.")
LIBELLE_MISE_EN_DEMEURE = (
    "Je confirme l'envoi de cette mise en demeure en lettre recommandée avec avis de "
    "réception (envoi payant), et de sa copie par e-mail s'il y en a une.")
LIBELLE_DECISION = ("Je confirme cette décision : les relances de cette facture s'arrêtent "
                    "(un arrêt se reprend plus tard depuis la facture, une action en justice "
                    "non).")
LIBELLE_DECLARATION = (
    "Je confirme l'envoi de cette déclaration de créance au notaire, telle qu'elle est "
    "affichée ci-dessus (un courrier postal, s'il y en a un, est payant).")
LIBELLE_COURRIER_DECLARATION = (
    "Je confirme l'envoi de cette lettre au notaire par courrier postal (envoi payant), "
    "telle qu'elle est affichée ci-dessus.")
LIBELLE_ARRET = ("Je confirme : plus aucune relance ne sera proposée pour cette facture, "
                 "jusqu'à ce que je les reprenne.")


class MotifForm(forms.Form):
    motif = forms.CharField(
        label="Motif", max_length=MOTIF_LONGUEUR_MAX, widget=forms.Textarea(attrs={"rows": 3}),
        error_messages={"required": "Le motif est obligatoire."},
        help_text="Aucune donnée clinique.",
    )

    def clean_motif(self):
        motif = (self.cleaned_data.get("motif") or "").strip()
        if not motif:
            raise forms.ValidationError("Le motif est obligatoire.")
        return motif


class DecisionForm(ConfirmationForm):
    decision = forms.ChoiceField(
        label="Décision",
        choices=[(DecisionFinale.ABANDON, "Arrêter les relances (la somme ne sera plus réclamée)"),
                 (DecisionFinale.ACTION_EN_JUSTICE, "Action en justice (export du dossier)")],
        widget=forms.RadioSelect,
        error_messages={"required": "Choisissez la décision."},
    )
    motif = forms.CharField(
        label="Motif de la décision", max_length=MOTIF_LONGUEUR_MAX,
        widget=forms.Textarea(attrs={"rows": 3}),
        error_messages={"required": "Le motif de la décision est obligatoire."},
        help_text="Reporté sur les créances abandonnées. Aucune donnée clinique.",
    )

    field_order = ["decision", "motif", "confirmation"]

    def clean_motif(self):
        motif = (self.cleaned_data.get("motif") or "").strip()
        if not motif:
            raise forms.ValidationError("Le motif de la décision est obligatoire.")
        return motif


class ArretForm(ConfirmationForm):
    """« Arrêter les relances de cette facture » (D43) : motif facultatif."""

    motif = forms.CharField(
        label="Pourquoi ? (facultatif)", max_length=MOTIF_LONGUEUR_MAX, required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Par exemple : « famille en difficulté » ou « montant trop faible ». "
                  "Aucune information médicale.",
    )

    field_order = ["motif", "confirmation"]

    def clean_motif(self):
        return (self.cleaned_data.get("motif") or "").strip()


class AvisReceptionForm(forms.Form):
    fichier = forms.FileField(
        label="Avis de réception reçu (scan ou PDF)",
        error_messages={"required": "Choisissez le fichier de l'avis de réception."},
        widget=forms.ClearableFileInput(attrs={"accept": ".pdf,.jpg,.jpeg,.png"}),
    )

    def clean_fichier(self):
        fichier = self.cleaned_data["fichier"]
        if fichier.size == 0:
            raise forms.ValidationError("Le fichier est vide.")
        if fichier.size > TAILLE_MAX_AVIS:
            raise forms.ValidationError("Fichier trop volumineux (15 Mo au plus).")
        return fichier


class NoteAppelForm(forms.Form):
    note = forms.CharField(label="Note de l'appel", max_length=MOTIF_LONGUEUR_MAX,
                           required=False, widget=forms.Textarea(attrs={"rows": 2}),
                           help_text="Ce qui a été convenu. Aucune donnée clinique.")
