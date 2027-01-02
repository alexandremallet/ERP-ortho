"""Écran « Ma journée » : la journée de visite au doigt (proposition acceptée le 14/11/2026,
refondue selon les décisions D75 et D88 du 15/11/2026).

Décisions de l'utilisateur (D88) : « "Bilan fait" n'est pas un bouton : cela découle du
bilan rempli dans le logiciel. La carte Vitale se note à tout moment. Le type de bilan se
choisit à chaque ajout. »
Décisions du 23/11/2026 : « premier bilan » ou « renouvellement » choisi à chaque ajout,
rien de coché d'office, changeable d'un toucher sur la carte (D136) ; l'attestation de
droits se note aux mêmes moments que la carte Vitale, même avant le bilan (D137).

- Pour chaque visite du jour (un lieu) : une carte par BILAN PRÉVU — les actes de la visite,
  puis les demandes de bilan planifiées sans acte. Une demande dont le patient n'est pas
  nommé est un « bilan vide » : « Bilan 1 », « Bilan 2 »…
- Carte d'un patient connu : « Carte Vitale lue » et « Attestation de droits » (à tout
  moment, même avant le bilan : notées sur la demande puis reportées sur l'acte),
  « Premier bilan / Renouvellement » (D136), « Ordonnance » (photographier, ou son
  état), « Bilan » (« Commencer le bilan » crée l'acte et le compte rendu et ouvre le
  formulaire ; ensuite l'état DÉCOULE du compte rendu : à rédiger, en cours, terminé).
- Carte d'un bilan vide : « Scanner l'ordonnance » (gardée sur la demande, lue par
  l'assistant quand il est joignable : fiches à relire du patient et du médecin) et
  « Saisir le patient » (sans attendre l'assistant : homonymes, puis le bilan s'ouvre).
- « + Ajouter un bilan » : type de bilan et « premier bilan / renouvellement » obligatoires,
  patient connu ou bilan vide.
- Annuler un bilan commencé par erreur : acte « annulé » (rien n'est facturé), rétablissable.
- Un acte facturé (figé) est en lecture seule. Aucune donnée clinique sur les cartes : ni
  motif, ni note, ni intitulé d'acte (les intitulés n'apparaissent que dans la liste des
  types de bilan à choisir).
- Aucun planning imposé : l'écran montre les visites déjà ouvertes.
Journaux techniques : identifiants seulement.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import NoReverseMatch, reverse
from django.utils.http import urlencode
from django.views.decorators.http import require_GET, require_POST

from apps.referentiels.forms import champs_a_reposter, entite_postee, entites_a_choisir
from apps.referentiels.models import Patient
from apps.referentiels.views import fenetre_entite, rattacher_entite
from apps.socle import horloge
from apps.socle.journal import tracer
from regles.circuits import FaitsIncoherents
from regles.tarifs import AucuneGrilleEnVigueur

from . import demandes as dem
from . import forms as f
from . import jour_j
from . import lecture_bilan_vide as lecture
from .models import (
    Acte,
    BasePriseEnCharge,
    Demande,
    DemiJournee,
    TYPES_BILAN,
    Realisation,
    StatutDemande,
    TypeActe,
    TypeNomenclature,
    Visite,
)
from .services import CODE_ACTE_FIGE, MESSAGE_ACTE_FIGE, enregistrer_acte

logger = logging.getLogger("ortho.actes")

# Geste de l'écran → champ de l'acte.
GESTES = {
    "carte-vitale": "carte_vitale",
    "attestation": "attestation_droits",
    # Annuler (0) ou rétablir (1) un bilan commencé par erreur : acte « annulé ».
    "bilan-fait": "realisation",
    # Décision D136 : « Premier bilan » ou « Renouvellement » (valeur = type de l'acte).
    "type-bilan": "type",
}
TYPES_DE_BILAN = frozenset(valeur for valeur, _ in TYPES_BILAN)
PATIENTS_PROPOSES = 40

MESSAGE_ENTITE = ("Choisissez d'abord à quelle partie de l'établissement rattacher ce "
                  "patient.")


def _url_ou_vide(nom: str, *args) -> str:
    try:
        return reverse(nom, args=args)
    except NoReverseMatch:
        return ""


def _entier(valeur) -> int | None:
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return None


def url_journee(jour: date, cle: str = "") -> str:
    url = reverse("actes:journee", args=[jour])
    return f"{url}#carte-{cle}" if cle else url


# --- Cartes des bilans ------------------------------------------------------------------------

# État du bilan, déduit de l'acte et de son compte rendu (D88).
A_COMMENCER = "a_commencer"
A_REDIGER = "a_rediger"
EN_COURS = "en_cours"
TERMINE = "termine"
ANNULE = "annule"
SEANCE = "seance"
LIBELLES_BILAN = {
    A_COMMENCER: "Pas encore commencé",
    A_REDIGER: "Compte rendu à commencer",
    EN_COURS: "En cours",
    TERMINE: "Terminé",
    ANNULE: "Annulé",
    SEANCE: "Séance notée",
}


@dataclass
class Carte:
    """Un bilan prévu pendant une visite : un acte, ou une demande planifiée sans acte."""

    visite: Visite
    acte: Acte | None = None
    demande: Demande | None = None
    ordonnance: object | None = None   # ordonnance (apps.ordonnances) rattachée, ou None
    bilan: object | None = None        # compte rendu (apps.bilans), ou None
    numero: int = 0                    # « Bilan N » d'un bilan vide
    fiches: list = field(default_factory=list)   # (libellé, adresse) des fiches à relire
    lecture_en_attente: bool = False
    etat: str = ""       # « ok » : enregistré ; « erreur » : refusé
    message: str = ""

    @property
    def cle(self) -> str:
        return f"acte-{self.acte.pk}" if self.acte is not None else f"demande-{self.demande.pk}"

    @property
    def patient(self) -> Patient | None:
        return self.acte.patient if self.acte is not None else self.demande.patient

    @property
    def a_identifier(self) -> bool:
        return self.acte is None and self.demande.patient_id is None

    @property
    def nom(self) -> str:
        if self.acte is not None:
            return self.acte.patient.reference
        if self.a_identifier:
            return f"Bilan {self.numero}" if self.numero else "Bilan"
        return self.demande.designation_patient

    @property
    def nom_note(self) -> str:
        """Nom noté sur un bilan vide (message reçu, appel), sinon vide."""
        if self.a_identifier and not self.demande.sans_nom:
            return self.demande.nom_patient_libre
        return ""

    # --- Carte Vitale (D88 : à tout moment) ---

    @property
    def vitale(self) -> bool:
        if self.acte is not None:
            return bool(self.acte.carte_vitale)
        return bool(self.demande.carte_vitale_lue)

    @property
    def url_vitale(self) -> str:
        if self.acte is not None:
            return "" if self.fige else reverse("actes:journee_geste",
                                                args=[self.acte.pk, "carte-vitale"])
        return reverse("actes:journee_vitale", args=[self.demande.pk])

    # --- Attestation de droits (D137 : aux mêmes moments que la carte Vitale) ---

    @property
    def attestation(self) -> bool:
        if self.acte is not None:
            return bool(self.acte.attestation_droits)
        return bool(self.demande.attestation_droits_lue)

    @property
    def url_attestation(self) -> str:
        if self.acte is not None:
            return "" if self.fige else reverse("actes:journee_geste",
                                                args=[self.acte.pk, "attestation"])
        return reverse("actes:journee_attestation", args=[self.demande.pk])

    # --- Premier bilan ou renouvellement (D136) ---

    @property
    def est_bilan(self) -> bool:
        """Un bilan (pas une séance) : le choix « premier bilan / renouvellement » a un sens."""
        if self.acte is not None:
            return self.acte.type in TYPES_DE_BILAN
        nomenclature = self.demande.nomenclature_prevue
        return nomenclature is None or nomenclature.type == TypeNomenclature.BILAN

    @property
    def type_bilan(self) -> str:
        if self.acte is not None:
            return self.acte.type
        return self.demande.type_bilan_prevu or TypeActe.BILAN_INITIAL

    @property
    def choix_type_bilan(self) -> list[tuple[str, str, bool]]:
        """(valeur, libellé, choisi) : « Premier bilan », « Renouvellement »."""
        if not self.est_bilan:
            return []
        return [(valeur, libelle, valeur == self.type_bilan) for valeur, libelle in TYPES_BILAN]

    @property
    def url_type_bilan(self) -> str:
        if not self.est_bilan:
            return ""
        if self.acte is not None:
            return "" if self.fige else reverse("actes:journee_geste",
                                                args=[self.acte.pk, "type-bilan"])
        return reverse("actes:journee_type_bilan", args=[self.demande.pk])

    # --- Acte ---

    @property
    def fige(self) -> bool:
        return bool(self.acte is not None and self.acte.est_fige)

    @property
    def annule(self) -> bool:
        return bool(self.acte is not None and self.acte.realisation != Realisation.REALISE)

    @property
    def non_realise(self) -> str:
        """« annulé » ou « manqué » pour un acte non réalisé, sinon vide."""
        return self.acte.get_realisation_display().lower() if self.annule else ""

    @property
    def url_realisation(self) -> str:
        if self.acte is None or self.fige:
            return ""
        return reverse("actes:journee_geste", args=[self.acte.pk, "bilan-fait"])

    @property
    def sans_ordonnance(self) -> bool:
        """Acte déjà enregistré en accès direct (historique) : pas d'ordonnance attendue."""
        return bool(self.acte is not None
                    and self.acte.base_prise_en_charge == BasePriseEnCharge.ACCES_DIRECT)

    # --- Ordonnance ---

    @property
    def photo(self) -> bool:
        """Ordonnance scannée d'un bilan vide, en attente du patient."""
        return bool(self.a_identifier and self.demande.photo_ordonnance_id)

    @property
    def ordonnance_manquante(self) -> bool:
        return not (self.ordonnance is not None or self.photo or self.sans_ordonnance
                    or self.annule)

    @property
    def etat_ordonnance(self) -> str:
        if self.ordonnance is None:
            return ""
        return dem.EtatOrdonnanceDemande.LIBELLES[dem.etat_ordonnance(None, self.ordonnance)]

    @property
    def url_ordonnance(self) -> str:
        """Ordonnance reçue : sa fiche. Patient connu : la capture existante pour ce patient
        (et cet acte) ; photographiée avant l'acte, elle va d'office à la demande (D24) puis
        à l'acte quand le bilan commence. Bilan vide : l'écran de scan de la journée."""
        if self.ordonnance is not None:
            return _url_ou_vide("ordonnances:fiche", self.ordonnance.pk)
        if self.fige or self.sans_ordonnance:
            return ""
        if self.a_identifier:
            return reverse("actes:journee_scanner", args=[self.demande.pk])
        capture = _url_ou_vide("ordonnances:nouvelle")
        if not capture:
            return ""
        parametres = {"patient": self.patient.pk}
        if self.acte is not None:
            parametres["acte"] = self.acte.pk
        return f"{capture}?{urlencode(parametres)}"

    # --- Bilan (D88 : l'état découle du compte rendu) ---

    @property
    def etat_bilan(self) -> str:
        if self.acte is None:
            return A_COMMENCER
        if self.annule:
            return ANNULE
        from apps.bilans.services import est_acte_de_bilan

        if not est_acte_de_bilan(self.acte):
            return SEANCE
        if self.bilan is None:
            return A_REDIGER
        return EN_COURS if self.bilan.est_brouillon else TERMINE

    @property
    def libelle_bilan(self) -> str:
        texte = LIBELLES_BILAN[self.etat_bilan]
        if self.etat_bilan == TERMINE and self.bilan.statut == "envoye":
            texte += " et envoyé"
        return texte

    @property
    def termine(self) -> bool:
        return self.etat_bilan == TERMINE

    @property
    def type_a_choisir(self) -> bool:
        return self.acte is None and self.demande.nomenclature_prevue_id is None

    @property
    def types_bilan(self):
        """Types proposés quand la demande n'a pas encore de type (D88 : rien d'office)."""
        return list(jour_j.types_de_bilan()) if self.type_a_choisir else []

    @property
    def url_commencer(self) -> str:
        if self.acte is not None or self.a_identifier:
            return ""
        return reverse("actes:journee_commencer", args=[self.demande.pk])

    @property
    def url_saisir(self) -> str:
        return reverse("actes:journee_saisir", args=[self.demande.pk]) \
            if self.a_identifier else ""

    @property
    def url_compte_rendu(self) -> str:
        if self.acte is None or self.etat_bilan in (SEANCE, ANNULE):
            return ""
        return _url_ou_vide("bilans:acte", self.acte.pk)

    @property
    def libelle_compte_rendu(self) -> str:
        return {A_REDIGER: "Commencer le compte rendu", EN_COURS: "Reprendre le bilan",
                TERMINE: "Voir le compte rendu"}.get(self.etat_bilan, "Ouvrir le compte rendu")

    @property
    def url_acte(self) -> str:
        return reverse("actes:acte", args=[self.acte.pk]) if self.acte is not None else ""

    @property
    def url_demande(self) -> str:
        return reverse("actes:demande", args=[self.demande.pk]) if self.demande else ""


