"""Écrans du lot 5 « Ordonnances » (brief §1, §3, §6.3, §6.11 « Tâche d'appel » et
« Médecins à appeler », §7 « Contrôle des ordonnances », §12 ligne 5).

Aucune règle ici : capture, contrôle, demandes, envois et suivi passent par
``services``, ``demandes`` et ``apps.documents.envois``.

- Capture : photo par la caméra ou pièce jointe, rangée telle quelle
  (``services.importer_ordonnance``) ; le scan d'origine n'est jamais modifié. L'image
  redressée pour Soins 2000 est un document distinct (``services.enregistrer_export``).
- Contrôle : chaque case s'enregistre seule, champ par champ (``update_fields`` : un
  ``save()`` complet depuis une instance périmée écraserait le résultat du contrôle) ;
  le verdict n'est posé que par ``services.controler``.
- Demandes aux médecins : courrier composé en lecture seule ; rien ne part sans aperçu
  ni « Confirmer et envoyer ». Sans e-mail ni Apicrypt, fiche d'appel ; l'adresse saisie
  pendant l'appel prépare l'envoi « à confirmer » (signal du service), jamais plus.
- Suivi : l'application propose la facture totale au payeur ; elle ne bascule qu'après
  confirmation explicite, acte par acte.

Aucune vue de suppression. Journaux techniques : identifiants seulement.
"""
from __future__ import annotations

import logging

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import NoReverseMatch, reverse
from django.utils.http import urlencode
from django.utils.safestring import mark_safe
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.actes.models import Acte, CircuitFacturation
from apps.assistant import services as assistant
from apps.documents import envois
from apps.documents.models import CanalEnvoi, Document, Envoi, StatutEnvoi
from apps.documents.pdf import ErreurPDF
from apps.documents.stockage import DocumentAltere, ouvrir
from apps.referentiels import annuaire
from apps.referentiels.models import Contact, Lieu, Patient, TypeContact
from apps.socle import horloge
from apps.socle.journal import tracer
from apps.socle.models import Journal, Tache
from connecteurs.base import ConnecteurReelIndisponible
from connecteurs.ia import TYPES_IMAGES
from regles import demandes_medecin as regles_demandes
from regles.demandes_medecin import ActionDemande
from regles.ordonnances import libelle as libelle_non_conformite

from . import ald_fiche, demandes
from . import forms as f
from . import ia, services
from .apps import CHAMPS_PARAMETRES
from .models import (
    LIBELLES_CANAUX,
    STATUTS_OUVERTS,
    DemandeMedecin,
    Ordonnance,
    ParametresOrdonnances,
    PointDemande,
    StatutDemande,
    Verdict,
)

logger = logging.getLogger("ortho.ordonnances")

PATIENTS_AFFICHES = 30
DEMANDES_CLOSES_AFFICHEES = 50
MEDECINS_SANS_ADELI_AFFICHES = 50

# Erreurs « métier » attendues des services de demandes : affichées, jamais en 500.
ERREURS_DEMANDE = (
    demandes.DemandeInvalide, demandes.ParametresIncomplets, regles_demandes.ModeleInvalide,
    regles_demandes.RienADemander, envois.ErreurEnvoi, DocumentAltere, ErreurPDF,
)


def _url_ou_vide(nom: str, *args) -> str:
    """URL d'un autre module s'il existe, sinon chaîne vide (écrans livrés en parallèle)."""
    try:
        return reverse(nom, args=args)
    except NoReverseMatch:
        return ""


def _libelles(valeurs) -> list[str]:
    return [libelle_non_conformite(v) for v in valeurs or ()]


def _entier(valeur) -> int | None:
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return None


# --- Tâches : écran où elles se règlent ---------------------------------------------


def _relier_taches() -> None:
    """Renseigne l'écran cible des tâches ouvertes par les services d'ordonnances, qui
    n'en posent pas (brief §6.11 « Chaque tâche ouvre l'écran où elle se règle »).

    # DÉCISION PROVISOIRE : complété ici, à l'affichage des listes, faute d'URL connue
    # des services ; à déplacer dans les services quand ils sauront les écrans.
    """
    ouvertes = Tache.objects.filter(statut=Tache.Statut.A_FAIRE, url_cible="")
    for tache in ouvertes.filter(objet_type="ordonnances.demandemedecin"):
        tache.url_cible = reverse("ordonnances:demande", args=[tache.objet_id])
        tache.save(update_fields=["url_cible"])
    for tache in ouvertes.filter(objet_type="ordonnances.ordonnance"):
        tache.url_cible = reverse("ordonnances:fiche", args=[tache.objet_id])
        tache.save(update_fields=["url_cible"])
    for tache in ouvertes.filter(objet_type="actes.acte", type=Tache.Type.ORDONNANCE,
                                 cle__startswith="ordonnance:acte:"):
        acte = Acte.objects.filter(pk=tache.objet_id).only("pk", "patient_id").first()
        if acte is None:
            continue
        if tache.cle.endswith(":prescripteur"):
            tache.url_cible = _url_ou_vide("actes:acte", acte.pk)  # prescripteur à renseigner
        elif tache.cle.endswith(":regularisation"):
            courante = services.ordonnance_courante(acte)  # en attente de la CPAM
            tache.url_cible = (reverse("ordonnances:fiche", args=[courante.pk])
                               if courante is not None else "")
        else:
            tache.url_cible = (reverse("ordonnances:nouvelle") + "?"
                               + urlencode({"patient": acte.patient_id, "acte": acte.pk}))
        if not tache.url_cible:
            continue
        tache.save(update_fields=["url_cible"])


# --- Ordonnances à traiter -----------------------------------------------------------


def _filtre_lieu(request):
    pk = _entier(request.GET.get("lieu"))
    return Lieu.objects.filter(pk=pk).first() if pk else None


@require_GET
def liste(request):
    """Ordonnances à contrôler, non conformes, actes en attente sans ordonnance."""
    _relier_taches()
    lieu = _filtre_lieu(request)
    remplacee = Ordonnance.objects.filter(remplace=OuterRef("pk"))
    point_actif = PointDemande.objects.filter(actif=True, ordonnance=OuterRef("pk"))
    base = Ordonnance.objects.select_related("patient__lieu_de_vie", "prescripteur")
    if lieu is not None:
        base = base.filter(Q(patient__lieu_de_vie=lieu) | Q(actes__visite__lieu=lieu)).distinct()
    a_controler = list(base.filter(verdict=Verdict.A_CONTROLER).order_by("recue_le", "pk"))
    a_corriger = list(
        base.filter(Q(verdict=Verdict.NON_CONFORME) | Q(question_ald=True))
        .exclude(Exists(remplacee))
        .annotate(en_demande=Exists(point_actif))
        .order_by("recue_le", "pk")
    )
    for o in a_corriger:
        o.libelles = _libelles(o.non_conformites)
    # Assistant : « n propositions à vérifier » ou « lecture en cours » (rien s'il est éteint).
    lectures = ia.etat_lectures(a_controler + a_corriger)
    for o in a_controler + a_corriger:
        o.ia_propositions, o.ia_en_cours = lectures.get(o.pk, (0, False))

    lien_ordonnance = Ordonnance.actes.through.objects.filter(acte_id=OuterRef("pk"))
    en_attente = demandes.actes_en_attente().annotate(a_ordonnance=Exists(lien_ordonnance))
    if lieu is not None:
        en_attente = en_attente.filter(visite__lieu=lieu)
    sans_ordonnance = list(en_attente.filter(a_ordonnance=False))
    # En attente de la CPAM : rien à demander au médecin (jamais d'antidatage).
    attente_cpam = [a.pk for a in services.actes_en_attente_cpam()]
    nb_a_demander = en_attente.filter(a_ordonnance=True).exclude(
        Exists(Ordonnance.objects.filter(actes=OuterRef("pk"), verdict=Verdict.A_CONTROLER))
    ).exclude(pk__in=attente_cpam).count()
    return render(request, "ordonnances/liste.html", {
        "onglet": "liste",
        "lieu": lieu,
        "lieux": Lieu.objects.filter(archive_le__isnull=True).order_by("nom_affichage"),
        "a_controler": a_controler,
        "a_corriger": a_corriger,
        "sans_ordonnance": sans_ordonnance,
        "nb_a_demander": nb_a_demander + len(sans_ordonnance),
        "nb_demandes_ouvertes": DemandeMedecin.objects.filter(statut__in=STATUTS_OUVERTS).count(),
    })


@require_POST
def preparer_demandes(request):
    """Un courrier par médecin, regroupant tous ses patients en attente (§6.3, §7 règle 5).
    Rien ne part : chaque demande s'envoie ensuite après aperçu et confirmation."""
    try:
        touchees = demandes.preparer_demandes(request.user)
    except ERREURS_DEMANDE as erreur:
        messages.error(request, f"Préparation impossible : {erreur}")
        return redirect("ordonnances:liste")
    _relier_taches()
    if touchees:
        messages.success(request, f"{len(touchees)} demande(s) aux médecins préparée(s) ou "
                                  "complétée(s). Rien n'est parti : vérifiez chaque courrier.")
    else:
        messages.info(request, "Aucune nouvelle demande : rien à demander aux médecins.")
    if len(touchees) == 1:
        return redirect("ordonnances:demande", pk=touchees[0].pk)
    return redirect("ordonnances:demandes")


