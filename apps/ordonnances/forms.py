"""Formulaires des écrans d'ordonnances (brief §6.3, §6.11).

- Capture : photo par la caméra ou pièce jointe reçue par e-mail (image ou PDF). Le
  fichier reçu est rangé tel quel par ``services.importer_ordonnance`` ; on ne vérifie ici
  que son type (signature des premiers octets) et sa taille.
- Cases du contrôle : un formulaire d'un seul champ par case, enregistré champ par champ
  (``update_fields``) — jamais de ``save()`` complet d'une ordonnance.
- Paramètres : un champ à la fois, validé par ``ParametresOrdonnances.full_clean`` (le
  modèle de courrier verrouillé des règles refuse un texte invalide).
"""
from __future__ import annotations

from django import forms
from django.db.models import Q
from django.forms import modelform_factory

from apps.actes.models import (
    Acte,
    BasePriseEnCharge,
    CircuitFacturation,
    Nomenclature,
    Realisation,
)
from apps.referentiels.models import Contact, Patient, TypeContact

from .models import CANAUX_ORDRE_POSSIBLES, Ordonnance, ParametresOrdonnances

# DÉCISION PROVISOIRE : 20 Mo au plus par fichier (une photo de la Surface Pro fait 2 à
# 6 Mo ; un PDF scanné d'une page, moins de 2 Mo).
TAILLE_MAX_OCTETS = 20 * 1024 * 1024

# Signature des premiers octets → (extension, type MIME). Le nom et le type annoncés par
# le navigateur ne font pas foi.
_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", ".png", "image/png"),
    (b"\xff\xd8\xff", ".jpg", "image/jpeg"),
    (b"%PDF-", ".pdf", "application/pdf"),
)


def type_de_fichier(debut: bytes) -> tuple[str, str] | None:
    """(extension, type MIME) d'après les premiers octets, ou None si non pris en charge."""
    for signature, extension, mime in _SIGNATURES:
        if debut.startswith(signature):
            return extension, mime
    if len(debut) >= 12 and debut[:4] == b"RIFF" and debut[8:12] == b"WEBP":
        return ".webp", "image/webp"
    return None


def est_image(mime: str) -> bool:
    return mime.startswith("image/")


def _lire_fichier(fichier, *, images_seulement: bool = False) -> tuple[bytes, str, str]:
    if fichier is None:
        raise forms.ValidationError("Choisissez un fichier ou prenez une photo.")
    if fichier.size > TAILLE_MAX_OCTETS:
        raise forms.ValidationError(
            f"Fichier trop lourd : {TAILLE_MAX_OCTETS // (1024 * 1024)} Mo au plus.")
    contenu = fichier.read()
    if not contenu:
        raise forms.ValidationError("Le fichier est vide.")
    trouve = type_de_fichier(contenu[:16])
    if trouve is None or (images_seulement and not est_image(trouve[1])):
        attendu = "une image PNG ou JPEG" if images_seulement else \
            "une image (PNG, JPEG, WebP) ou un PDF"
        raise forms.ValidationError(f"Type de fichier non pris en charge : {attendu} est attendu.")
    return contenu, trouve[0], trouve[1]


# --- Listes de choix ---------------------------------------------------------------------


def medecins_actifs(inclure: Contact | None = None):
    qs = Contact.objects.filter(type=TypeContact.MEDECIN)
    filtre = Q(archive_le__isnull=True)
    if inclure is not None:
        filtre |= Q(pk=inclure.pk)
    return qs.filter(filtre).order_by("nom", "prenom")


def nomenclatures_actives(inclure: Nomenclature | None = None):
    filtre = Q(archive_le__isnull=True)
    if inclure is not None:
        filtre |= Q(pk=inclure.pk)
    return Nomenclature.objects.filter(filtre).order_by("type", "libelle")


def actes_a_rattacher(patient: Patient, inclure: Acte | None = None):
    """Actes du patient en attente d'ordonnance : réalisés sur ordonnance, en circuit E,
    non facturés (figés)."""
    filtre = Q(
        base_prise_en_charge=BasePriseEnCharge.ORDONNANCE,
        circuit=CircuitFacturation.E,
        realisation=Realisation.REALISE,
        fige_le__isnull=True,
    )
    if inclure is not None:
        filtre |= Q(pk=inclure.pk)
    return (Acte.objects.filter(patient=patient).filter(filtre)
            .select_related("nomenclature", "visite__lieu").order_by("-date", "-pk"))


def prescripteur_par_defaut(patient: Patient | None):
    """Prescripteur habituel, puis médecin traitant (« jamais ressaisi », brief §2)."""
    if patient is None:
        return None
    return patient.prescripteur_habituel or patient.medecin_traitant


class LibelleActe(forms.ModelMultipleChoiceField):
    def label_from_instance(self, acte):
        return f"{acte.date:%d/%m/%Y} · {acte.nomenclature.libelle} · {acte.visite.lieu}"


# --- Capture -------------------------------------------------------------------------