def _ordonnances_des_actes(actes) -> dict[int, object]:
    """Acte → dernière ordonnance rattachée (lecture seule de ``apps.ordonnances``)."""
    from apps.ordonnances.models import Ordonnance

    dernieres: dict[int, int] = {}
    lien = Ordonnance.actes.through
    for acte_id, ordonnance_id in lien.objects.filter(
            acte_id__in=[a.pk for a in actes]).values_list("acte_id", "ordonnance_id"):
        dernieres[acte_id] = max(ordonnance_id, dernieres.get(acte_id, 0))
    objets = Ordonnance.objects.in_bulk(set(dernieres.values()))
    return {acte_id: objets[pk] for acte_id, pk in dernieres.items() if pk in objets}


def _bilans_des_actes(actes) -> dict[int, object]:
    from apps.bilans.models import Bilan

    return {b.acte_id: b for b in Bilan.objects.filter(acte_id__in=[a.pk for a in actes])}


def _relire_acte(pk: int) -> Acte:
    return Acte.objects.select_related("patient", "visite__lieu").get(pk=pk)


def _completer_demande(carte: Carte) -> Carte:
    """Fiches à relire et lecture en attente d'un bilan vide."""
    if not carte.a_identifier:
        return carte
    from apps.assistant.models import STATUTS_OUVERTS, DemandeIA
    from apps.referentiels import fiches_proposees as fiches

    carte.fiches = [(p.libelle, fiches.url_relecture(p))
                    for p in fiches.ouvertes(objet=carte.demande)]
    carte.lecture_en_attente = DemandeIA.objects.filter(
        competence=lecture.CODE, objet_type=Demande._meta.label_lower,
        objet_id=carte.demande.pk, statut__in=STATUTS_OUVERTS).exists()
    return carte