# --- Capture ---------------------------------------------------------------------------


def _patients_trouves(recherche: str):
    qs = Patient.objects.filter(archive_le__isnull=True).select_related("lieu_de_vie")
    mots = recherche.split()
    if not mots:
        return [], 0
    for mot in mots:
        qs = qs.filter(Q(nom__icontains=mot) | Q(prenom__icontains=mot))
    qs = qs.order_by("nom", "prenom")
    return list(qs[:PATIENTS_AFFICHES]), qs.count()


@require_GET
def recherche_patients(request):
    """Fragment : patients actifs dont le nom ou le prénom correspond (HTMX)."""
    recherche = request.GET.get("q", "")[:100]
    patients, total = _patients_trouves(recherche)
    return render(request, "ordonnances/_patients_trouves.html", {
        "patients": patients, "total": total, "recherche": recherche,
        "acte_pk": _entier(request.GET.get("acte")),
    })


MESSAGE_ERREUR_CAPTURE = (
    "L'ordonnance n'a pas pu être enregistrée : le logiciel a rencontré une erreur "
    "inattendue. Rien n'a été enregistré. Choisissez de nouveau le fichier (ou reprenez la "
    "photo) et réessayez ; si l'erreur revient, l'ordonnance peut attendre. L'erreur est "
    "notée dans le rapport des problèmes.")


def noter_erreur_capture(request, erreur: BaseException) -> None:
    """Erreur imprévue pendant l'enregistrement d'une ordonnance : notée comme un incident
    (comme le ferait ``IncidentsMiddleware``), puis affichée en clair dans la page de
    capture, avec le menu et le bouton d'enregistrement, au lieu d'une page d'erreur nue
    (sans barre d'adresse ni bouton « retour » dans la fenêtre de l'application)."""
    from apps.socle.journaux import ORIGINE_PAGE, chemin_sur, noter_incident
    from apps.socle.middleware import IncidentsMiddleware

    setattr(request, IncidentsMiddleware.ATTRIBUT, True)
    correspondance = getattr(request, "resolver_match", None)
    noter_incident(ORIGINE_PAGE, erreur, chemin=chemin_sur(request.path),
                   methode=request.method or "",
                   vue=getattr(correspondance, "view_name", "") or "")


def _nom_fichier(prefixe: str, extension: str) -> str:
    # Aucun nom de patient dans le nom du fichier : il est déjà dans le dossier.
    return f"{prefixe}-{horloge.aujourdhui():%Y-%m-%d}{extension}"


@require_http_methods(["GET", "POST"])
def nouvelle(request):
    """Nouvelle ordonnance : photo par la caméra ou pièce jointe reçue par e-mail."""
    source = request.POST if request.method == "POST" else request.GET
    acte = None
    acte_pk = _entier(source.get("acte"))
    if acte_pk:
        acte = Acte.objects.select_related("patient", "prescripteur").filter(pk=acte_pk).first()
    patient_pk = _entier(source.get("patient")) or (acte.patient_id if acte else None)
    patient = (Patient.objects.select_related("prescripteur_habituel", "medecin_traitant",
                                              "lieu_de_vie").filter(pk=patient_pk).first()
               if patient_pk else None)
    if acte is not None and patient is not None and acte.patient_id != patient.pk:
        acte = None
    if patient is None:
        recherche = request.GET.get("q", "")[:100]
        patients, total = _patients_trouves(recherche)
        return render(request, "ordonnances/nouvelle.html", {
            "onglet": "nouvelle", "patient": None, "recherche": recherche,
            "patients": patients, "total": total, "acte_pk": acte_pk,
        }, status=422 if request.method == "POST" else 200)

    status = 200
    if request.method == "POST":
        form = f.CaptureForm(patient, request.POST, request.FILES, acte=acte)
        if form.is_valid():
            donnees = form.cleaned_data
            try:
                with transaction.atomic():
                    ordonnance = services.importer_ordonnance(
                        form.contenu, nom=_nom_fichier("ordonnance", form.extension),
                        patient=patient, prescripteur=donnees["prescripteur"],
                        actes=list(donnees["actes"]), date_ordonnance=donnees["date_ordonnance"],
                        utilisateur=request.user,
                    )
                    if donnees["nomenclature_prevue"] is not None:
                        ordonnance.nomenclature_prevue = donnees["nomenclature_prevue"]
                        ordonnance.save(update_fields=["nomenclature_prevue", "modifie_le"])
            except services.OrdonnanceInvalide as erreur:
                form.add_error(None, str(erreur))
            except Exception as erreur:  # jamais d'écran sans issue (retours du 22/11/2026)
                noter_erreur_capture(request, erreur)
                form.add_error(None, MESSAGE_ERREUR_CAPTURE)
                status = 500
            else:
                logger.info("ordonnance_importee ordonnance=%s", ordonnance.pk)
                messages.success(request, "Ordonnance enregistrée telle quelle. "
                                          "Cochez maintenant la liste de contrôle.")
                return redirect("ordonnances:fiche", pk=ordonnance.pk)
        status = status if status != 200 else 422
    else:
        form = f.CaptureForm(patient, acte=acte)
    return render(request, "ordonnances/nouvelle.html", {
        "onglet": "nouvelle", "patient": patient, "form": form, "acte": acte,
        "dossier_patient": patient,
    }, status=status)


# --- Fichiers : scan d'origine et image exportée -----------------------------------------


def _type_document(document) -> tuple[str, str] | None:
    """(extension, MIME) d'un document vérifié (empreinte), ou None s'il est altéré."""
    try:
        chemin = ouvrir(document)
    except DocumentAltere:
        return None
    with open(chemin, "rb") as fichier:
        debut = fichier.read(16)
    return f.type_de_fichier(debut) or (".bin", "application/octet-stream")


def _servir(document, nom: str) -> HttpResponse:
    """Sert un document après vérification de son empreinte (jamais un fichier altéré)."""
    try:
        chemin = ouvrir(document)
    except DocumentAltere:
        logger.warning("ordonnance document_altere document=%s", document.pk)
        return HttpResponse("Fichier introuvable ou altéré : il ne correspond plus à son "
                            "empreinte.", status=409, content_type="text/plain; charset=utf-8")
    contenu = chemin.read_bytes()
    trouve = f.type_de_fichier(contenu[:16])
    extension, mime = trouve or (".bin", "application/octet-stream")
    reponse = HttpResponse(contenu, content_type=mime)
    disposition = "inline" if trouve else "attachment"
    reponse["Content-Disposition"] = f'{disposition}; filename="{nom}{extension}"'
    reponse["Cache-Control"] = "no-store"
    reponse["X-Content-Type-Options"] = "nosniff"
    return reponse


@require_GET
@xframe_options_sameorigin
def scan(request, pk):
    """Scan d'origine, servi tel quel après vérification de l'empreinte."""
    ordonnance = get_object_or_404(Ordonnance.objects.select_related("document"), pk=pk)
    return _servir(ordonnance.document, f"ordonnance-{ordonnance.pk}")


@require_GET
def scan_grand(request, pk):
    """« Ouvrir en grand » : le fichier d'origine sur toute la largeur, DANS une page de
    l'application (menu et bouton « Retour à l'ordonnance » toujours visibles).

    Avant, le lien ouvrait le PDF seul dans une nouvelle fenêtre : le lecteur gris foncé de
    Chrome remplissait l'écran, sans le menu de l'application ni bouton de retour
    (reproduit le 22/11/2026, retours des essais sur la Surface)."""
    ordonnance = get_object_or_404(Ordonnance.objects.select_related("patient", "document"),
                                   pk=pk)
    type_scan = _type_document(ordonnance.document)
    return render(request, "ordonnances/scan_grand.html", {
        "onglet": "liste",
        "ordonnance": ordonnance,
        "patient": ordonnance.patient,
        "dossier_patient": ordonnance.patient,
        "scan_altere": type_scan is None,
        "scan_image": bool(type_scan and f.est_image(type_scan[1])),
        "scan_pdf": bool(type_scan and type_scan[1] == "application/pdf"),
    })


@require_GET
@xframe_options_sameorigin
def image_export(request, pk):
    ordonnance = get_object_or_404(Ordonnance.objects.select_related("document_export"), pk=pk)
    if ordonnance.document_export is None:
        raise Http404("Aucune image exportée.")
    return _servir(ordonnance.document_export, f"ordonnance-{ordonnance.pk}-soins2000")


