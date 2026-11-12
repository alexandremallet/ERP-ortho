"""Formulaires des écrans du lot 2 et rendu des champs d'acte éditables en ligne.

Les champs d'un acte ne passent PAS par la vue générique d'édition du socle : toute
modification doit aller à ``services.enregistrer_acte`` (validation complète et
recalcul de la visite). On réutilise donc le gabarit ``socle/_champ.html`` (même
balisage, même confirmation visuelle, même gris des champs importants vides), avec
des formulaires d'un seul champ qui ne valident que la saisie du champ : la
validation du modèle est faite une seule fois, par ``enregistrer_acte``.
"""
from django import forms
from django.db import models
from django.forms.models import construct_instance, modelform_factory
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.safestring import mark_safe

from apps.referentiels.models import Contact, Lieu, Patient, TypeContact

from .models import (
    Acte,
    BasePriseEnCharge,
    EtatOrdonnance,
    Nomenclature,
    TypeActe,
    TypeNomenclature,
)

# Champs saisis d'un acte, dans l'ordre de l'écran. ``date`` n'est éditable que sur la
# fiche de l'acte (changer la date fait changer l'acte de visite).
CHAMPS_ACTE = (
    "carte_vitale",
    "attestation_droits",
    "patient",
    "type",
    "nomenclature",
    "prescripteur",
    "date",
    "base_prise_en_charge",
    "zone_ald_ordonnance",
    "etat_ordonnance",
    "mention_a_domicile",
    "ald_en_rapport_declare",
    "date_sortie_hospitalisation",
    "realisation",
)

# Choix courts affichés en boutons côte à côte, plus faciles au doigt qu'une liste.
CHAMPS_EN_SEGMENTS = frozenset(
    {"type", "base_prise_en_charge", "zone_ald_ordonnance", "etat_ordonnance", "realisation"}
)

LIBELLES = {
    "carte_vitale": "Carte Vitale",
    "attestation_droits": "Attestation de droits",
    "patient": "Patient",
    "type": "Type",
    "nomenclature": "Acte de la nomenclature",
    "prescripteur": "Prescripteur",
    "date": "Date de l'acte",
    "base_prise_en_charge": "Base de prise en charge",
    "zone_ald_ordonnance": "Zone ALD de l'ordonnance",
    "etat_ordonnance": "État de l'ordonnance",
    "mention_a_domicile": "Mention « à domicile » sur l'ordonnance",
    "ald_en_rapport_declare": "Soin en rapport avec l'ALD (accès direct)",
    "date_sortie_hospitalisation": "Sortie d'hospitalisation",
    "realisation": "Réalisation",
}

AIDES = {
    "date": "Changer la date fait passer l'acte à la visite du même lieu à cette date.",
    "ald_en_rapport_declare": "À préciser seulement si la fiche patient indique une ALD.",
    "date_sortie_hospitalisation": "Ouvre droit à l'IFS pendant la durée fixée par la grille.",
    "zone_ald_ordonnance": "Obligatoire pour une ordonnance conforme.",
}


def _widget(nom: str, champ: models.Field):
    if nom in CHAMPS_EN_SEGMENTS:
        return forms.RadioSelect
    if isinstance(champ, models.BooleanField) and not champ.null:
        return forms.CheckboxInput
    if isinstance(champ, models.DateField):
        return forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    return None  # liste déroulante par défaut (clés étrangères, booléen à trois états)


class _FormulaireUnChamp(forms.ModelForm):
    """Valide la saisie d'UN champ (conversion, choix permis) sans valider le modèle :
    la validation complète est celle d'``enregistrer_acte``."""

    def _post_clean(self):
        opts = self._meta
        self.instance = construct_instance(self, self.instance, opts.fields, opts.exclude)


def patients_possibles(lieu: Lieu, inclure: Patient | None = None):
    """Patients actifs du lieu (plus le patient déjà choisi, même archivé)."""
    filtre = models.Q(lieu_de_vie=lieu, archive_le__isnull=True)
    if inclure is not None:
        filtre |= models.Q(pk=inclure.pk)
    return Patient.objects.filter(filtre).order_by("nom", "prenom")


def medecins_possibles(inclure_id: int | None = None):
    filtre = models.Q(type=TypeContact.MEDECIN, archive_le__isnull=True)
    if inclure_id is not None:
        filtre |= models.Q(pk=inclure_id)
    return Contact.objects.filter(filtre).order_by("nom", "prenom")


def nomenclatures_possibles(inclure_id: int | None = None):
    filtre = models.Q(archive_le__isnull=True)
    if inclure_id is not None:
        filtre |= models.Q(pk=inclure_id)
    return Nomenclature.objects.filter(filtre).order_by("type", "code")