def _numero(demande: Demande) -> int:
    """Rang du bilan vide dans sa visite (« Bilan 2 »)."""
    if demande.visite_id is None:
        return 0
    ids = list(Demande.objects.filter(visite_id=demande.visite_id,
                                      statut=StatutDemande.PLANIFIEE, acte__isnull=True,
                                      patient__isnull=True).order_by("pk")
               .values_list("pk", flat=True))
    return ids.index(demande.pk) + 1 if demande.pk in ids else 0


def carte_acte(acte: Acte, **extra) -> Carte:
    return Carte(acte.visite, acte=acte, ordonnance=_ordonnances_des_actes([acte]).get(acte.pk),
                 bilan=_bilans_des_actes([acte]).get(acte.pk), **extra)


def carte_demande(demande: Demande, **extra) -> Carte:
    extra.setdefault("numero", _numero(demande))
    return _completer_demande(Carte(demande.visite, demande=demande,
                                    ordonnance=dem.ordonnance_courante(demande), **extra))


def cartes_de(visite: Visite) -> list[Carte]:
    """Bilans prévus : actes de la visite, puis demandes planifiées sans acte (sauf si le
    patient a déjà un acte dans cette visite). Patients connus par nom, puis bilans vides
    dans l'ordre (« Bilan 1 », « Bilan 2 »…)."""
    actes = list(Acte.objects.filter(visite=visite).select_related("patient", "visite__lieu"))
    ordonnances = _ordonnances_des_actes(actes)
    bilans = _bilans_des_actes(actes)
    connus = [Carte(visite, acte=a, ordonnance=ordonnances.get(a.pk), bilan=bilans.get(a.pk))
              for a in actes]
    avec_acte = {a.patient_id for a in actes}
    vides = []
    for demande in (Demande.objects.filter(visite=visite, statut=StatutDemande.PLANIFIEE,
                                           acte__isnull=True)
                    .select_related("patient", "visite__lieu").order_by("pk")):
        # DÉCISION PROVISOIRE : un patient qui a déjà un acte dans la visite n'apparaît
        # qu'une fois (sa demande restée planifiée se règle depuis la fiche visite).
        if demande.patient_id is not None and demande.patient_id in avec_acte:
            continue
        if demande.patient_id is None:
            vides.append(demande)
        else:
            connus.append(Carte(visite, demande=demande,
                                ordonnance=dem.ordonnance_courante(demande)))
    connus.sort(key=lambda c: (c.nom.casefold(), c.cle))
    return connus + [_completer_demande(Carte(visite, demande=d, numero=rang,
                                              ordonnance=dem.ordonnance_courante(d)))
                     for rang, d in enumerate(vides, start=1)]