@require_POST
def exporter(request, pk):
    """Reçoit l'image redressée à l'écran et la range comme document DÉRIVÉ."""
    ordonnance = get_object_or_404(Ordonnance, pk=pk)
    par_script = request.headers.get("X-Requested-With") == "fetch"
    form = f.ExportForm(request.POST, request.FILES)
    if not form.is_valid():
        erreur = " ".join(m for liste in form.errors.values() for m in liste)
        if par_script:
            return JsonResponse({"erreur": erreur}, status=422)
        messages.error(request, erreur)
        return redirect("ordonnances:fiche", pk=pk)
    document = services.enregistrer_export(
        ordonnance, form.contenu, nom=_nom_fichier("ordonnance-soins2000", form.extension),
        utilisateur=request.user,
    )
    logger.info("ordonnance_exportee ordonnance=%s document=%s", pk, document.pk)
    if par_script:
        return JsonResponse({"ok": True, "dossier": str(document.chemin_absolu.parent)})
    messages.success(request, "Image pour Soins 2000 enregistrée.")
    return redirect(reverse("ordonnances:fiche", args=[pk]) + "#export")


# --- Fiche et contrôle --------------------------------------------------------------------

LIBELLES_CASES = {
    "signature_presente": ("Signature du prescripteur présente", ""),
    "prescripteur_identifie": ("Prescripteur identifié", "Nom, RPPS ou ADELI lisibles."),
    "patient_identifie": ("Patient identifié", "Nom, prénom et, si possible, date de naissance."),
    "libelle_conforme": ("Libellé de la prescription conforme", ""),
    "zone_ald": ("Zone ALD", "« Partie ALD » : l'acte figure dans la partie ALD d'une "
                             "ordonnance bizone, ou l'ordonnance porte la mention ALD."),
    "mention_a_domicile": ("Mention « à domicile »",
                           "Exigée seulement pour l'acte qui porte le déplacement de la visite."),
    "date_ordonnance": ("Date de l'ordonnance", "Laisser vide si l'ordonnance n'est pas datée."),
    "numero_prescription_numerique": ("Numéro de prescription numérique",
                                      "Facultatif : numéro du QR code d'une ordonnance numérique."),
    "prescripteur": ("Prescripteur", ""),
    "nomenclature_prevue": ("Acte prévu (ordonnance reçue avant la visite)",
                            "Sert à citer l'intitulé exact dans la demande au médecin."),
    "indication": ("Texte de la prescription",
                   "Recopié de l'ordonnance, tel qu'il est écrit. Facultatif."),
}
AIDE_ZONE_ALD_FACULTATIVE = ("Facultatif ici : l'établissement paie lui-même, l'ALD ne "
                             "change rien à la facture.")
CASES_LISTE = ("signature_presente", "prescripteur_identifie", "patient_identifie",
               "libelle_conforme", "zone_ald", "mention_a_domicile", "date_ordonnance",
               "numero_prescription_numerique", "indication")


def _valeur_case(ordonnance: Ordonnance, champ: str) -> str:
    valeur = getattr(ordonnance, f"{champ}_id" if champ in ("prescripteur", "nomenclature_prevue")
                     else champ)
    if valeur is True:
        return "true"
    if valeur is False:
        return "false"
    if valeur is None:
        return ""
    if hasattr(valeur, "isoformat"):
        return valeur.isoformat()
    return str(valeur)


def _intitules_attendus(ordonnance: Ordonnance, actes) -> list[str]:
    """Libellé exact attendu sur l'ordonnance, tel que le courrier le demanderait."""
    return services.libelles_attendus(ordonnance, actes)


def rendre_case(ordonnance: Ordonnance, champ: str, *, etat: str = "", erreurs=(),
                saisie: str | None = None, aide_libelle: str = "", oob: bool = False) -> str:
    nature = f.CASES_CONTROLE[champ]
    libelle, aide = LIBELLES_CASES[champ]
    if champ == "libelle_conforme" and aide_libelle:
        aide = aide_libelle
    # Décision D102 : l'établissement paie lui-même, la zone ALD ne change rien à la
    # facture ; elle reste saisissable, mais n'est ni grisée ni « à renseigner ».
    facultatif = champ == "zone_ald" and not ordonnance.zone_ald_exigee
    if facultatif:
        aide = AIDE_ZONE_ALD_FACULTATIVE
    choix = []
    if nature == "prescripteur":
        choix = [(str(c.pk), str(c)) for c in f.medecins_actifs(ordonnance.prescripteur)]
    elif nature == "nomenclature":
        choix = [(str(n.pk), n.libelle) for n in f.nomenclatures_actives(ordonnance.nomenclature_prevue)]
    contexte = {
        "ordonnance": ordonnance,
        "champ": champ,
        "nature": nature,
        "nom": f"ordonnance-{ordonnance.pk}-{champ}",
        "id_bloc": f"case-{ordonnance.pk}-{champ}",
        "valeur": saisie if saisie is not None else _valeur_case(ordonnance, champ),
        "libelle": libelle,
        "aide": aide,
        "choix": choix,
        "facultatif": facultatif,
        "etat": etat,
        "erreurs": list(erreurs),
        "url": reverse("ordonnances:case", args=[ordonnance.pk, champ]),
        "oob": oob,
    }
    return mark_safe(render_to_string("ordonnances/_case.html", contexte))


RECONTROLE_CASE = "case"
RECONTROLE_PARAMETRES = "parametres"


def _raison_recontrole(ordonnance: Ordonnance) -> str:
    """Pourquoi l'ordonnance est « à recontrôler » : une case a changé depuis le dernier
    contrôle (ordre du journal, pas l'horloge) ; ou le verdict enregistré ne correspond
    plus aux paramètres (ou aux faits) en vigueur. Chaîne vide sinon."""
    if ordonnance.verdict == Verdict.A_CONTROLER:
        return ""
    entrees = Journal.objects.filter(objet_type="ordonnances.ordonnance", objet_id=ordonnance.pk)
    derniere_case = entrees.filter(action="ordonnance_case_modifiee").order_by("-pk").first()
    dernier_controle = entrees.filter(action="ordonnance_controlee").order_by("-pk").first()
    if derniere_case is not None and (dernier_controle is None
                                      or derniere_case.pk > dernier_controle.pk):
        return RECONTROLE_CASE
    if services.verdict_perime(ordonnance):
        return RECONTROLE_PARAMETRES
    return ""


def _a_recontroler(ordonnance: Ordonnance) -> bool:
    return bool(_raison_recontrole(ordonnance))


def _bandeau_controle(ordonnance: Ordonnance, oob: bool = False) -> str:
    raison = _raison_recontrole(ordonnance)
    return render_to_string("ordonnances/_bandeau_controle.html", {
        "ordonnance": ordonnance, "a_recontroler": bool(raison), "raison": raison,
        "oob": oob,
    })


# Pourquoi un acte reste « en attente de la CPAM » (fiche de l'ordonnance).
EXPLICATIONS_ATTENTE_CPAM = {
    services.NonConformite.DATE_POSTERIEURE_A_L_ACTE:
        "Ordonnance datée après l'acte : recevable seulement si la CPAM accepte les "
        "régularisations",
    services.NonConformite.DATE_DU_JOUR_DE_L_ACTE:
        "Ordonnance datée du jour de l'acte : recevable seulement si la CPAM accepte les "
        "ordonnances du jour même",
}


def _contexte_cases(ordonnance: Ordonnance, actes=None) -> dict:
    """Liste de contrôle (cases, prescripteur, acte prévu, bandeau « à recontrôler ») :
    sur la fiche, et seule quand une proposition de l'assistant est acceptée."""
    if actes is None:
        actes = list(ordonnance.actes.select_related("nomenclature").order_by("date", "pk"))
    intitules = _intitules_attendus(ordonnance, actes)
    aide_libelle = ("Intitulé exact attendu : " + " ; ".join(intitules)) if intitules else \
        "Aucun acte lié ni acte prévu : rattachez un acte pour connaître l'intitulé attendu."
    return {
        "cases": [rendre_case(ordonnance, c, aide_libelle=aide_libelle) for c in CASES_LISTE],
        "case_prescripteur": rendre_case(ordonnance, "prescripteur"),
        "case_nomenclature": rendre_case(ordonnance, "nomenclature_prevue") if not actes else "",
        "intitules": intitules,
        "bandeau_controle": mark_safe(_bandeau_controle(ordonnance)),
        "ald_fiche": ald_fiche.etat(ordonnance),
        "assistant_actif": assistant.actif(),
    }


def _contexte_assistant(ordonnance: Ordonnance) -> dict:
    """Bouton « Tout accepter et contrôler » : nombre de propositions qui s'enregistrent."""
    return {"nb_acceptables": len(ia.propositions_acceptables(ordonnance))}