class CaptureForm(forms.Form):
    """Nouvelle ordonnance : fichier, rattachements, date."""

    fichier = forms.FileField(
        label="Photo ou fichier de l'ordonnance", required=False,
        widget=forms.ClearableFileInput(attrs={"accept": "image/png,image/jpeg,image/webp,application/pdf"}),
    )
    prescripteur = forms.ModelChoiceField(
        label="Prescripteur", queryset=Contact.objects.none(), required=False,
        empty_label="Non identifié",
    )
    actes = LibelleActe(
        label="Actes couverts", queryset=Acte.objects.none(), required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    nomenclature_prevue = forms.ModelChoiceField(
        label="Acte prévu (ordonnance reçue avant la visite)",
        queryset=Nomenclature.objects.none(), required=False, empty_label="—",
    )
    date_ordonnance = forms.DateField(
        label="Date de l'ordonnance", required=False,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )

    def __init__(self, patient: Patient, *args, acte: Acte | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.patient = patient
        self.fields["prescripteur"].queryset = medecins_actifs(prescripteur_par_defaut(patient))
        self.fields["actes"].queryset = actes_a_rattacher(patient, inclure=acte)
        self.fields["nomenclature_prevue"].queryset = nomenclatures_actives()
        if not self.is_bound:
            self.initial.setdefault("prescripteur", prescripteur_par_defaut(patient))
            if acte is not None:
                self.initial.setdefault("actes", [acte.pk])
                if acte.prescripteur_id:
                    self.initial["prescripteur"] = acte.prescripteur

    def clean_fichier(self):
        contenu, extension, mime = _lire_fichier(self.cleaned_data.get("fichier"))
        self.contenu, self.extension, self.mime = contenu, extension, mime
        return self.cleaned_data.get("fichier")


class ReceptionForm(forms.Form):
    """Ordonnance corrigée reçue en réponse à une demande : une NOUVELLE ordonnance."""

    fichier = CaptureForm.base_fields["fichier"]
    prescripteur = forms.ModelChoiceField(
        label="Prescripteur", queryset=Contact.objects.none(), required=False,
        empty_label="Le médecin de la demande",
    )
    date_ordonnance = CaptureForm.base_fields["date_ordonnance"]

    def __init__(self, medecin: Contact, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["prescripteur"].queryset = medecins_actifs(medecin)
        if not self.is_bound:
            self.initial.setdefault("prescripteur", medecin)

    clean_fichier = CaptureForm.clean_fichier


class ExportForm(forms.Form):
    """Image redressée ou recadrée à l'écran, pour l'import SCOR de Soins 2000."""

    image = forms.FileField()

    def clean_image(self):
        contenu, extension, mime = _lire_fichier(self.cleaned_data.get("image"),
                                                 images_seulement=True)
        self.contenu, self.extension, self.mime = contenu, extension, mime
        return self.cleaned_data.get("image")


# --- Cases du contrôle -------------------------------------------------------------------

# Champ → nature de la commande à l'écran.
CASES_CONTROLE = {
    "signature_presente": "oui_non",
    "prescripteur_identifie": "oui_non",
    "patient_identifie": "oui_non",
    "libelle_conforme": "oui_non",
    "zone_ald": "zone_ald",
    "mention_a_domicile": "oui_non_requis",
    "date_ordonnance": "date",
    "numero_prescription_numerique": "texte",
    "indication": "texte_long",
    "prescripteur": "prescripteur",
    "nomenclature_prevue": "nomenclature",
}


def formulaire_case(ordonnance: Ordonnance, champ: str, data=None) -> forms.ModelForm:
    if champ not in CASES_CONTROLE:
        raise KeyError(champ)
    widgets = {champ: forms.Textarea(attrs={"rows": 2})} if champ == "indication" else None
    classe = modelform_factory(Ordonnance, fields=[champ], widgets=widgets)
    form = classe(data=data, instance=ordonnance, prefix=f"ordonnance-{ordonnance.pk}")
    champ_form = form.fields[champ]
    if champ == "prescripteur":
        champ_form.queryset = medecins_actifs(ordonnance.prescripteur)
        champ_form.empty_label = "Non identifié"
    elif champ == "nomenclature_prevue":
        champ_form.queryset = nomenclatures_actives(ordonnance.nomenclature_prevue)
        champ_form.empty_label = "—"
    return form


# --- Paramètres ------------------------------------------------------------------------

def valeur_ordre_canaux(ordre) -> str:
    return ",".join(ordre or ())


class OrdreCanauxField(forms.CharField):
    """Ordre des moyens de contact : « email,apicrypt,mssante,courrier » (sans doublon,
    parmi les quatre moyens). À l'écran, l'ordre se règle par « Monter » / « Descendre »
    (vue ``ordre_canaux``) ; ce champ sert à l'édition d'un seul coup."""

    def prepare_value(self, value):
        return valeur_ordre_canaux(value) if isinstance(value, (list, tuple)) else value

    def clean(self, value):
        texte = super().clean(value) or ""
        ordre = [c.strip() for c in texte.split(",") if c.strip()]
        if not ordre or len(set(ordre)) != len(ordre)                 or any(c not in CANAUX_ORDRE_POSSIBLES for c in ordre):
            raise forms.ValidationError(
                "Liste sans doublon parmi : " + ", ".join(CANAUX_ORDRE_POSSIBLES) + ".")
        return ordre


def formulaire_parametre(parametres: ParametresOrdonnances, champ: str, data=None):
    """Formulaire d'un seul paramètre ; la validation croisée (délais, modèle de courrier)
    est faite par la vue avec ``full_clean``."""
    champ_modele = ParametresOrdonnances._meta.get_field(champ)
    if champ == "ordre_canaux":
        champ_form = OrdreCanauxField(label=champ_modele.verbose_name)
    else:
        champ_form = champ_modele.formfield()
        if hasattr(champ_form, "widget") and isinstance(champ_form.widget, forms.Textarea):
            champ_form.widget.attrs["rows"] = 3
    classe = type("ParametreForm", (forms.Form,), {champ: champ_form})
    initial = {champ: champ_modele.value_from_object(parametres)}
    return classe(data=data, initial=initial, auto_id=f"param-ordonnances-%s")