def _nombre(n: int, singulier: str, pluriel: str) -> str:
    return f"{n} {singulier if n < 2 else pluriel}"


def bilans_prevus(cartes: list[Carte]) -> int:
    return sum(not c.annule for c in cartes)


def resume(cartes: list[Carte]) -> str:
    """« 3 bilans · 1 terminé · 1 en cours · 2 ordonnances manquantes »."""
    morceaux = [_nombre(bilans_prevus(cartes), "bilan", "bilans"),
                _nombre(sum(c.termine for c in cartes), "terminé", "terminés")]
    en_cours = sum(c.etat_bilan in (EN_COURS, A_REDIGER) for c in cartes)
    if en_cours:
        morceaux.append(f"{en_cours} en cours")
    morceaux.append(_nombre(sum(c.ordonnance_manquante for c in cartes),
                            "ordonnance manquante", "ordonnances manquantes"))
    return " · ".join(morceaux)


def _patients_a_ajouter(visite: Visite, cartes: list[Carte], recherche: str = "") -> dict:
    """Patients du lieu d'abord ; les autres seulement sur recherche. Ceux déjà sur la
    liste de la visite sont écartés."""
    deja = [c.patient.pk for c in cartes if c.patient is not None]
    mots = recherche.split()
    du_lieu = f.patients_possibles(visite.lieu).exclude(pk__in=deja)
    for mot in mots:
        du_lieu = du_lieu.filter(Q(nom__icontains=mot) | Q(prenom__icontains=mot))
    autres = []
    if mots:
        qs = (Patient.objects.filter(archive_le__isnull=True).exclude(pk__in=deja)
              .exclude(lieu_de_vie=visite.lieu).select_related("lieu_de_vie"))
        for mot in mots:
            qs = qs.filter(Q(nom__icontains=mot) | Q(prenom__icontains=mot))
        autres = list(qs.order_by("nom", "prenom")[:PATIENTS_PROPOSES])
    return {"du_lieu": list(du_lieu[:PATIENTS_PROPOSES]), "autres": autres,
            "recherche": recherche}


# --- Bloc « Aujourd'hui » de l'accueil ----------------------------------------------------------


@dataclass(frozen=True)
class VisiteDuJour:
    visite: Visite
    bilans: int
    termines: int
    url: str

    @property
    def demi_journee(self) -> str:
        return self.visite.get_demi_journee_display() if self.visite.demi_journee else ""


def visites_du_jour(jour: date | None = None) -> list[VisiteDuJour]:
    """Visites du jour pour le bloc « Aujourd'hui » de l'accueil (D75) : lieu,
    demi-journée, nombre de bilans prévus et lien vers « Ma journée »."""
    jour = jour or horloge.aujourdhui()
    resultat = []
    for visite in (Visite.objects.filter(date=jour).select_related("lieu")
                   .order_by("demi_journee", "lieu__nom_affichage", "pk")):
        cartes = cartes_de(visite)
        resultat.append(VisiteDuJour(
            visite, bilans_prevus(cartes), sum(c.termine for c in cartes),
            f"{reverse('actes:journee', args=[jour])}#visite-{visite.pk}"))
    # Le matin d'abord, puis l'après-midi, puis les visites sans moment précisé.
    ordre = {DemiJournee.MATIN: 0, DemiJournee.APRES_MIDI: 1, DemiJournee.SANS: 2}
    return sorted(resultat, key=lambda v: ordre.get(v.visite.demi_journee, 3))


# --- Page -----------------------------------------------------------------------------------