def _contexte_fiche(ordonnance: Ordonnance) -> dict:
    ordonnance = Ordonnance.objects.select_related(
        "patient__lieu_de_vie", "patient__prescripteur_habituel", "patient__medecin_traitant",
        "prescripteur", "document", "document_export", "nomenclature_prevue", "remplace",
    ).get(pk=ordonnance.pk)
    actes = list(ordonnance.actes.select_related("nomenclature", "visite__lieu", "prescripteur")
                 .order_by("date", "pk"))
    lignes_actes = []
    for acte in actes:
        controle = (ordonnance.controles or {}).get(str(acte.pk))
        courante = services.ordonnance_courante(acte)
        est_courante = courante is not None and courante.pk == ordonnance.pk
        attente = services.motifs_attente_cpam(acte) if est_courante else ()
        lignes_actes.append({
            "acte": acte,
            "controle": controle,
            "libelles": _libelles(controle["non_conformites"]) if controle else [],
            "courante": est_courante,
            "courante_pk": courante.pk if courante is not None else None,
            "attente_cpam": [EXPLICATIONS_ATTENTE_CPAM[nc] for nc in attente],
        })
    type_scan = _type_document(ordonnance.document)
    type_export = _type_document(ordonnance.document_export) if ordonnance.document_export else None
    deja = {a.pk for a in actes}
    a_lier = [a for a in f.actes_a_rattacher(ordonnance.patient) if a.pk not in deja]
    points = list(PointDemande.objects.filter(Q(ordonnance=ordonnance) | Q(ordonnance_recue=ordonnance))
                  .select_related("demande__medecin").order_by("-pk"))
    controle_sans_acte = (ordonnance.controles or {}).get(services.CLE_SANS_ACTE)
    scan_image = bool(type_scan and f.est_image(type_scan[1]))
    assistant_actif = assistant.actif()
    return {
        "onglet": "liste",
        "ordonnance": ordonnance,
        "patient": ordonnance.patient,
        "dossier_patient": ordonnance.patient,
        "lignes_actes": lignes_actes,
        **_contexte_cases(ordonnance, actes),
        "libelles": _libelles(ordonnance.non_conformites),
        "libelles_sans_acte": _libelles(controle_sans_acte["non_conformites"])
        if controle_sans_acte else [],
        "scan_altere": type_scan is None,
        "scan_image": scan_image,
        "scan_pdf": bool(type_scan and type_scan[1] == "application/pdf"),
        "assistant_actif": assistant_actif,
        "lecture_possible": assistant_actif and type_scan is not None
        and type_scan[1] in TYPES_IMAGES,
        "cle_lecture": ia.cle(ordonnance),
        "libelle_relire": ia.LIBELLE_BOUTON,
        **(_contexte_assistant(ordonnance) if assistant_actif else {}),
        "dossier_scan": str(ordonnance.document.chemin_absolu.parent),
        "export_altere": ordonnance.document_export is not None and type_export is None,
        "dossier_export": (str(ordonnance.document_export.chemin_absolu.parent)
                           if ordonnance.document_export else ""),
        "remplacee_par": list(ordonnance.remplacee_par.order_by("pk")),
        "actes_a_lier": a_lier,
        "points": points,
        "url_patient": _url_ou_vide("referentiels:patient", ordonnance.patient_id),
    }


@require_GET
def fiche(request, pk):
    ordonnance = get_object_or_404(Ordonnance, pk=pk)
    return render(request, "ordonnances/fiche.html", _contexte_fiche(ordonnance))


@require_POST
def case(request, pk, champ):
    """Une case du contrôle, enregistrée seule (``update_fields``) ; le verdict ne change
    qu'au clic sur « Contrôler »."""
    if champ not in f.CASES_CONTROLE:
        raise Http404("Case inconnue.")
    ordonnance = get_object_or_404(Ordonnance, pk=pk)
    form = f.formulaire_case(ordonnance, champ, data=request.POST)
    nom = f"ordonnance-{pk}-{champ}"
    if not form.is_valid():
        erreurs = [m for liste in form.errors.values() for m in liste]
        frais = Ordonnance.objects.get(pk=pk)
        html = rendre_case(frais, champ, etat="erreur", erreurs=erreurs,
                           saisie=request.POST.get(nom, ""))
        return HttpResponse(html, status=422)
    synchro = None
    with transaction.atomic():
        services.enregistrer_case_validee(form, champ, request.user)
        if champ == "zone_ald":
            # Décision D135 : la zone cochée à la main est reportée sur la fiche du patient
            # (aussitôt si elle disait « inconnue » ; sur confirmation si elle dit le contraire).
            synchro = ald_fiche.apres_choix_zone(ordonnance, request.user)
    frais = Ordonnance.objects.select_related("nomenclature_prevue").get(pk=pk)
    aide = ""
    if champ == "libelle_conforme":
        actes = list(frais.actes.select_related("nomenclature"))
        intitules = _intitules_attendus(frais, actes)
        aide = ("Intitulé exact attendu : " + " ; ".join(intitules)) if intitules else ""
    morceaux = [rendre_case(frais, champ, etat="ok", aide_libelle=aide),
                _bandeau_controle(frais, oob=True)]
    if champ == "zone_ald":
        morceaux.append(_bloc_ald_fiche(request, frais, oob=True))
    reponse = HttpResponse("".join(morceaux))
    if synchro is not None and synchro.ecrite and frais.pk in synchro.recontrolees:
        # Le résultat du contrôle de cette ordonnance a changé : tout l'écran est relu.
        messages.success(request, synchro.message)
        reponse["HX-Refresh"] = "true"
    return reponse


def _bloc_ald_fiche(request, ordonnance: Ordonnance, *, oob: bool = False) -> str:
    """Bloc « fiche du patient » de la liste de contrôle (décision D135) : fiche mise à
    jour, ou confirmation demandée quand elle dit le contraire de l'ordonnance."""
    return render_to_string("ordonnances/_ald_fiche.html", {
        "ordonnance": ordonnance, "ald_fiche": ald_fiche.etat(ordonnance), "oob": oob,
    }, request=request)


@require_POST
def ald_fiche_choix(request, pk):
    """Réponse à « Mettre la fiche à jour ? » (décision D135) : « oui » reporte l'ALD de
    l'ordonnance sur la fiche du patient et recalcule ; « non » garde la fiche, la
    question ALD sera posée au médecin."""
    ordonnance = get_object_or_404(Ordonnance, pk=pk)
    cible = reverse("ordonnances:fiche", args=[pk]) + f"#liste-controle-{pk}"
    choix = request.POST.get("choix")
    if choix == "oui":
        synchro = ald_fiche.mettre_fiche_a_jour(ordonnance, request.user)
        if synchro.ecrite:
            messages.success(request, synchro.message)
        else:
            messages.info(request, "La fiche du patient dit déjà la même chose : rien à changer.")
    elif choix == "non":
        ald_fiche.garder_la_fiche(ordonnance, request.user)
        messages.info(request, "La fiche du patient n'est pas modifiée : le courrier au médecin "
                               "lui demandera si ce soin est en rapport avec l'ALD.")
    else:
        messages.error(request, "Réponse attendue : oui ou non.")
    return redirect(cible)


SIGNALEMENTS_CONTROLE = {
    services.SIGNAL_ACTE_FIGE: "Un acte lié est déjà facturé (figé) : son circuit n'a pas été "
                               "modifié.",
    services.SIGNAL_ALD_DEDUITE: "ALD reprise de l'ordonnance pour le contrôle ; la fiche "
                                 "patient n'a pas été modifiée (question ouverte, brief §14).",
}


@require_POST
def controler(request, pk):
    """« Contrôler » : verdict, toutes les non-conformités ensemble, circuit des actes."""
    ordonnance = get_object_or_404(Ordonnance, pk=pk)
    try:
        resultat = services.controler(ordonnance, request.user)
    except services.ControleIncomplet as erreur:
        contexte = _contexte_fiche(ordonnance)
        contexte["erreur_controle"] = str(erreur)
        return render(request, "ordonnances/fiche.html", contexte, status=422)
    except (ValidationError, ValueError, LookupError) as erreur:
        contexte = _contexte_fiche(ordonnance)
        texte = "; ".join(erreur.messages) if isinstance(erreur, ValidationError) else str(erreur)
        contexte["erreur_controle"] = f"Contrôle impossible : {texte}"
        return render(request, "ordonnances/fiche.html", contexte, status=422)
    logger.info("ordonnance_controlee ordonnance=%s verdict=%s", pk, resultat.verdict)
    _messages_controle(request, resultat)
    return redirect(reverse("ordonnances:fiche", args=[pk]) + "#resultat")


def _messages_controle(request, resultat) -> None:
    if resultat.conforme and not resultat.question_ald:
        messages.success(request, "Ordonnance conforme.")
    else:
        messages.info(request, "Contrôle enregistré : points à faire corriger ou préciser "
                               "listés ci-dessous.")
    for code in resultat.signalements:
        if code in SIGNALEMENTS_CONTROLE:
            messages.info(request, SIGNALEMENTS_CONTROLE[code])


# --- Assistant (décision D60) : lecture de l'ordonnance --------------------------------------


@require_GET
def cases_controle(request, pk):
    """Fragment : liste de contrôle, rechargée quand une proposition de l'assistant est
    acceptée (événement « assistant-change »)."""
    ordonnance = get_object_or_404(Ordonnance, pk=pk)
    contexte = {"ordonnance": ordonnance, **_contexte_cases(ordonnance)}
    if contexte["assistant_actif"]:
        # Même réponse : le bouton « Tout accepter et contrôler », hors bande (une seule
        # requête par nouveauté de l'assistant).
        contexte.update(_contexte_assistant(ordonnance), avec_actions=True)
    return render(request, "ordonnances/_cases.html", contexte)