class _ChoixNomenclature(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f"{obj.libelle} ({obj.code})"


class _ChoixPatient(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        naissance = f" — né(e) le {obj.date_naissance:%d/%m/%Y}" if obj.date_naissance else ""
        return f"{obj.reference}{naissance}"


def prefixe_acte(acte: Acte) -> str:
    return f"acte-{acte.pk}"


def formulaire_champ(acte: Acte, nom: str, data=None) -> forms.ModelForm:
    """Formulaire d'un seul champ de l'acte, listes limitées à ce qui est permis."""
    if nom not in CHAMPS_ACTE:
        raise ValueError(f"Champ d'acte non éditable : {nom}")
    champ = Acte._meta.get_field(nom)
    widget = _widget(nom, champ)
    field_classes = {}
    if nom == "nomenclature":
        field_classes[nom] = _ChoixNomenclature
    elif nom == "patient":
        field_classes[nom] = _ChoixPatient
    classe = modelform_factory(
        Acte,
        form=_FormulaireUnChamp,
        fields=[nom],
        widgets={nom: widget} if widget else None,
        field_classes=field_classes or None,
    )
    # Préfixe par acte : plusieurs actes sur un même écran, hors de tout <form>, ne
    # doivent pas partager un nom de champ (les boutons radio formeraient un seul groupe).
    # Nom envoyé : « acte-<pk>-<champ> » ; identifiant : « ed-actes-acte-<pk>-<champ> ».
    form = classe(data=data, instance=acte, prefix=prefixe_acte(acte), auto_id="ed-actes-%s")
    champ_form = form.fields[nom]
    if nom == "patient":
        champ_form.queryset = patients_possibles(acte.visite.lieu, acte.patient)
    elif nom == "prescripteur":
        champ_form.queryset = medecins_possibles(acte.prescripteur_id)
        champ_form.empty_label = "— à renseigner —"
    elif nom == "nomenclature":
        champ_form.queryset = nomenclatures_possibles(acte.nomenclature_id)
    champ_form.label = LIBELLES.get(nom, champ_form.label)
    return form


def _vide_important(acte: Acte, nom: str) -> bool:
    """Champs importants signalés en gris (brief §3) : prescripteur vide, ordonnance absente."""
    if nom == "prescripteur":
        return acte.prescripteur_id is None
    if nom == "etat_ordonnance":
        return (
            acte.base_prise_en_charge == BasePriseEnCharge.ORDONNANCE
            and acte.etat_ordonnance == EtatOrdonnance.ABSENTE
        )
    return False


def id_bloc_champ(acte: Acte, nom: str) -> str:
    return f"champ-actes-acte-{acte.pk}-{nom}"


def rendre_champ_acte(acte: Acte, nom: str, *, form=None, etat: str = "", erreurs=(),
                      persistant: Acte | None = None) -> str:
    """Fragment HTML d'un champ d'acte (gabarit du socle ``socle/_champ.html``).

    ``persistant`` : l'acte tel qu'en base quand ``acte`` porte une saisie refusée.
    """
    reference = persistant or acte
    form = form or formulaire_champ(acte, nom)
    lie = form[nom]
    id_bloc = id_bloc_champ(acte, nom)
    attrs = {
        "hx-post": reverse("actes:champ_acte", args=[acte.pk, nom]),
        "hx-trigger": "change",
        "hx-target": f"#{id_bloc}",
        "hx-swap": "outerHTML",
        # Une file par écran : les réponses (et leurs échanges hors bande) arrivent
        # dans l'ordre des saisies.
        "hx-sync": "closest .zone-actes:queue all",
        "aria-describedby": f"{id_bloc}-etat",
    }
    erreurs = list(erreurs) + list(lie.errors)
    if erreurs:
        attrs["aria-invalid"] = "true"
    if reference.est_fige:
        attrs["disabled"] = True
    vide = _vide_important(reference, nom)
    contexte = {
        "id_bloc": id_bloc,
        "id_controle": lie.id_for_label,
        "libelle": LIBELLES.get(nom, nom),
        "aide": AIDES.get(nom, ""),
        "controle": lie.as_widget(attrs=attrs),
        "est_case": isinstance(lie.field.widget, forms.CheckboxInput),
        "important": nom in ("prescripteur", "etat_ordonnance"),
        "vide_important": vide,
        "etat": etat,
        "erreurs": erreurs,
    }
    return mark_safe(render_to_string("socle/_champ.html", contexte))


# --- Note de séance (confidentielle) -----------------------------------------------


def rendre_note(note, *, etat: str = "", erreurs=(), valeur: str | None = None) -> str:
    """Champ d'une note de séance existante (même balisage que le socle)."""
    id_bloc = f"champ-actes-note-{note.pk}"
    attrs = {
        "hx-post": reverse("actes:note", args=[note.pk]),
        "hx-trigger": "change",
        "hx-target": f"#{id_bloc}",
        "hx-swap": "outerHTML",
        "hx-sync": "this:replace",
        "aria-describedby": f"{id_bloc}-etat",
        "id": f"ed-actes-note-{note.pk}",
        "rows": 4,
    }
    if erreurs:
        attrs["aria-invalid"] = "true"
    controle = forms.Textarea().render("texte", note.texte if valeur is None else valeur, attrs)
    contexte = {
        "id_bloc": id_bloc,
        "id_controle": attrs["id"],
        "libelle": f"Note du {note.cree_le:%d/%m/%Y}",
        "aide": "",
        "controle": controle,
        "est_case": False,
        "important": False,
        "vide_important": False,
        "etat": etat,
        "erreurs": list(erreurs),
    }
    return mark_safe(render_to_string("socle/_champ.html", contexte))


def rendre_nouvelle_note(acte: Acte, *, etat: str = "", erreurs=()) -> str:
    id_bloc = f"champ-actes-acte-{acte.pk}-nouvelle-note"
    attrs = {
        "hx-post": reverse("actes:nouvelle_note", args=[acte.pk]),
        "hx-trigger": "change",
        "hx-target": f"#acte-{acte.pk}-notes",
        "hx-swap": "outerHTML",
        "hx-sync": "this:replace",
        "aria-describedby": f"{id_bloc}-etat",
        "id": f"ed-actes-acte-{acte.pk}-nouvelle-note",
        "rows": 4,
        "placeholder": "Nouvelle note : enregistrée dès que vous quittez le champ.",
    }
    controle = forms.Textarea().render("texte", "", attrs)
    contexte = {
        "id_bloc": id_bloc,
        "id_controle": attrs["id"],
        "libelle": "Nouvelle note",
        "aide": "",
        "controle": controle,
        "est_case": False,
        "important": False,
        "vide_important": False,
        "etat": etat,
        "erreurs": list(erreurs),
    }
    return mark_safe(render_to_string("socle/_champ.html", contexte))


# --- Formulaires classiques --------------------------------------------------------


class NouvelleVisiteForm(forms.Form):
    date = forms.DateField(
        label="Date", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )
    lieu = forms.ModelChoiceField(
        label="Lieu",
        queryset=Lieu.objects.filter(archive_le__isnull=True).order_by("nom_affichage"),
        empty_label="— choisir un lieu —",
    )


class FiltreVisitesForm(forms.Form):
    lieu = forms.ModelChoiceField(
        label="Lieu",
        queryset=Lieu.objects.order_by("nom_affichage"),
        required=False,
        empty_label="Tous les lieux",
    )
    mois = forms.CharField(
        label="Mois",
        required=False,
        widget=forms.DateInput(attrs={"type": "month"}),
    )

    def clean_mois(self):
        valeur = (self.cleaned_data.get("mois") or "").strip()
        if not valeur:
            return None
        try:
            annee, mois = (int(x) for x in valeur.split("-"))
        except ValueError:
            raise forms.ValidationError("Mois attendu au format AAAA-MM.") from None
        if not (1 <= mois <= 12 and 1900 <= annee <= 2999):
            raise forms.ValidationError("Mois attendu au format AAAA-MM.")
        return annee, mois


PRESCRIPTEUR_DU_PATIENT = "Prescripteur habituel du patient (sinon son médecin traitant)"


class AjoutActeForm(forms.Form):
    """Ajout rapide d'un acte à une visite ; le prescripteur vide est déduit du patient."""

    patient = _ChoixPatient(queryset=Patient.objects.none(), widget=forms.RadioSelect,
                            label="Patient", empty_label=None)
    type = forms.ChoiceField(choices=TypeActe.choices, widget=forms.RadioSelect, label="Type",
                             initial=TypeActe.BILAN_INITIAL)
    nomenclature = _ChoixNomenclature(queryset=Nomenclature.objects.none(),
                                      label="Acte de la nomenclature",
                                      empty_label="— choisir l'acte —")
    prescripteur = forms.ModelChoiceField(queryset=Contact.objects.none(), required=False,
                                          label="Prescripteur",
                                          empty_label=PRESCRIPTEUR_DU_PATIENT)

    def __init__(self, visite, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.visite = visite
        self.fields["patient"].queryset = patients_possibles(visite.lieu)
        self.fields["nomenclature"].queryset = nomenclatures_possibles()
        self.fields["prescripteur"].queryset = medecins_possibles()
        if not self.is_bound:
            dernier = (
                Acte.objects.filter(visite__lieu=visite.lieu)
                .select_related("nomenclature")
                .order_by("-date", "-pk")
                .first()
            )
            if dernier is not None and dernier.nomenclature.archive_le is None:
                self.initial["nomenclature"] = dernier.nomenclature_id
                if dernier.nomenclature.type == TypeNomenclature.SEANCE:
                    self.initial["type"] = TypeActe.SEANCE


def prescripteur_par_defaut(patient: Patient):
    """« Une information saisie une fois n'est jamais ressaisie » (brief §2)."""
    return patient.prescripteur_habituel or patient.medecin_traitant