def _contexte_page(jour: date, fenetre=None) -> dict:
    aujourd_hui = horloge.aujourdhui()
    types = list(jour_j.types_de_bilan())
    blocs = []
    for visite in (Visite.objects.filter(date=jour).select_related("lieu")
                   .order_by("lieu__nom_affichage", "pk")):
        cartes = cartes_de(visite)
        blocs.append({"visite": visite, "cartes": cartes, "resume": resume(cartes),
                      **_patients_a_ajouter(visite, cartes)})
    return {
        "jour": jour,
        "aujourd_hui": aujourd_hui,
        "est_aujourdhui": jour == aujourd_hui,
        "url_veille": url_journee(jour - timedelta(days=1)),
        "url_lendemain": url_journee(jour + timedelta(days=1)),
        "url_aujourdhui": reverse("actes:journee"),
        "url_creer_visite": f"{reverse('actes:visites')}?{urlencode({'jour': jour.isoformat()})}",
        "blocs": blocs,
        "types_bilan": types,
        # Décision D136 : « Premier bilan » ou « Renouvellement », rien de coché d'office.
        "types_bilan_prevus": TYPES_BILAN,
        "fenetre": fenetre,
        # Bouton « Lire une page de l'agenda » : seulement si l'assistant est allumé (D60).
        "assistant_agenda": _assistant_actif(),
    }


def _assistant_actif() -> bool:
    from apps.assistant import services as assistant

    return assistant.actif()


@require_GET
def journee(request, jour: date | None = None):
    jour = jour or horloge.aujourdhui()
    return render(request, "actes/journee.html", _contexte_page(jour))


# --- Réponses des gestes ----------------------------------------------------------------------


def _est_htmx(request) -> bool:
    return request.headers.get("HX-Request") == "true"


def _repondre(request, carte: Carte, status: int = 200, *, fenetre=None) -> HttpResponse:
    """HTMX : la carte, le résumé de la visite et la zone de la fenêtre (hors bande).
    Sans HTMX (navigateur sans script) : retour à la page du jour."""
    if not _est_htmx(request):
        if carte.etat == "erreur" and carte.message:
            messages.error(request, carte.message)
        return redirect(url_journee(carte.visite.date, carte.cle))
    morceaux = [render_to_string("actes/_journee_carte.html", {"carte": carte}, request=request),
                render_to_string("actes/_journee_resume.html", {
                    "visite": carte.visite, "resume": resume(cartes_de(carte.visite)),
                    "oob": True}, request=request),
                render_to_string("referentiels/_zone_fenetre.html",
                                 {"fenetre": fenetre, "oob": True}, request=request)]
    return HttpResponse("".join(morceaux), status=status)


def _modifier_acte(request, acte: Acte, champ: str, nouvelle) -> HttpResponse:
    """Toujours par ``services.enregistrer_acte`` (validation et recalcul)."""
    if acte.est_fige:
        return _repondre(request, carte_acte(acte, etat="erreur", message=MESSAGE_ACTE_FIGE), 409)
    if getattr(acte, champ) == nouvelle:
        return _repondre(request, carte_acte(acte, etat="ok"))
    pk = acte.pk
    circuit_avant = acte.circuit
    setattr(acte, champ, nouvelle)
    try:
        with transaction.atomic():
            acte = enregistrer_acte(acte)
            tracer("modification", acte, utilisateur=request.user, champ=champ,
                   ecran="journee")
            if acte.circuit != circuit_avant:
                tracer("circuit_acte", acte, utilisateur=request.user, de=circuit_avant,
                       vers=acte.circuit)
            if champ == "realisation":
                _synchroniser_taches_bilan(acte)
    except ValidationError as erreur:
        status = 409 if getattr(erreur, "code", None) == CODE_ACTE_FIGE else 422
        return _repondre(request, carte_acte(_relire_acte(pk), etat="erreur",
                                             message=" ".join(erreur.messages)), status)
    except (FaitsIncoherents, AucuneGrilleEnVigueur, LookupError) as erreur:
        return _repondre(request, carte_acte(_relire_acte(pk), etat="erreur",
                                             message=str(erreur)), 422)
    logger.info("journee_geste acte=%s champ=%s", acte.pk, champ)
    return _repondre(request, carte_acte(_relire_acte(acte.pk), etat="ok"))


def _synchroniser_taches_bilan(acte: Acte) -> None:
    """Un bilan annulé n'a plus de compte rendu à rédiger (et l'inverse)."""
    from apps.bilans import services as bilans

    bilans.synchroniser_taches(acte)


@require_POST
def geste_acte(request, pk: int, geste: str):
    """« Carte Vitale lue », « Attestation de droits », « Annuler / rétablir ce bilan » sur
    un acte : la valeur voulue est envoyée (« 1 » ou « 0 »), ce qui rend le geste sans
    effet s'il est répété. « Premier bilan / Renouvellement » (D136) : la valeur est le
    type voulu de l'acte (montant recalculé)."""
    champ = GESTES.get(geste)
    if champ is None:
        raise Http404("Geste inconnu.")
    acte = get_object_or_404(Acte.objects.select_related("patient", "visite__lieu"), pk=pk)
    if champ == "type":
        return _changer_type_bilan(request, acte, request.POST.get("valeur"))
    voulu = request.POST.get("valeur") == "1"
    if champ == "realisation":
        if voulu:
            nouvelle = Realisation.REALISE
        elif acte.realisation == Realisation.REALISE:
            # Bilan commencé par erreur : l'acte est noté « annulé » (rien n'est facturé) ;
            # on ne supprime jamais un acte.
            nouvelle = Realisation.ANNULE
        else:
            nouvelle = acte.realisation
    else:
        nouvelle = voulu
    return _modifier_acte(request, acte, champ, nouvelle)