@require_GET
def actions_assistant(request, pk):
    """Fragment : bouton « Tout accepter et contrôler » seul (rien si l'assistant est
    éteint)."""
    ordonnance = get_object_or_404(Ordonnance, pk=pk)
    contexte = {"ordonnance": ordonnance, "assistant_actif": assistant.actif()}
    if contexte["assistant_actif"]:
        contexte.update(_contexte_assistant(ordonnance))
    return render(request, "ordonnances/_actions_assistant.html", contexte)


@require_POST
def tout_accepter_et_controler(request, pk):
    """Un seul geste : accepte les propositions de l'assistant qui s'enregistrent, puis
    lance le contrôle existant. À la première proposition refusée, on s'arrête (rien
    n'est contrôlé) et on dit laquelle."""
    ordonnance = get_object_or_404(Ordonnance, pk=pk)
    if not assistant.actif():
        messages.error(request, "L'assistant est éteint : rien n'a été accepté.")
        return redirect("ordonnances:fiche", pk=pk)
    resultat_accepte = ia.tout_accepter(ordonnance, request.user)
    if resultat_accepte.echec is not None:
        contexte = _contexte_fiche(ordonnance)
        contexte["erreur_controle"] = (
            f"« {resultat_accepte.echec.libelle} » n'a pas pu être enregistré : "
            f"{resultat_accepte.message} Les propositions précédentes sont acceptées ; le "
            "contrôle n'a pas été lancé.")
        return render(request, "ordonnances/fiche.html", contexte, status=422)
    try:
        resultat = services.controler(ordonnance, request.user)
    except services.ControleIncomplet as erreur:
        contexte = _contexte_fiche(ordonnance)
        contexte["erreur_controle"] = (f"{resultat_accepte.acceptees} proposition(s) "
                                       f"acceptée(s). {erreur}")
        return render(request, "ordonnances/fiche.html", contexte, status=422)
    except (ValidationError, ValueError, LookupError) as erreur:
        contexte = _contexte_fiche(ordonnance)
        texte = "; ".join(erreur.messages) if isinstance(erreur, ValidationError) else str(erreur)
        contexte["erreur_controle"] = f"Contrôle impossible : {texte}"
        return render(request, "ordonnances/fiche.html", contexte, status=422)
    logger.info("ordonnance_assistant_tout_accepte ordonnance=%s acceptees=%s verdict=%s",
                pk, resultat_accepte.acceptees, resultat.verdict)
    messages.success(request, f"{resultat_accepte.acceptees} proposition(s) de l'assistant "
                              "acceptée(s), puis contrôle lancé.")
    _messages_controle(request, resultat)
    return redirect(reverse("ordonnances:fiche", args=[pk]) + "#resultat")


@require_POST
def lier_acte(request, pk):
    """Rattache après coup un acte du patient (ordonnance reçue avant la visite)."""
    ordonnance = get_object_or_404(Ordonnance, pk=pk)
    acte_pk = _entier(request.POST.get("acte"))
    acte = f.actes_a_rattacher(ordonnance.patient).filter(pk=acte_pk).first() if acte_pk else None
    if acte is None:
        messages.error(request, "Choisissez un acte du patient en attente d'ordonnance.")
        return redirect("ordonnances:fiche", pk=pk)
    try:
        resultat = services.lier_acte(ordonnance, acte, request.user)
    except (services.OrdonnanceInvalide, ValidationError, ValueError) as erreur:
        messages.error(request, f"Rattachement impossible : {erreur}")
        return redirect("ordonnances:fiche", pk=pk)
    messages.success(request, "Acte rattaché" + (" et ordonnance recontrôlée." if resultat else "."))
    return redirect(reverse("ordonnances:fiche", args=[pk]) + "#actes")


# --- Demandes aux médecins ---------------------------------------------------------------


def _canal_libelle(valeur: str | None) -> str:
    if not valeur:
        return ""
    if valeur in LIBELLES_CANAUX:
        return LIBELLES_CANAUX[valeur]
    return CanalEnvoi(valeur).label if valeur in CanalEnvoi.values else valeur


def _canal_prevu(demande: DemandeMedecin) -> str:
    if demande.canal:
        return _canal_libelle(demande.canal)
    canal = demandes.canal_pour(demande.medecin)
    return _canal_libelle(canal.value) if canal is not None else ""


@require_GET
def liste_demandes(request):
    """Une ligne par médecin, actions de suivi dues, médecins à appeler."""
    demandes.synchroniser_envois()
    try:
        # Prépare les relances dues (« à confirmer ») et marque « sans réponse » : idempotent.
        # DÉCISION PROVISOIRE : le suivi est recalculé à l'ouverture de cette liste (en plus
        # des tâches planifiées) ; rien ne part, rien n'est basculé.
        dues = demandes.actions_dues()
    except ERREURS_DEMANDE as erreur:
        messages.error(request, f"Suivi incomplet : {erreur}")
        dues = []
    _relier_taches()
    actions = []
    attente_cpam = []
    for due in dues:
        if due.attente_cpam:
            # Zone « En attente de la CPAM » : la demande est close, la facture totale
            # reste proposée, acte par acte, sur confirmation.
            ordonnance = services.ordonnance_courante(due.acte)
            attente_cpam.append({
                "due": due, "acte": due.acte, "ordonnance": ordonnance,
                "demande": due.demande,
                "motifs": [EXPLICATIONS_ATTENTE_CPAM[nc]
                           for nc in services.motifs_attente_cpam(due.acte)],
            })
            continue
        points = []
        if due.action is ActionDemande.PROPOSER_FACTURE_TOTALE:
            points = list(due.demande.points.filter(actif=True, acte__isnull=False)
                          .select_related("patient", "acte__nomenclature").order_by("pk"))
        actions.append({"due": due, "demande": due.demande, "points": points,
                        "relance": due.action is ActionDemande.RELANCER})

    compteurs = {
        "nb_points": Count("points", filter=Q(points__actif=True), distinct=True),
        "nb_patients": Count("points__patient", filter=Q(points__actif=True), distinct=True),
    }
    ouvertes = list(DemandeMedecin.objects.filter(statut__in=STATUTS_OUVERTS)
                    .select_related("medecin", "envoi", "envoi_relance", "tache_appel")
                    .annotate(**compteurs).order_by("statut", "-pk"))
    for d in ouvertes:
        d.canal_prevu = _canal_prevu(d)
        d.envoi_a_confirmer = any(e is not None and e.statut == StatutEnvoi.A_CONFIRMER
                                  for e in (d.envoi, d.envoi_relance))
    closes = list(DemandeMedecin.objects.exclude(statut__in=STATUTS_OUVERTS)
                  .select_related("medecin").annotate(**compteurs)
                  .order_by("-modifie_le", "-pk")[:DEMANDES_CLOSES_AFFICHEES])

    a_appeler = []
    for medecin in demandes.medecins_a_appeler():
        demande = DemandeMedecin.objects.filter(medecin=medecin,
                                                statut=StatutDemande.A_ENVOYER).first()
        a_appeler.append({"medecin": medecin, "demande": demande})

    adeli_demandee = DemandeMedecin.objects.filter(medecin=OuterRef("pk"), demande_adeli=True,
                                                   statut__in=STATUTS_OUVERTS)
    sans_adeli = list(Contact.objects.filter(type=TypeContact.MEDECIN, archive_le__isnull=True,
                                             adeli="")
                      .exclude(Exists(adeli_demandee)).order_by("nom", "prenom")
                      [:MEDECINS_SANS_ADELI_AFFICHES])
    parametres = ParametresOrdonnances.charger()
    return render(request, "ordonnances/demandes.html", {
        "onglet": "demandes",
        "actions": actions,
        "attente_cpam": attente_cpam,
        # Décision D20 : avec le réglage par défaut, ce cas n'existe plus ; la zone ne
        # s'affiche que s'il reste des actes, ou si un réglage de date a été décoché.
        "montrer_attente_cpam": bool(attente_cpam) or not (
            parametres.regularisation_posterieure_acceptee
            and parametres.ordonnance_du_jour_acceptee),
        "ouvertes": ouvertes,
        "closes": closes,
        "a_appeler": a_appeler,
        "sans_adeli": sans_adeli,
    })


def _ligne_point(point: PointDemande, demande: DemandeMedecin) -> dict:
    acte = point.acte
    return {
        "point": point,
        "libelles": _libelles(point.non_conformites),
        "peut_recevoir": point.actif and (point.demande_ordonnance or bool(point.non_conformites)),
        "peut_repondre_ald": point.actif and point.question_ald and point.ald_repondue_le is None,
        "peut_basculer": bool(point.actif and acte is not None
                              and demande.statut == StatutDemande.SANS_REPONSE
                              and acte.circuit == CircuitFacturation.E and not acte.est_fige),
        # Point clos (médecin a répondu) mais acte en attente de la décision de la CPAM.
        "attente_cpam": bool(not point.actif and acte is not None
                             and services.en_attente_cpam(acte)),
    }


