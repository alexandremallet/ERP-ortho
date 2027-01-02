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
    TYPES_BILAN,
    Acte,
    BasePriseEnCharge,
    EtatOrdonnance,
    Nomenclature,
    TypeActe,
)
from .reglages import MESSAGE_ACCES_DIRECT_FERME, acces_direct_propose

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
    "deplacement_choisi",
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
    "deplacement_choisi": "Facturer le déplacement (IK/IF) sur ce patient",
}

AIDES = {
    "deplacement_choisi": (
        "Un seul patient par visite porte le déplacement (indemnité forfaitaire et "
        "kilomètres) ; sans case cochée, l'application le choisit seule."
    ),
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
        champ_form.empty_label = ("— à renseigner —" if acte.ald_et_prescripteur_exiges
                                  else "— aucun (facultatif) —")
    elif nom == "nomenclature":
        champ_form.queryset = nomenclatures_possibles(acte.nomenclature_id)
    elif nom == "base_prise_en_charge" and not base_a_choisir(acte):
        # Décision du 14/11/2026 (« pas d'accès direct ») : seul « Ordonnance » est proposé.
        champ_form.choices = [(BasePriseEnCharge.ORDONNANCE, BasePriseEnCharge.ORDONNANCE.label)]
        champ_form.error_messages["invalid_choice"] = MESSAGE_ACCES_DIRECT_FERME
    champ_form.label = LIBELLES.get(nom, champ_form.label)
    return form


def base_a_choisir(acte: Acte) -> bool:
    """Vrai si la base de prise en charge se choisit à l'écran : réglage « Proposer l'accès
    direct » activé, ou acte déjà enregistré en accès direct (il reste lisible tel quel)."""
    return acte.base_prise_en_charge == BasePriseEnCharge.ACCES_DIRECT or acces_direct_propose()


# Décision D102 : dans un établissement en facture par patient ou mensuelle, ni la zone ALD
# ni le prescripteur ne changent la facture ; ils restent saisissables, mais facultatifs.
AIDES_DOTATION_GLOBALE = {
    "zone_ald_ordonnance": ("Facultatif ici : l'établissement paie lui-même, l'ALD ne change "
                            "rien à la facture."),
    "prescripteur": ("Facultatif ici : l'établissement paie lui-même, le prescripteur ne "
                     "change rien à la facture."),
    # Décision D138 (23/11/2026) : « ordonnance absente » est de nouveau signalée en gris,
    # pour ne pas l'oublier, mais elle ne bloque pas la facture de l'établissement.
    "etat_ordonnance": ("Signalée pour ne pas l'oublier : l'établissement paie lui-même, "
                        "sa facture peut partir sans ordonnance."),
}


def _important(acte: Acte, nom: str) -> bool:
    """Champ important (signalé en gris quand il est vide, brief §3)."""
    if nom == "prescripteur":
        # Décision D102 : facultatif dans un établissement qui paie lui-même.
        return acte.ald_et_prescripteur_exiges
    if nom == "etat_ordonnance":
        # Décision D138 (23/11/2026, revient sur la lecture provisoire de D102) :
        # « ordonnance absente » est signalée partout, établissement en dotation globale
        # compris. Signalement seulement : les circuits A et B ne l'exigent pas.
        return True
    return False


def _aide(acte: Acte, nom: str) -> str:
    if not acte.ald_et_prescripteur_exiges and nom in AIDES_DOTATION_GLOBALE:
        return AIDES_DOTATION_GLOBALE[nom]
    return AIDES.get(nom, "")


def _vide_important(acte: Acte, nom: str) -> bool:
    """Champs importants signalés en gris (brief §3) : prescripteur vide (sauf en dotation
    globale, D102), ordonnance absente (partout, D138)."""
    if nom == "prescripteur":
        return acte.prescripteur_id is None and _important(acte, nom)
    if nom == "etat_ordonnance":
        return (
            acte.base_prise_en_charge == BasePriseEnCharge.ORDONNANCE
            and acte.etat_ordonnance == EtatOrdonnance.ABSENTE
            and _important(acte, nom)
        )
    return False


def id_bloc_champ(acte: Acte, nom: str) -> str:
    return f"champ-actes-acte-{acte.pk}-{nom}"


def rendre_champ_acte(acte: Acte, nom: str, *, form=None, etat: str = "", erreurs=(),
                      persistant: Acte | None = None, oob: bool = False) -> str:
    """Fragment HTML d'un champ d'acte (gabarit du socle ``socle/_champ.html``).

    ``persistant`` : l'acte tel qu'en base quand ``acte`` porte une saisie refusée.
    ``oob`` : rendu hors bande (``hx-swap-oob``), pour un champ d'un autre acte.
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
        # Toujours un attribut « class » : sans lui, HTMX (stabilisation des attributs
        # après l'échange) pouvait laisser sur la case remplacée la classe « htmx-request »
        # de l'ancienne, et le champ affichait « Enregistrement… » sans fin (case
        # « Facturer le déplacement » décochée sur la fiche de l'acte, 22/11/2026).
        "class": "controle-acte",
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
        "aide": _aide(reference, nom),
        "controle": lie.as_widget(attrs=attrs),
        "est_case": isinstance(lie.field.widget, forms.CheckboxInput),
        "important": _important(reference, nom),
        "vide_important": vide,
        "etat": etat,
        "erreurs": erreurs,
    }
    html = render_to_string("socle/_champ.html", contexte)
    if oob:
        html = html.replace('<div class="champ', '<div hx-swap-oob="true" class="champ', 1)
    return mark_safe(html)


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

# Décision D136 : à l'ajout d'un acte, les mots de l'écran « Ma journée ».
TYPES_ACTE_A_L_AJOUT = [*TYPES_BILAN, (TypeActe.SEANCE.value, "Séance")]
MESSAGE_TYPE_A_L_AJOUT = "Choisissez « Premier bilan », « Renouvellement » ou « Séance »."


class AjoutActeForm(forms.Form):
    """Ajout rapide d'un acte à une visite ; le prescripteur vide est déduit du patient."""

    patient = _ChoixPatient(queryset=Patient.objects.none(), widget=forms.RadioSelect,
                            label="Patient", empty_label=None)
    # Décision D136 (23/11/2026) : « premier bilan » ou « renouvellement » se choisit à
    # chaque ajout ; rien n'est coché d'office (ni bilan, ni séance).
    type = forms.ChoiceField(
        choices=TYPES_ACTE_A_L_AJOUT, widget=forms.RadioSelect, label="Type",
        error_messages={"required": MESSAGE_TYPE_A_L_AJOUT,
                        "invalid_choice": MESSAGE_TYPE_A_L_AJOUT})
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


def prescripteur_par_defaut(patient: Patient):
    """« Une information saisie une fois n'est jamais ressaisie » (brief §2)."""
    return patient.prescripteur_habituel or patient.medecin_traitant


# --- Demandes de bilan (brief §6.2) ---------------------------------------------------

CHOIX_NOUVEAU = "nouveau"
CHOIX_INCONNU = "inconnu"
CHOIX_AUCUN = "aucun"

TYPES_DEMANDEUR = [
    (valeur, libelle) for valeur, libelle in TypeContact.choices
    if valeur in (TypeContact.IDEC, TypeContact.INFIRMIERE, TypeContact.AIDANT,
                  TypeContact.TUTEUR_CURATEUR, TypeContact.SECRETARIAT, TypeContact.MEDECIN,
                  TypeContact.AUTRE)
]


def lieux_actifs():
    return Lieu.objects.filter(archive_le__isnull=True).order_by("nom_affichage")


def demandeurs_possibles(lieu: Lieu | None):
    """Demandeurs proposés : contacts rattachés au lieu, puis aidants, référents et
    représentants des patients du lieu (actifs)."""
    from apps.referentiels.models import RoleContact

    if lieu is None:
        return Contact.objects.none()
    filtre = models.Q(rattachements__lieu=lieu, rattachements__archive_le__isnull=True) | models.Q(
        liens_patients__patient__lieu_de_vie=lieu,
        liens_patients__patient__archive_le__isnull=True,
        liens_patients__archive_le__isnull=True,
        liens_patients__role__in=(RoleContact.AIDANT, RoleContact.REFERENT_FAMILIAL,
                                  RoleContact.REPRESENTANT_LEGAL),
    )
    return (Contact.objects.filter(archive_le__isnull=True).filter(filtre).distinct()
            .order_by("type", "nom", "prenom", "pk"))


def nomenclature_habituelle(lieu: Lieu | None):
    """Acte envisagé proposé : celui de la dernière demande du lieu, sinon du dernier acte
    du lieu, sinon de la dernière demande (« jamais ressaisi », brief §2)."""
    from .models import Demande

    candidats = []
    if lieu is not None:
        candidats.append(Demande.objects.filter(lieu=lieu, nomenclature_prevue__isnull=False)
                         .order_by("-date", "-pk").values_list("nomenclature_prevue", flat=True))
        candidats.append(Acte.objects.filter(visite__lieu=lieu).order_by("-date", "-pk")
                         .values_list("nomenclature", flat=True))
    candidats.append(Demande.objects.filter(nomenclature_prevue__isnull=False)
                     .order_by("-date", "-pk").values_list("nomenclature_prevue", flat=True))
    for qs in candidats:
        pk = qs.first()
        if pk is not None and Nomenclature.objects.filter(pk=pk, archive_le__isnull=True).exists():
            return pk
    return None


def lire_fichier_ordonnance(fichier) -> tuple[bytes, str]:
    """Même contrôle que l'écran des ordonnances : taille et signature des premiers
    octets (image PNG, JPEG, WebP ou PDF) ; le nom et le type annoncés ne font pas foi."""
    from apps.ordonnances.forms import TAILLE_MAX_OCTETS, type_de_fichier

    if fichier.size > TAILLE_MAX_OCTETS:
        raise forms.ValidationError(
            f"Fichier trop lourd : {TAILLE_MAX_OCTETS // (1024 * 1024)} Mo au plus.")
    contenu = fichier.read()
    if not contenu:
        raise forms.ValidationError("Le fichier est vide.")
    trouve = type_de_fichier(contenu[:16])
    if trouve is None:
        raise forms.ValidationError("Type de fichier non pris en charge : une image (PNG, JPEG, "
                                    "WebP) ou un PDF est attendu.")
    return contenu, trouve[0]


_DATE = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
_FICHIER = forms.ClearableFileInput(
    attrs={"accept": "image/png,image/jpeg,image/webp,application/pdf"})


class _PatientDemandeMixin:
    """Choix du patient : un patient du lieu, un nouveau patient, ou un nom en attendant."""

    def _champs_patient(self):
        self.fields["patient"] = forms.CharField(required=False)
        self.fields["patient_nom"] = forms.CharField(label="Nom", max_length=120, required=False)
        self.fields["patient_prenom"] = forms.CharField(label="Prénom", max_length=120,
                                                        required=False)
        self.fields["patient_naissance"] = forms.DateField(label="Date de naissance",
                                                           required=False, widget=_DATE)
        self.fields["patient_service"] = forms.CharField(label="Service (facultatif)",
                                                         max_length=60, required=False)
        self.fields["creer_quand_meme"] = forms.BooleanField(required=False)
        for nom in ("patient_nom", "patient_prenom"):
            self.fields[nom].widget.attrs["autocomplete"] = "off"
        self.doublons = []
        self.patient_choisi = None

    def _nettoyer_patient(self, donnees, *, inconnu_permis: bool):
        from apps.referentiels.forms import doublons_probables

        choix = (donnees.get("patient") or "").strip()
        if choix.isdigit():
            patient = patients_possibles(self.lieu).filter(pk=int(choix)).first()
            if patient is None:
                self.add_error("patient", "Choisissez un patient actif de ce lieu.")
            self.patient_choisi = patient
        elif choix == CHOIX_NOUVEAU:
            nom = (donnees.get("patient_nom") or "").strip()
            prenom = (donnees.get("patient_prenom") or "").strip()
            if not nom or not prenom:
                self.add_error("patient", "Nom et prénom du nouveau patient, s'il vous plaît.")
            else:
                essai = Patient(nom=nom, prenom=prenom,
                                date_naissance=donnees.get("patient_naissance"))
                self.doublons = list(doublons_probables(essai)[:10])
                if self.doublons and not donnees.get("creer_quand_meme"):
                    self.add_error("patient", "Un patient de même nom existe déjà : choisissez-le "
                                              "ci-dessus, ou cochez « Créer quand même ».")
        elif choix == CHOIX_INCONNU and inconnu_permis:
            if not (donnees.get("nom_patient_libre") or "").strip():
                self.add_error("nom_patient_libre", "Notez le nom donné pour ce patient.")
        else:
            self.add_error("patient", "Choisissez le patient, créez-le, ou notez son nom.")
        return choix


class NouvelleDemandeForm(_PatientDemandeMixin, forms.Form):
    """Saisie rapide d'une demande de bilan dans un lieu (brief §6.2)."""

    nom_patient_libre = forms.CharField(label="Nom du patient, tel que donné", max_length=200,
                                        required=False)
    demandeur = forms.CharField(required=False)
    demandeur_type = forms.ChoiceField(label="Fonction", choices=TYPES_DEMANDEUR, required=False,
                                       initial=TypeContact.IDEC)
    demandeur_nom = forms.CharField(label="Nom", max_length=120, required=False)
    demandeur_prenom = forms.CharField(label="Prénom", max_length=120, required=False)
    demandeur_email = forms.EmailField(label="E-mail", required=False)
    demandeur_telephone = forms.CharField(label="Téléphone portable", max_length=30,
                                          required=False)
    motif = forms.CharField(label="Motif (court, sans détail clinique)", max_length=120,
                            required=False)
    nomenclature_prevue = _ChoixNomenclature(queryset=Nomenclature.objects.none(),
                                             label="Acte envisagé", required=False,
                                             empty_label="— à préciser —")
    date = forms.DateField(label="Date de la demande", widget=_DATE)
    canal = forms.ChoiceField(label="Reçue par", widget=forms.RadioSelect)
    note = forms.CharField(label="Note", required=False,
                           widget=forms.Textarea(attrs={"rows": 2}))
    fichier = forms.FileField(label="Ordonnance jointe", required=False, widget=_FICHIER)

    def __init__(self, lieu: Lieu, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .models import CanalDemande

        self.lieu = lieu
        self._champs_patient()
        self.fields["canal"].choices = CanalDemande.choices
        self.fields["nomenclature_prevue"].queryset = nomenclatures_possibles()
        for nom in ("demandeur_nom", "demandeur_prenom", "demandeur_telephone",
                    "nom_patient_libre", "motif"):
            self.fields[nom].widget.attrs["autocomplete"] = "off"
        self.demandeur_choisi = None
        self.contenu = None
        self.extension = ""

    def clean_fichier(self):
        fichier = self.cleaned_data.get("fichier")
        if fichier:
            self.contenu, self.extension = lire_fichier_ordonnance(fichier)
        return fichier

    def clean(self):
        donnees = super().clean()
        choix = self._nettoyer_patient(donnees, inconnu_permis=True)
        if self.contenu is not None and choix == CHOIX_INCONNU:
            self.add_error("fichier", "Pour ranger l'ordonnance dans le dossier du patient, "
                                      "choisissez ou créez le patient.")
        demandeur = (donnees.get("demandeur") or "").strip()
        if demandeur.isdigit():
            self.demandeur_choisi = demandeurs_possibles(self.lieu).filter(pk=int(demandeur)).first()
            if self.demandeur_choisi is None:
                self.add_error("demandeur", "Choisissez un contact de ce lieu.")
        elif demandeur == CHOIX_NOUVEAU:
            if not (donnees.get("demandeur_nom") or "").strip():
                self.add_error("demandeur_nom", "Nom du demandeur, s'il vous plaît.")
            if not donnees.get("demandeur_type"):
                self.add_error("demandeur_type", "Fonction du demandeur, s'il vous plaît.")
        elif demandeur not in ("", CHOIX_AUCUN):
            self.add_error("demandeur", "Choix de demandeur inconnu.")
        return donnees


class IdentifierPatientForm(_PatientDemandeMixin, forms.Form):
    """Patient enfin identifié d'une demande : un patient du lieu, ou un nouveau."""

    def __init__(self, lieu: Lieu, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.lieu = lieu
        self._champs_patient()

    def clean(self):
        donnees = super().clean()
        self._nettoyer_patient(donnees, inconnu_permis=False)
        return donnees


class OrdonnanceDemandeForm(forms.Form):
    fichier = forms.FileField(label="Ordonnance jointe", widget=_FICHIER)

    def clean_fichier(self):
        fichier = self.cleaned_data.get("fichier")
        self.contenu, self.extension = lire_fichier_ordonnance(fichier)
        return fichier


class PlanifierForm(forms.Form):
    """Choisir un jour pour des demandes d'un lieu : crée LA visite de ce jour."""

    lieu = forms.ModelChoiceField(queryset=Lieu.objects.all())
    date = forms.DateField(label="Jour de la visite", widget=_DATE,
                           error_messages={"required": "Choisissez le jour de la visite."})
    demandes = forms.ModelMultipleChoiceField(
        queryset=None, error_messages={"required": "Cochez au moins une demande."})
    # Décision D75 : matin ou après-midi, facultatif (information d'organisation).
    demi_journee = forms.ChoiceField(label="Moment", required=False,
                                     widget=forms.RadioSelect)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .models import Demande, DemiJournee, StatutDemande

        self.fields["demi_journee"].choices = DemiJournee.choices

        self.fields["demandes"].queryset = Demande.objects.filter(
            statut=StatutDemande.A_PLANIFIER)

    def clean(self):
        donnees = super().clean()
        lieu, demandes = donnees.get("lieu"), donnees.get("demandes")
        if lieu is not None and demandes and any(d.lieu_id != lieu.pk for d in demandes):
            self.add_error("demandes", "Ces demandes ne sont pas toutes de ce lieu.")
        return donnees


class DemiJourneeForm(forms.Form):
    demi_journee = forms.ChoiceField(label="Moment de la visite", required=False,
                                     widget=forms.RadioSelect)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .models import DemiJournee

        self.fields["demi_journee"].choices = DemiJournee.choices


class DeplacerDemandeForm(forms.Form):
    date = forms.DateField(label="Nouveau jour", widget=_DATE, required=False)


class AnnulerDemandeForm(forms.Form):
    note = forms.CharField(label="Pourquoi la demande est-elle annulée ?", max_length=500,
                           widget=forms.Textarea(attrs={"rows": 2}),
                           error_messages={"required": "Indiquez pourquoi la demande est annulée."})