def _demande_de_la_journee(pk: int) -> Demande:
    return get_object_or_404(Demande.objects.select_related("patient", "visite__lieu", "acte"),
                             pk=pk)


def _demande_close(request, demande: Demande) -> HttpResponse:
    messages.error(request, "Cette demande n'est plus planifiée : ouvrez-la pour voir où "
                            "elle en est.")
    cible = reverse("actes:demande", args=[demande.pk])
    if _est_htmx(request):
        reponse = HttpResponse(status=200)
        reponse["HX-Redirect"] = cible
        return reponse
    return redirect(cible)


def _changer_type_bilan(request, acte: Acte, voulu) -> HttpResponse:
    """D136 : « Premier bilan » ou « Renouvellement » sur un acte de bilan (pas une séance)."""
    if voulu not in TYPES_DE_BILAN or acte.type not in TYPES_DE_BILAN:
        return _repondre(request, carte_acte(acte, etat="erreur",
                                             message=jour_j.MESSAGE_TYPE_BILAN), 422)
    return _modifier_acte(request, acte, "type", voulu)


def _piece_demande(request, pk: int, piece: str) -> HttpResponse:
    """Pièce notée avant que le bilan commence (carte Vitale D88, attestation D137) : sur
    la demande, reportée sur l'acte à sa création. Bilan déjà commencé : sur l'acte."""
    demande = _demande_de_la_journee(pk)
    voulu = request.POST.get("valeur") == "1"
    if demande.acte_id is not None:
        champ_acte = jour_j.PIECES[piece][1]
        return _modifier_acte(request, _relire_acte(demande.acte_id), champ_acte, voulu)
    if demande.visite is None or demande.statut != StatutDemande.PLANIFIEE:
        return _demande_close(request, demande)
    try:
        demande = jour_j.noter_piece(demande, piece, voulu, request.user)
    except dem.DemandeInvalide as erreur:
        return _repondre(request, carte_demande(demande, etat="erreur", message=str(erreur)),
                         422)
    logger.info("journee_piece demande=%s piece=%s", demande.pk, piece)
    return _repondre(request, carte_demande(_demande_de_la_journee(pk), etat="ok"))


@require_POST
def vitale_demande(request, pk: int):
    """« Carte Vitale lue » avant que le bilan commence (D88)."""
    return _piece_demande(request, pk, "carte_vitale")


@require_POST
def attestation_demande(request, pk: int):
    """« Attestation de droits » avant que le bilan commence (D137), comme la carte Vitale."""
    return _piece_demande(request, pk, "attestation")


@require_POST
def type_bilan_demande(request, pk: int):
    """« Premier bilan » ou « Renouvellement » d'un bilan pas encore commencé (D136), d'un
    toucher sur la carte. Bilan déjà commencé : le type de l'acte change (montant
    recalculé)."""
    demande = _demande_de_la_journee(pk)
    voulu = request.POST.get("valeur")
    if demande.acte_id is not None:
        return _changer_type_bilan(request, _relire_acte(demande.acte_id), voulu)
    if demande.visite is None or demande.statut != StatutDemande.PLANIFIEE:
        return _demande_close(request, demande)
    try:
        jour_j.fixer_type_bilan(demande, voulu, request.user)
    except dem.DemandeInvalide as erreur:
        return _repondre(request, carte_demande(demande, etat="erreur", message=str(erreur)),
                         422)
    logger.info("journee_type_bilan demande=%s", demande.pk)
    return _repondre(request, carte_demande(_demande_de_la_journee(pk), etat="ok"))


def _fenetre_commencer(request, demande: Demande, entites) -> dict:
    return fenetre_entite(
        patient_designation=demande.patient.reference, lieu=demande.visite.lieu,
        entites=entites, action=reverse("actes:journee_commencer", args=[demande.pk]),
        champs=champs_a_reposter(request.POST), annuler_url=url_journee(demande.visite.date),
        annuler_libelle="Annuler : le bilan n'est pas commencé")


def _ouvrir_le_bilan(request, acte: Acte) -> HttpResponse:
    """Après « Commencer le bilan » : le formulaire du compte rendu (une séance : l'acte)."""
    cible = (_url_ou_vide("bilans:acte", acte.pk)
             if _carte_est_bilan(acte) else reverse("actes:acte", args=[acte.pk]))
    cible = cible or reverse("actes:acte", args=[acte.pk])
    if _est_htmx(request):
        reponse = HttpResponse(status=200)
        reponse["HX-Redirect"] = cible
        return reponse
    return redirect(cible)


def _carte_est_bilan(acte: Acte) -> bool:
    from apps.bilans.services import est_acte_de_bilan

    return est_acte_de_bilan(acte)