def _contexte_envoi(demande: DemandeMedecin) -> dict:
    """Zone d'envoi : préparation, aperçu, confirmation ; relance due."""
    demande = DemandeMedecin.objects.select_related("medecin", "envoi", "envoi_relance",
                                                    "tache_appel").get(pk=demande.pk)
    canal = demandes.canal_pour(demande.medecin)
    envoi = demande.envoi
    relance = demande.envoi_relance
    return {
        "demande": demande,
        "canal_prevu": _canal_libelle(canal.value) if canal is not None else "",
        "sans_canal": canal is None,
        "envoi": envoi,
        "apercu": envois.apercu(envoi) if envoi is not None else None,
        "envoi_a_refaire": envoi is None or envoi.statut in (StatutEnvoi.ANNULE, StatutEnvoi.ECHEC),
        "relance": relance,
        "apercu_relance": envois.apercu(relance) if relance is not None else None,
        "tache_appel_ouverte": demande.tache_appel_id is not None and demande.tache_appel.ouverte,
        "a_envoyer": demande.statut == StatutDemande.A_ENVOYER,
    }


def _contexte_demande(request, demande: DemandeMedecin) -> dict:
    demande = DemandeMedecin.objects.select_related("medecin", "envoi", "envoi_relance",
                                                    "tache_appel").get(pk=demande.pk)
    points = list(demande.points.select_related(
        "patient", "acte__nomenclature", "acte__visite__lieu", "ordonnance", "ordonnance_recue",
    ).order_by("pk"))
    courrier, erreur_courrier = None, ""
    if demande.corps:
        courrier = {"objet": demande.objet, "corps": demande.corps, "fige": True}
    elif demande.statut == StatutDemande.A_ENVOYER:
        try:
            compose = demandes.composer(demande)
        except ERREURS_DEMANDE as erreur:
            erreur_courrier = str(erreur)
        else:
            courrier = {"objet": compose.objet, "corps": compose.corps, "fige": False}
    pieces = []
    for point in points:
        if point.actif and point.ordonnance is not None and point.ordonnance not in pieces:
            pieces.append(point.ordonnance)
    fiche_appel = None
    contexte_envoi = _contexte_envoi(demande)
    if demande.statut == StatutDemande.A_ENVOYER and contexte_envoi["sans_canal"]:
        fiche_appel = demandes.fiche_appel(demande)
    return {
        "onglet": "demandes",
        "demande": demande,
        "medecin": demande.medecin,
        "lignes": [_ligne_point(p, demande) for p in points if p.actif],
        "resolus": [_ligne_point(p, demande) for p in points if not p.actif],
        "courrier": courrier,
        "erreur_courrier": erreur_courrier,
        "pieces": pieces,
        "fiche_appel": fiche_appel,
        "etat_annuaire": annuaire.etat() if fiche_appel is not None else None,
        "url_medecin": _url_ou_vide("referentiels:contact", demande.medecin_id),
        **contexte_envoi,
    }


def _ouvrir_tache_appel_si_besoin(demande: DemandeMedecin, request) -> None:
    """Afficher la fiche d'appel ouvre la tâche d'appel (brief §6.3 Envoi) : l'adresse
    saisie pendant l'appel prépare alors l'envoi « à confirmer » (signal du service).

    # DÉCISION PROVISOIRE : ouverte dès l'affichage de la demande, sans attendre un clic.
    """
    demande = DemandeMedecin.objects.select_related("medecin", "tache_appel").get(pk=demande.pk)
    if demande.statut != StatutDemande.A_ENVOYER:
        return
    if demande.tache_appel_id is not None and demande.tache_appel.ouverte:
        return
    if demandes.canal_pour(demande.medecin) is not None:
        return
    try:
        demandes.preparer_envoi(demande, request.user)  # aucun canal : rien n'est préparé
    except ERREURS_DEMANDE as erreur:
        logger.warning("demande_medecin id=%s appel=%s", demande.pk, type(erreur).__name__)
    _relier_taches()


@require_GET
def demande(request, pk):
    objet = get_object_or_404(DemandeMedecin, pk=pk)
    demandes.synchroniser_envois()
    _ouvrir_tache_appel_si_besoin(objet, request)
    return render(request, "ordonnances/demande.html", _contexte_demande(request, objet))


@require_GET
def zone_envoi(request, pk):
    """Fragment : zone d'envoi, rafraîchie après une saisie de la fiche d'appel."""
    objet = get_object_or_404(DemandeMedecin, pk=pk)
    return render(request, "ordonnances/_zone_envoi.html", _contexte_envoi(objet))


@require_POST
def preparer_envoi(request, pk):
    """« Préparer l'envoi » : envoi « à confirmer », rien ne part."""
    objet = get_object_or_404(DemandeMedecin, pk=pk)
    try:
        envoi = demandes.preparer_envoi(objet, request.user)
    except ERREURS_DEMANDE as erreur:
        messages.error(request, f"Préparation impossible : {erreur}")
        return redirect(reverse("ordonnances:demande", args=[pk]) + "#envoi")
    _relier_taches()
    if envoi is None:
        messages.info(request, "Aucune adresse connue pour ce médecin (ni e-mail, ni Apicrypt, "
                               "ni MSSanté, ni adresse postale) : une tâche d'appel au "
                               "secrétariat est ouverte. Saisissez l'adresse obtenue ci-dessous.")
    else:
        messages.success(request, "Envoi préparé : vérifiez l'aperçu puis confirmez. "
                                  "Rien n'est parti.")
    return redirect(reverse("ordonnances:demande", args=[pk]) + "#envoi")


def _envoi_de(demande: DemandeMedecin, envoi_pk: int) -> Envoi:
    if envoi_pk not in (demande.envoi_id, demande.envoi_relance_id):
        raise Http404("Cet envoi n'appartient pas à la demande.")
    return Envoi.objects.get(pk=envoi_pk)


def _retour_apres_envoi(request, pk: int) -> str:
    """La demande ; ou le bilan d'où le courrier a été confirmé (décision D151)."""
    bilan = request.POST.get("retour_bilan", "")
    if bilan.isdecimal():
        return reverse("bilans:bilan", args=[int(bilan)]) + "#ordonnance"
    return reverse("ordonnances:demande", args=[pk]) + "#envoi"


@require_POST
def confirmer_envoi(request, pk, envoi_pk):
    """« Confirmer et envoyer » : seule action qui fait partir le courrier (ou sa relance)."""
    objet = get_object_or_404(DemandeMedecin, pk=pk)
    envoi = _envoi_de(objet, envoi_pk)
    retour = _retour_apres_envoi(request, pk)
    try:
        envoi = envois.expedier(envois.confirmer(envoi, request.user))
    except ConnecteurReelIndisponible:
        messages.error(request, "Le service d'envoi réel n'est pas configuré : rien n'est "
                                "parti. L'envoi reste confirmé et pourra être réessayé.")
        return redirect(retour)
    except envois.ErreurEnvoi as erreur:
        messages.error(request, f"Envoi impossible : {erreur}")
        return redirect(retour)
    demandes.synchroniser_envois()
    if envoi.statut == StatutEnvoi.ENVOYE:
        suffixe = " (simulation : rien n'a quitté le poste)" if envoi.simule else ""
        messages.success(request, f"Courrier envoyé au Dr {objet.medecin}{suffixe}.")
    elif envoi.statut == StatutEnvoi.EN_ATTENTE_RESEAU:
        messages.info(request, "Pas de réseau : l'envoi est confirmé et partira au retour "
                               "de la connexion.")
    elif envoi.statut == StatutEnvoi.ECHEC:
        messages.error(request, f"L'envoi a échoué : {envoi.erreur or 'refus du service'}.")
    return redirect(retour)


# Apicrypt et MSSanté ne sont pas reliés à l'application (brief §9) : le message préparé
# est envoyé depuis la messagerie de l'utilisatrice, puis noté d'un clic.
CANAUX_ENVOI_MANUEL = demandes.CANAUX_ENVOI_MANUEL


@require_POST
def envoi_manuel(request, pk, envoi_pk):
    """« Je l'ai envoyé » : envoi Apicrypt ou MSSanté fait à la main, noté d'un clic."""
    objet = get_object_or_404(DemandeMedecin, pk=pk)
    envoi = _envoi_de(objet, envoi_pk)
    retour = _retour_apres_envoi(request, pk)
    if envoi.canal not in CANAUX_ENVOI_MANUEL:
        messages.error(request, "Seul un envoi Apicrypt ou MSSanté se note envoyé à la main.")
        return redirect(retour)
    try:
        envois.enregistrer_envoi_manuel(envoi, request.user)
    except envois.ErreurEnvoi as erreur:
        messages.error(request, str(erreur))
        return redirect(retour)
    demandes.synchroniser_envois()
    source = "APImail" if envoi.canal == CanalEnvoi.APICRYPT else "votre messagerie MSSanté"
    messages.success(request, f"Envoi depuis {source} noté.")
    return redirect(retour)