def _commencer(request, demande: Demande) -> HttpResponse:
    """Crée l'acte et le compte rendu (``jour_j.commencer``) ; sur un site à plusieurs
    entités, la fenêtre de choix s'ouvre d'abord (D12) et son choix revient ici."""
    if demande.acte_id is not None:
        return _ouvrir_le_bilan(request, _relire_acte(demande.acte_id))
    if demande.visite is None or demande.statut != StatutDemande.PLANIFIEE:
        return _demande_close(request, demande)
    if demande.patient is None:
        messages.error(request, "Indiquez d'abord le patient de ce bilan.")
        return redirect(url_journee(demande.visite.date, f"demande-{demande.pk}"))
    retour = url_journee(demande.visite.date, f"demande-{demande.pk}")
    try:
        if request.POST.get("nomenclature") or demande.nomenclature_prevue_id is None:
            demande = jour_j.fixer_type(
                demande, jour_j.type_de_bilan(request.POST.get("nomenclature")), request.user)
            demande = _demande_de_la_journee(demande.pk)
    except dem.DemandeInvalide as erreur:
        messages.error(request, str(erreur))
        return redirect(retour)
    patient = demande.patient
    a_proposer = entites_a_choisir(patient, demande.visite.lieu)
    entite = entite_postee(request.POST, demande.visite.lieu) if a_proposer else None
    if a_proposer and entite is None:
        return render(request, "actes/journee.html", _contexte_page(
            demande.visite.date, fenetre=_fenetre_commencer(request, demande, a_proposer)))
    try:
        with transaction.atomic():
            if entite is not None:
                rattacher_entite(patient, entite, request.user)
            acte = jour_j.commencer(demande, request.user)
    except jour_j.ERREURS_METIER as erreur:
        messages.error(request, jour_j.message_erreur(erreur))
        return redirect(retour)
    logger.info("journee_bilan_commence demande=%s acte=%s", demande.pk, acte.pk)
    return _ouvrir_le_bilan(request, acte)


@require_POST
def commencer(request, pk: int):
    """« Commencer le bilan » : acte (réalisé, carte Vitale reportée, ordonnance déjà reçue
    rattachée) et compte rendu créés, puis le formulaire du bilan s'ouvre."""
    return _commencer(request, _demande_de_la_journee(pk))


# --- Bilan vide : scanner l'ordonnance --------------------------------------------------------


def scanner(request, pk: int):
    """Ordonnance d'un bilan : photo par la caméra ou fichier (même capture que l'écran
    des ordonnances). Patient à identifier : la photo est gardée sur la demande et lue par
    l'assistant dès qu'il est joignable. Patient connu : import habituel."""
    if request.method not in ("GET", "POST"):
        return HttpResponse(status=405)
    demande = _demande_de_la_journee(pk)
    retour = (url_journee(demande.visite.date, f"demande-{demande.pk}")
              if demande.visite_id else reverse("actes:demande", args=[demande.pk]))
    form = f.OrdonnanceDemandeForm(request.POST or None, request.FILES or None)
    status = 422 if request.method == "POST" else 200
    if request.method == "POST":
        if form.is_valid():
            try:
                jour_j.garder_photo(demande, form.contenu, extension=form.extension,
                                    utilisateur=request.user)
            except dem.DemandeInvalide as erreur:
                form.add_error(None, str(erreur))
            except Exception as erreur:  # jamais d'écran sans issue (retours du 22/11/2026)
                from apps.ordonnances.views import MESSAGE_ERREUR_CAPTURE, noter_erreur_capture

                noter_erreur_capture(request, erreur)
                form.add_error(None, MESSAGE_ERREUR_CAPTURE)
                status = 500
            else:
                if demande.patient_id is not None:
                    messages.success(request, "Ordonnance rangée dans le dossier du patient.")
                elif _assistant_actif():
                    messages.success(request, "Ordonnance gardée. L'assistant la lira dès "
                                              "qu'il sera joignable et préparera la fiche du "
                                              "patient à relire. Vous pouvez aussi saisir le "
                                              "patient tout de suite.")
                else:
                    messages.success(request, "Ordonnance gardée. Saisissez le patient : elle "
                                              "ira dans son dossier.")
                return redirect(retour)
    return render(request, "actes/journee_scanner.html", {
        "demande": demande, "form": form, "retour": retour,
        "carte": carte_demande(demande) if demande.acte_id is None and demande.visite_id
        else None,
    }, status=status)


# --- Bilan vide : saisir le patient ------------------------------------------------------------