@require_GET
@xframe_options_sameorigin
def lettre(request, pk, document_pk):
    """Lettre imprimée (PDF) d'un courrier postal au médecin, servie après vérification
    de son empreinte ; seulement une pièce d'un envoi de cette demande."""
    objet = get_object_or_404(DemandeMedecin, pk=pk)
    envois_ids = [e for e in (objet.envoi_id, objet.envoi_relance_id) if e]
    document = get_object_or_404(
        Document.objects.filter(envois__pk__in=envois_ids).distinct(), pk=document_pk)
    return _servir(document, f"lettre-demande-{objet.pk}")


@require_POST
def demande_adeli(request, medecin_pk):
    """Demande du numéro ADELI d'une fiche médecin qui n'en a pas (§6.3)."""
    medecin = get_object_or_404(Contact, pk=medecin_pk, type=TypeContact.MEDECIN)
    try:
        objet = demandes.preparer_demande_adeli(medecin, request.user)
    except ERREURS_DEMANDE as erreur:
        messages.error(request, f"Demande impossible : {erreur}")
        return redirect("ordonnances:demandes")
    if objet is None:
        messages.info(request, "Cette fiche a déjà un numéro ADELI.")
        return redirect("ordonnances:demandes")
    messages.success(request, "Demande d'ADELI préparée : rien n'est parti.")
    return redirect("ordonnances:demande", pk=objet.pk)


def _point(pk: int) -> PointDemande:
    return get_object_or_404(
        PointDemande.objects.select_related("demande__medecin", "patient", "acte__nomenclature",
                                            "acte__visite__lieu", "ordonnance"),
        pk=pk,
    )


@require_http_methods(["GET", "POST"])
def basculer(request, point_pk):
    """# DÉCISION PROVISOIRE : proposée seulement pour une demande « sans réponse » (second
    délai dépassé), jamais avant.

    Proposition « facture totale au payeur » après le second délai : exécutée
    seulement sur confirmation explicite, acte par acte (§6.3 Suivi)."""
    point = _point(point_pk)
    ligne = _ligne_point(point, point.demande)
    retour = reverse("ordonnances:demande", args=[point.demande_id])
    if not ligne["peut_basculer"]:
        messages.error(request, "La facture totale au payeur n'est proposée que pour un acte "
                                "encore en attente d'un médecin sans réponse après le second délai.")
        return redirect(retour)
    motif = (f"Le Dr {point.demande.medecin} n'a pas répondu après le second délai.")
    return _confirmer_bascule(request, point.acte, motif=motif,
                              url_action=reverse("ordonnances:basculer", args=[point.pk]),
                              url_retour=retour)


def _confirmer_bascule(request, acte: Acte, *, motif: str, url_action: str, url_retour: str):
    """Page de confirmation puis bascule, acte par acte, sur confirmation explicite."""
    contexte = {
        "onglet": "demandes", "acte": acte, "patient": acte.patient, "motif": motif,
        "url_action": url_action, "url_retour": url_retour,
        "total": acte.montant_acte + acte.indemnite_forfaitaire + acte.indemnite_kilometrique,
    }
    if request.method == "POST":
        if request.POST.get("confirmation") != "oui":
            messages.error(request, "Cochez la confirmation pour facturer le payeur en totalité.")
            return render(request, "ordonnances/basculer.html", contexte, status=422)
        try:
            acte = demandes.basculer_vers_payeur(acte, request.user)
        except (ValidationError, ValueError, LookupError) as erreur:
            texte = "; ".join(erreur.messages) if isinstance(erreur, ValidationError) else str(erreur)
            messages.error(request, f"Bascule impossible : {texte}")
            return redirect(url_retour)
        logger.info("acte_bascule_payeur acte=%s", acte.pk)
        messages.success(request, f"Acte du {acte.date:%d/%m/%Y} facturé en totalité au payeur "
                                  f"(circuit {acte.circuit}).")
        return redirect(url_retour)
    return render(request, "ordonnances/basculer.html", contexte)


@require_http_methods(["GET", "POST"])
def basculer_acte(request, pk):
    """Proposition « facture totale au payeur » pour un acte en attente de la décision de
    la CPAM (ordonnance de régularisation reçue, pas encore recevable) : ouverte dès la
    réception, exécutée seulement sur confirmation explicite (brief §7, §6.3 Suivi)."""
    acte = get_object_or_404(Acte.objects.select_related("patient", "nomenclature",
                                                         "visite__lieu"), pk=pk)
    ordonnance = services.ordonnance_courante(acte)
    retour = (reverse("ordonnances:fiche", args=[ordonnance.pk]) if ordonnance is not None
              else reverse("ordonnances:demandes"))
    motifs = services.motifs_attente_cpam(acte)
    if not motifs:
        messages.error(request, "La facture totale n'est proposée ici que pour un acte en "
                                "attente de la décision de la CPAM.")
        return redirect(retour)
    motif = ("L'ordonnance de régularisation est reçue mais pas encore recevable ("
             + " ; ".join(EXPLICATIONS_ATTENTE_CPAM[nc].lower() for nc in motifs)
             + "). Vous pouvez aussi attendre la réponse de la CPAM : le changement du "
               "paramètre débloquera l'acte sans nouvelle saisie.")
    return _confirmer_bascule(request, acte, motif=motif,
                              url_action=reverse("ordonnances:basculer_acte", args=[acte.pk]),
                              url_retour=retour)


@require_http_methods(["GET", "POST"])
def recevoir(request, point_pk):
    """« Ordonnance corrigée reçue » : une NOUVELLE ordonnance, à contrôler ; l'ancienne
    reste intacte (§6.3 « Réception »)."""
    point = _point(point_pk)
    if not point.actif:
        messages.error(request, "Ce point de la demande est déjà résolu.")
        return redirect("ordonnances:demande", pk=point.demande_id)
    medecin = point.demande.medecin
    status = 200
    if request.method == "POST":
        form = f.ReceptionForm(medecin, request.POST, request.FILES)
        if form.is_valid():
            try:
                ordonnance = demandes.recevoir_ordonnance_corrigee(
                    point, form.contenu, nom=_nom_fichier("ordonnance-corrigee", form.extension),
                    date_ordonnance=form.cleaned_data["date_ordonnance"],
                    prescripteur=form.cleaned_data["prescripteur"], utilisateur=request.user,
                )
            except (demandes.DemandeInvalide, services.OrdonnanceInvalide) as erreur:
                form.add_error(None, str(erreur))
            else:
                messages.success(request, "Ordonnance corrigée enregistrée telle quelle : "
                                          "contrôlez-la pour débloquer l'acte.")
                return redirect("ordonnances:fiche", pk=ordonnance.pk)
        status = 422
    else:
        form = f.ReceptionForm(medecin)
    return render(request, "ordonnances/recevoir.html", {
        "onglet": "demandes", "point": point, "form": form, "patient": point.patient,
        "dossier_patient": point.patient,
    }, status=status)


@require_POST
def repondre_ald(request, point_pk):
    """Réponse du médecin sur l'ALD : met à jour la fiche patient (oui ou non)."""
    point = _point(point_pk)
    reponse = request.POST.get("ald")
    if reponse not in ("oui", "non"):
        messages.error(request, "Réponse attendue : oui ou non.")
        return redirect("ordonnances:demande", pk=point.demande_id)
    try:
        demandes.repondre_ald(point, reponse == "oui", request.user)
    except (demandes.DemandeInvalide, ValidationError, ValueError) as erreur:
        messages.error(request, f"Réponse non enregistrée : {erreur}")
        return redirect("ordonnances:demande", pk=point.demande_id)
    messages.success(request, "Réponse sur l'ALD enregistrée sur la fiche du patient.")
    return redirect("ordonnances:demande", pk=point.demande_id)


# --- Paramètres --------------------------------------------------------------------------