class SaisiePatientForm(forms.Form):
    nom = forms.CharField(label="Nom", max_length=120,
                          error_messages={"required": "Indiquez le nom du patient."})
    prenom = forms.CharField(label="Prénom", max_length=120,
                             error_messages={"required": "Indiquez le prénom du patient."})
    date_naissance = forms.DateField(
        label="Date de naissance", required=False,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    service = forms.CharField(label="Service (facultatif)", max_length=60, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nom in ("nom", "prenom"):
            self.fields[nom].widget.attrs.update(autocomplete="off", autocapitalize="words")

    def clean_nom(self):
        return " ".join((self.cleaned_data.get("nom") or "").split())

    def clean_prenom(self):
        return " ".join((self.cleaned_data.get("prenom") or "").split())

    def clean_date_naissance(self):
        jour = self.cleaned_data.get("date_naissance")
        if jour is not None and jour >= horloge.aujourdhui():
            raise forms.ValidationError("La date de naissance doit être passée.")
        return jour


def homonymes(donnees: dict) -> list:
    """Patients déjà enregistrés qui pourraient être celui saisi (même recherche que la
    relecture des fiches lues par l'assistant, décision D79)."""
    from apps.referentiels import fiches_proposees as fiches

    naissance = donnees.get("date_naissance")
    return fiches.homonymes_patient({
        "nom": donnees.get("nom"), "prenom": donnees.get("prenom"),
        "date_naissance": naissance.isoformat() if naissance else ""})


def saisir(request, pk: int):
    """« Saisir le patient » d'un bilan vide, sans attendre l'assistant : nom, prénom, date
    de naissance → homonymes déjà enregistrés → « C'est cette personne » ou « Créer la
    fiche » → le patient devient celui de la demande, l'acte et le compte rendu sont créés
    et le formulaire du bilan s'ouvre. Une ordonnance déjà scannée va dans son dossier."""
    if request.method not in ("GET", "POST"):
        return HttpResponse(status=405)
    demande = _demande_de_la_journee(pk)
    if demande.patient_id is not None or demande.acte_id is not None:
        if demande.visite_id and demande.statut == StatutDemande.PLANIFIEE:
            messages.info(request, "Le patient de ce bilan est déjà indiqué.")
            return redirect(url_journee(demande.visite.date, f"demande-{demande.pk}"))
        return redirect("actes:demande", pk=demande.pk)
    if demande.visite is None or demande.statut != StatutDemande.PLANIFIEE:
        return _demande_close(request, demande)
    form = SaisiePatientForm(request.POST or None)
    trouves = []
    if request.method == "POST" and form.is_valid():
        donnees = form.cleaned_data
        trouves = homonymes(donnees)
        repris = _entier(request.POST.get("reprendre"))
        patient = None
        if repris is not None:
            patient = next((h.objet for h in trouves if h.objet.pk == repris), None)
            if patient is None:
                form.add_error(None, "Cette fiche n'est plus disponible : choisissez-en une "
                                     "autre, ou créez la fiche.")
        elif request.POST.get("creer") == "1" or not trouves:
            try:
                with transaction.atomic():
                    patient = dem.creer_patient(
                        nom=donnees["nom"], prenom=donnees["prenom"],
                        date_naissance=donnees["date_naissance"], lieu=demande.visite.lieu,
                        service=donnees["service"],
                        utilisateur=request.user)
            except ValidationError as erreur:
                form.add_error(None, " ".join(erreur.messages))
        if patient is not None:
            try:
                dem.identifier_patient(demande, patient, request.user)
            except (dem.DemandeInvalide, ValidationError) as erreur:
                form.add_error(None, jour_j.message_erreur(erreur))
            else:
                logger.info("journee_patient_saisi demande=%s patient=%s repris=%s",
                            demande.pk, patient.pk, repris is not None)
                demande = _demande_de_la_journee(demande.pk)
                if demande.acte_id is not None:  # préparé d'office (ordonnance scannée)
                    return _ouvrir_le_bilan(request, _relire_acte(demande.acte_id))
                return _commencer(request, demande)
    return render(request, "actes/journee_patient.html", {
        "demande": demande, "form": form, "homonymes": trouves,
        "carte": carte_demande(demande),
        "retour": url_journee(demande.visite.date, f"demande-{demande.pk}"),
    }, status=422 if form.is_bound and form.errors else 200)


# --- Ajouter un bilan à la visite ----------------------------------------------------------------


@require_GET
def patients(request, pk: int):
    """Fragment HTMX : patients à ajouter (du lieu d'abord, puis les autres)."""
    visite = get_object_or_404(Visite.objects.select_related("lieu"), pk=pk)
    recherche = request.GET.get("q", "")[:100]
    return render(request, "actes/_journee_patients.html", {
        "visite": visite, **_patients_a_ajouter(visite, cartes_de(visite), recherche)})


@require_POST
def ajouter_bilan(request, pk: int):
    """« + Ajouter un bilan » : le type de bilan (D88) et « premier bilan » ou
    « renouvellement » (D136) sont demandés à chaque fois, rien n'est choisi d'office ;
    patient connu choisi dans la liste, ou bilan vide (patient à identifier)."""
    visite = get_object_or_404(Visite.objects.select_related("lieu"), pk=pk)
    retour = url_journee(visite.date)
    try:
        nomenclature = jour_j.type_de_bilan(request.POST.get("nomenclature"))
        type_bilan = jour_j.type_bilan_choisi(request.POST.get("type_bilan"))
    except dem.DemandeInvalide as erreur:
        messages.error(request, f"{erreur} Le bilan n'est pas ajouté.")
        return redirect(f"{retour}#visite-{visite.pk}")
    patient = None
    if request.POST.get("patient"):
        patient = Patient.objects.filter(pk=_entier(request.POST.get("patient")),
                                         archive_le__isnull=True).first()
        if patient is None:
            messages.error(request, "Choisissez un patient dans la liste.")
            return redirect(retour)
        for carte in cartes_de(visite):
            if carte.patient is not None and carte.patient.pk == patient.pk:
                messages.info(request, f"{patient.reference} est déjà sur la liste de cette "
                                       "visite.")
                return redirect(url_journee(visite.date, carte.cle))
    try:
        demande = jour_j.ajouter_bilan(visite, nomenclature, patient=patient,
                                       type_bilan=type_bilan, utilisateur=request.user)
    except jour_j.ERREURS_METIER as erreur:
        messages.error(request, jour_j.message_erreur(erreur))
        return redirect(retour)
    if patient is not None:
        messages.success(request, f"{patient.reference} ajouté(e) à la visite. Touchez "
                                  "« Commencer le bilan » le moment venu.")
    else:
        messages.success(request, "Bilan ajouté. Scannez l'ordonnance ou saisissez le patient.")
    return redirect(url_journee(visite.date, f"demande-{demande.pk}"))