AIDE_CPAM = "Décision à confirmer avec votre CPAM (brief §14)."
# Décision D20, expliquée en deux phrases simples avec un exemple.
AIDE_REGULARISATION = (
    "Quand un médecin vous renvoie une ordonnance corrigée, il la date du jour où il "
    "l'écrit, donc après le bilan. Coché (réglage conseillé), cette ordonnance est "
    "acceptée et le bilan part normalement vers l'Assurance Maladie : par exemple, un "
    "bilan fait le 2 mars avec une ordonnance corrigée datée du 16 mars est accepté."
)
GROUPES_PARAMETRES = (
    ("Dates des ordonnances", (
        ("regularisation_posterieure_acceptee", AIDE_REGULARISATION),
        ("ordonnance_du_jour_acceptee",
         "Une ordonnance datée du jour même du bilan est-elle acceptée ? Coché : oui. "
         + AIDE_CPAM),
        ("ald_inconnue_suit_ordonnance",
         "La fiche du patient ne dit pas s'il a une ALD (maladie de longue durée prise en "
         "charge à 100 %) : décoché, la question est posée au médecin ; coché, on suit ce "
         "qu'indique l'ordonnance."),
    )),
    ("Délais d'attente du médecin", (
        ("relance_jours", "Nombre de jours après l'envoi avant de proposer de relancer le "
                          "médecin."),
        ("bascule_jours", "Nombre de jours après l'envoi, sans réponse, avant de proposer "
                          "de facturer la totalité à la famille. Doit dépasser le délai de "
                          "relance."),
    )),
    ("Moyens de contact des médecins", (
        ("ordre_canaux", "Ordre utilisé pour un médecin qui n'a pas son propre ordre sur sa "
                         "fiche : le courrier part par le premier moyen dont l'adresse est "
                         "connue."),
        ("libelle_canal_email", ""),
        ("libelle_canal_apicrypt", ""),
        ("libelle_canal_mssante", ""),
        ("libelle_canal_courrier", ""),
        ("prefixe_objet_relance", ""),
    )),
    ("Libellé demandé au médecin", (
        ("mode_libelle", "Intitulé de l'acte, libellé officiel « Bilan orthophonique avec "
                         "rééducation si nécessaire », ou les deux ? À valider avec la CPAM."),
        ("libelle_ngap", ""),
    )),
    ("Courrier pour un patient vu chez lui", (
        ("introduction_domicile_realises",
         "Utilisé quand tous les patients du courrier vivent chez eux : pas de « à la "
         "demande de ». Gardez {etablissement} : il est remplacé par le mot ci-dessous."),
        ("introduction_domicile_a_venir", ""),
        ("designation_domicile", "Par exemple « à domicile » : « J'ai réalisé à domicile "
                                 "les bilans orthophoniques ci-dessous. »"),
    )),
)
_DEJA = {c for _, champs in GROUPES_PARAMETRES for c, _ in champs}
GROUPES_PARAMETRES += (
    ("Textes du courrier (annexe G)", tuple(
        (c, "Gardez les variables entre accolades indiquées dans le libellé ; un texte "
            "invalide est refusé.") for c in CHAMPS_PARAMETRES if c not in _DEJA)),
)
AIDES_PARAMETRES = {c: aide for _, champs in GROUPES_PARAMETRES for c, aide in champs}


def _texte_recontroles(recontroles) -> str:
    """Après la modification : ce que le recontrôle a fait (nombres seulement)."""
    textes = []
    for r in recontroles or ():
        texte = (f"{len(r.ordonnances)} ordonnance(s) recontrôlée(s), "
                 f"{len(r.actes_debloques)} acte(s) débloqué(s)")
        if r.actes_remis_en_attente:
            texte += f", {len(r.actes_remis_en_attente)} acte(s) remis en attente"
        if r.echecs:
            texte += f", {len(r.echecs)} recontrôle(s) impossible(s) : voir les ordonnances"
        textes.append(texte + ".")
    return " ".join(textes)


def _aide_parametre(parametres: ParametresOrdonnances, champ: str, recontroles=()) -> str:
    aide = AIDES_PARAMETRES.get(champ, "")
    if champ not in services.CHAMPS_PARAMETRES_CONTROLE:
        return aide
    morceaux = []
    fait = _texte_recontroles(recontroles)
    if fait:
        morceaux.append(f"Réglage enregistré : {fait}")
    # Avant la modification : combien d'ordonnances le changement recontrôlerait.
    n = services.prevoir_recontrole(champ, not bool(getattr(parametres, champ)))
    morceaux.append(f"Si vous modifiez ce réglage : {n} ordonnance(s) seront recontrôlées "
                    "(cases déjà cochées, sans nouvelle saisie ; les actes déjà facturés ne "
                    "changent pas).")
    return " ".join([aide] + morceaux).strip()


def lignes_ordre_canaux(parametres: ParametresOrdonnances) -> list[dict]:
    return [{"canal": canal, "libelle": LIBELLES_CANAUX[canal]}
            for canal in demandes.ordre_par_defaut(parametres)]


def rendre_ordre_canaux(parametres: ParametresOrdonnances, *, etat: str = "") -> str:
    """Ordre par défaut des moyens de contact : boutons « Monter » / « Descendre »."""
    return mark_safe(render_to_string("ordonnances/_ordre_canaux.html", {
        "lignes": lignes_ordre_canaux(parametres),
        "aide": AIDES_PARAMETRES.get("ordre_canaux", ""),
        "etat": etat,
    }))


@require_POST
def ordre_canaux(request):
    """Monte ou descend d'un rang un moyen de contact dans l'ordre par défaut (D22).
    L'ordre enregistré cite toujours les quatre moyens."""
    objet = ParametresOrdonnances.charger()
    ordre = demandes.ordre_par_defaut(objet)
    canal, sens = request.POST.get("canal", ""), request.POST.get("sens", "")
    if canal not in ordre or sens not in ("monter", "descendre"):
        return HttpResponse(rendre_ordre_canaux(objet, etat="erreur"), status=422)
    i = ordre.index(canal)
    j = i - 1 if sens == "monter" else i + 1
    if 0 <= j < len(ordre):
        ordre[i], ordre[j] = ordre[j], ordre[i]
        with transaction.atomic():
            objet.ordre_canaux = ordre
            objet.full_clean()
            objet.save(update_fields=["ordre_canaux", "modifie_le"])
            tracer("modification", objet, utilisateur=request.user, champ="ordre_canaux")
        logger.info("parametre_ordonnances champ=ordre_canaux")
    if request.headers.get("HX-Request"):
        return HttpResponse(rendre_ordre_canaux(ParametresOrdonnances.charger(), etat="ok"))
    return redirect(reverse("ordonnances:parametres") + "#ordre-canaux")


def rendre_parametre(parametres: ParametresOrdonnances, champ: str, *, form=None,
                     etat: str = "", erreurs=(), recontroles=()) -> str:
    if champ == "ordre_canaux" and form is None and not erreurs:
        return rendre_ordre_canaux(parametres, etat=etat)
    form = form or f.formulaire_parametre(parametres, champ)
    lie = form[champ]
    id_bloc = f"param-ordonnances-bloc-{champ}"
    attrs = {
        "hx-post": reverse("ordonnances:parametre", args=[champ]),
        "hx-trigger": "change",
        "hx-target": f"#{id_bloc}",
        "hx-swap": "outerHTML",
        "hx-sync": "this:replace",
        "aria-describedby": f"{id_bloc}-etat",
    }
    erreurs = list(erreurs) + list(lie.errors)
    if erreurs:
        attrs["aria-invalid"] = "true"
    contexte = {
        "id_bloc": id_bloc,
        "id_controle": lie.id_for_label,
        "libelle": lie.label or champ,
        "aide": _aide_parametre(parametres, champ, recontroles),
        "controle": lie.as_widget(attrs=attrs),
        "est_case": lie.widget_type == "checkbox",
        "important": False,
        "vide_important": False,
        "etat": etat,
        "erreurs": erreurs,
    }
    return mark_safe(render_to_string("socle/_champ.html", contexte))


@require_GET
def parametres(request):
    objet = ParametresOrdonnances.charger()
    groupes = [(titre, [rendre_parametre(objet, c) for c, _ in champs])
               for titre, champs in GROUPES_PARAMETRES]
    return render(request, "ordonnances/parametres.html", {
        "onglet": "parametres", "groupes": groupes,
    })


def _messages_validation(erreur: ValidationError) -> list[str]:
    if hasattr(erreur, "error_dict"):
        return [m for liste in erreur.message_dict.values() for m in liste]
    return list(erreur.messages)


@require_POST
def parametre(request, champ):
    """Un paramètre enregistré seul après validation complète (délais cohérents, modèle
    de courrier accepté par les règles) ; refus en 422 avec le message."""
    if champ not in CHAMPS_PARAMETRES:
        raise Http404("Paramètre non éditable.")
    objet = ParametresOrdonnances.charger()
    form = f.formulaire_parametre(objet, champ, data=request.POST)
    if not form.is_valid():
        return HttpResponse(rendre_parametre(objet, champ, form=form, etat="erreur"), status=422)
    valeur = form.cleaned_data[champ]
    if valeur == getattr(objet, champ):
        return HttpResponse(rendre_parametre(ParametresOrdonnances.charger(), champ, etat="ok"))
    setattr(objet, champ, valeur)
    try:
        objet.full_clean()
    except ValidationError as erreur:
        return HttpResponse(rendre_parametre(ParametresOrdonnances.charger(), champ, form=form,
                                             etat="erreur", erreurs=_messages_validation(erreur)),
                            status=422)
    with transaction.atomic():
        # Un paramètre du contrôle qui change recontrôle les ordonnances concernées
        # (signal post_save) ; le résultat revient sur l'instance pour l'affichage.
        objet._utilisateur_modification = request.user
        objet.save(update_fields=[champ, "modifie_le"])
        tracer("modification", objet, utilisateur=request.user, champ=champ)
    logger.info("parametre_ordonnances champ=%s", champ)
    return HttpResponse(rendre_parametre(ParametresOrdonnances.charger(), champ, etat="ok",
                                         recontroles=getattr(objet, "_recontroles", ())))
