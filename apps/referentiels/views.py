"""Écrans des référentiels (brief §3, §6.1, §6.11) : arborescence Établissement › Patient ›
Historique, fiches lieu, patient et contact en édition en ligne, création rapide,
archivage, médecins à appeler.

Aucune vue de suppression : on archive, on ne supprime jamais (brief §3 et §7).
"""
import json
import logging
from collections.abc import Callable
from datetime import date

from django.contrib import messages
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, models, transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.socle import edition as ed
from apps.socle.journal import tracer
from apps.socle.models import Tache

from . import annuaire, coordonnees, creation, telephones
from . import ia as ia_contact
from .forms import (CreationContactForm, CreationContactLieForm, CreationContactRattacheForm,
                    CreationLieuForm, CreationNotaireForm, CreationPatientForm,
                    CreationPatientIciForm, EntiteForm, LienPatientForm, RattachementForm,
                    champs_a_reposter, entite_postee, entites_a_choisir,
                    formulaire_creation_assiste, medecins_du_lieu, question_entite)
from .models import (ALD, Canal, Contact, ContactPatient, EntiteFacturation, Lieu,
                     NumeroTelephone, Patient, RoleContact, SorteNumero, TypeContact, TypeLieu)
from .normalisation import cle

logger = logging.getLogger("ortho.referentiels")


# =====================================================================================
# Entité de facturation d'un patient : choix forcé (décision D12)
# =====================================================================================

MESSAGE_ENTITE_INVALIDE = "Choisissez une des entités proposées pour ce lieu."


def rattacher_entite(patient: Patient, entite: EntiteFacturation, utilisateur=None, *,
                     lieu_de_vie: Lieu | None = None) -> Patient:
    """Enregistre l'entité de facturation du patient (et, au besoin, son nouveau lieu de
    vie dans la même opération), trace au journal. ``ValidationError`` si l'entité
    n'appartient pas au lieu de vie ou est archivée."""
    from django.core.exceptions import ValidationError

    with transaction.atomic():
        lieu_avant = patient.lieu_de_vie_id
        if lieu_de_vie is not None:
            patient.lieu_de_vie = lieu_de_vie
        if entite.lieu_id != patient.lieu_de_vie_id or entite.est_archive:
            raise ValidationError(MESSAGE_ENTITE_INVALIDE)
        patient.entite_facturation = entite
        patient.full_clean()
        patient.save()
        if patient.lieu_de_vie_id != lieu_avant:
            tracer("modification", patient, utilisateur=utilisateur, champ="lieu_de_vie")
        tracer("patient_entite", patient, utilisateur=utilisateur, entite=entite.pk)
    logger.info("patient_entite patient=%s entite=%s", patient.pk, entite.pk)
    return patient


def fenetre_entite(*, patient_designation: str, lieu: Lieu, entites, action: str,
                   champs=(), lieu_de_vie=None, retour: str = "", annuler_url: str = "",
                   annuler_fermer: bool = False, annuler_libelle: str = "") -> dict:
    """Contexte du gabarit ``referentiels/_fenetre_entite.html``."""
    return {
        "question": question_entite(lieu, entites, patient_designation),
        "entites": list(entites), "action": action, "champs": list(champs),
        "lieu_de_vie": lieu_de_vie.pk if lieu_de_vie is not None else "",
        "retour": retour, "annuler_url": annuler_url, "annuler_fermer": annuler_fermer,
        "annuler_libelle": annuler_libelle,
    }


def fenetre_entite_du_patient(patient: Patient, retour: str, *,
                              sur_la_fiche: bool = False) -> dict | None:
    """Fenêtre pour un patient déjà enregistré dont le lieu de vie facture plusieurs
    entités et qui n'est rattaché à aucune (D12), sinon None. Elle revient à chaque
    ouverture de la page tant que le choix n'est pas fait ; la seule autre sortie sert à
    corriger un lieu de vie erroné (sur la fiche : fermer pour changer le champ ; ailleurs :
    ouvrir la fiche)."""
    if patient.est_archive:
        return None
    entites = entites_a_choisir(patient)
    if not entites:
        return None
    sortie = ({"annuler_fermer": True,
               "annuler_libelle": "Ce n'est pas son lieu de vie : le changer"} if sur_la_fiche
              else {"annuler_url": url_fiche(patient),
                    "annuler_libelle": "Ce n'est pas son lieu de vie : ouvrir sa fiche"})
    return fenetre_entite(
        patient_designation=patient.reference, lieu=patient.lieu_de_vie, entites=entites,
        action=reverse("referentiels:patient_entite", args=[patient.pk]), retour=retour,
        **sortie)


@require_POST
def patient_entite(request, pk: int):
    """Choix fait dans la fenêtre : entité (et nouveau lieu de vie éventuel) enregistrés,
    puis retour à la page d'origine."""
    from django.core.exceptions import ValidationError

    from apps.socle.middleware import url_sure

    objet = get_object_or_404(Patient.objects.select_related("lieu_de_vie"), pk=pk)
    retour = url_sure(request, request.POST.get("retour")) or url_fiche(objet)
    if _refuser_si_archive(request, objet):
        return redirect(retour)
    lieu_de_vie = None
    valeur_lieu = str(request.POST.get("lieu_de_vie") or "")
    if valeur_lieu.isdigit() and int(valeur_lieu) != objet.lieu_de_vie_id:
        lieu_de_vie = Lieu.objects.actifs().filter(pk=int(valeur_lieu)).first()
    entite = entite_postee(request.POST, lieu_de_vie or objet.lieu_de_vie)
    if entite is None:
        messages.error(request, MESSAGE_ENTITE_INVALIDE)
        return redirect(retour)
    try:
        rattacher_entite(objet, entite, request.user, lieu_de_vie=lieu_de_vie)
    except ValidationError as erreur:
        messages.error(request, " ".join(erreur.messages))
    else:
        messages.success(request, f"{objet.reference} est rattaché(e) à « {entite.nom} ».")
    return redirect(retour)


def url_fiche(objet) -> str:
    if isinstance(objet, Lieu):
        return reverse("referentiels:lieu", args=[objet.pk])
    if isinstance(objet, Patient):
        return reverse("referentiels:patient", args=[objet.pk])
    if isinstance(objet, Contact):
        return reverse("referentiels:contact", args=[objet.pk])
    if isinstance(objet, EntiteFacturation):
        return reverse("referentiels:lieu", args=[objet.lieu_id]) + f"#entite-{objet.pk}"
    raise TypeError(type(objet))


# =====================================================================================
# Historique d'un patient : point d'extension pour les lots suivants
# =====================================================================================

#: Fonctions `fournisseur(patient) -> list[(date, libellé, url)]`, ajoutées par les
#: lots actes, factures, ordonnances… via `enregistrer_historique`.
FOURNISSEURS_HISTORIQUE: list[Callable[[Patient], list[tuple[date, str, str]]]] = []


def enregistrer_historique(fournisseur):
    """Ajoute un fournisseur d'historique (utilisable en décorateur ; sans doublon)."""
    if fournisseur not in FOURNISSEURS_HISTORIQUE:
        FOURNISSEURS_HISTORIQUE.append(fournisseur)
    return fournisseur


def historique_patient(patient: Patient) -> list[tuple[date, str, str]]:
    """Éléments d'historique du patient, du plus récent au plus ancien."""
    elements = []
    for fournisseur in FOURNISSEURS_HISTORIQUE:
        elements.extend(fournisseur(patient))
    return sorted(elements, key=lambda e: e[0], reverse=True)


# =====================================================================================
# Édition en ligne des référentiels
# =====================================================================================
# Le socle (apps/socle/edition.py) déclare l'importance d'un champ par modèle, une fois
# pour toutes. Ici elle dépend de l'objet (type de contact, lieu en dotation globale,
# ALD « inconnue »), et certaines listes se limitent à l'objet (entités du lieu de vie).
# Contournement : ce rendu et cette vue reprennent les fonctions publiques du socle
# (formulaire, gabarit socle/_champ.html, config_pour, tracer) avec ces deux ajouts.

CHAMPS_MEDECIN = ("email", "adresse_apicrypt", "adeli", "rpps", "telephone_secretariat")
CHAMPS_AUTRE_CONTACT = ("email", "telephone_portable")
# Le médecin traitant reste signalé : c'est lui qui reçoit le compte rendu (D102 ne vise que
# l'ALD et le prescripteur).
CHAMPS_PATIENT_FACULTATIFS_DOTATION = frozenset({"ald", "ald_date", "prescripteur_habituel"})


def _config(objet):
    config = ed.config_pour(objet._meta.app_label, objet._meta.model_name)
    if config is None:
        raise ImproperlyConfigured(f"{objet._meta.label} n'est pas déclaré pour l'édition.")
    return config


def importants(objet) -> set[str]:
    """Champs importants de cet objet (signalés en gris quand ils sont vides)."""
    noms = set(_config(objet).importants)
    if isinstance(objet, Lieu) and objet.en_dotation_globale:
        noms.add("email_facturation")
    elif isinstance(objet, EntiteFacturation) and objet.lieu.en_dotation_globale:
        noms.add("email_facturation")
    elif isinstance(objet, Contact):
        noms.update(CHAMPS_MEDECIN if objet.type == TypeContact.MEDECIN else CHAMPS_AUTRE_CONTACT)
    elif isinstance(objet, Patient) and not objet.ald_et_prescripteur_exiges:
        # Décision D102 : le lieu de vie paie lui-même ses soins ; l'ALD et le médecin
        # (traitant, prescripteur habituel) ne changent rien à la facture : une ALD
        # « inconnue » ou un médecin manquant n'est plus signalé en gris.
        noms -= CHAMPS_PATIENT_FACULTATIFS_DOTATION
    return noms


def _vide(objet, champ: str) -> bool:
    if isinstance(objet, Contact) and objet.type == TypeContact.MEDECIN \
            and champ in ("email", "adresse_apicrypt"):
        return not objet.joignable_comme_medecin  # l'un OU l'autre suffit (brief §6.1)
    if isinstance(objet, Patient) and champ == "ald":
        return objet.ald == ALD.INCONNUE
    return ed.est_vide(objet._meta.get_field(champ).value_from_object(objet))


def _actif_ou(qs, pk):
    return qs.filter(Q(archive_le__isnull=True) | Q(pk=pk))


def _formulaire(objet, champ: str, data=None):
    form = ed.formulaire(objet, champ, data=data)
    f = form.fields[champ]
    if isinstance(objet, Patient):
        if champ == "lieu_de_vie":
            f.queryset = _actif_ou(Lieu.objects.all(), objet.lieu_de_vie_id)
        elif champ == "entite_facturation":
            f.queryset = _actif_ou(EntiteFacturation.objects.filter(lieu_id=objet.lieu_de_vie_id),
                                   objet.entite_facturation_id)
            f.empty_label = "Aucune (lieu sans entité distincte)"
        elif champ == "medecin_traitant":
            f.queryset = medecins_du_lieu(objet)
        elif champ == "prescripteur_habituel":
            f.queryset = _actif_ou(f.queryset, getattr(objet, f"{champ}_id"))
    return form


def id_bloc(objet, champ: str) -> str:
    meta = objet._meta
    return f"champ-{meta.app_label}-{meta.model_name}-{objet.pk}-{champ}"


def url_edition(objet, champ: str) -> str:
    return reverse("referentiels:edition", args=[objet._meta.model_name, objet.pk, champ])


CLE_LIBELLE, CLE_AIDE = "_libelle_ecran", "_aide_ecran"


def _affichage_ecran(request) -> dict:
    """Libellé et aide de l'écran renvoyés par le contrôle (voir ``rendre_champ``)."""
    libelle = (request.POST.get(CLE_LIBELLE) or "").strip()[:200]
    aide = (request.POST.get(CLE_AIDE) or "").strip()[:500]
    return {"libelle": libelle or None, "aide": aide}


def rendre_champ(objet, champ: str, *, form=None, etat: str = "", erreurs=(),
                 persistant=None, libelle: str | None = None, aide: str = "",
                 oob: bool = False) -> str:
    """Fragment HTML d'un champ éditable (même balisage que le socle)."""
    config = _config(objet)
    if champ not in config.champs:
        raise ImproperlyConfigured(f"{objet._meta.label}.{champ} n'est pas éditable.")
    form = form or _formulaire(objet, champ)
    lie = form[champ]
    bloc = id_bloc(objet, champ)
    reference = persistant or objet
    # Le socle n'affiche pas les erreurs « hors champ » (Model.clean) : on les ajoute.
    erreurs = list(erreurs) + list(lie.errors) + list(form.non_field_errors())
    attrs = {
        "hx-post": url_edition(objet, champ),
        "hx-trigger": "change",
        "hx-target": f"#{bloc}",
        "hx-swap": "outerHTML",
        "hx-sync": "this:replace",
        "aria-describedby": f"{bloc}-etat",
        # Même protection que apps/socle/edition.py : un contrôle sans classe pouvait
        # rester affiché « Enregistrement… » après un échange HTMX (22/11/2026).
        "class": "controle-champ",
    }
    if erreurs:
        attrs["aria-invalid"] = "true"
    if libelle or aide:
        # Libellé et aide propres à l'écran : renvoyés avec la saisie pour que le fragment
        # rendu après l'enregistrement (ou le refus) les garde (sinon le libellé du modèle
        # remplace celui de l'écran et l'aide disparaît, justement quand il y a une erreur).
        attrs["hx-vals"] = json.dumps({CLE_LIBELLE: libelle or "", CLE_AIDE: aide or ""},
                                      ensure_ascii=False)
    if config.modifiable and not config.modifiable(reference):
        attrs["disabled"] = True
    important = champ in importants(reference)
    contexte = {
        "id_bloc": bloc,
        "id_controle": lie.id_for_label,
        "libelle": libelle or (lie.label or champ),
        "aide": aide,
        "controle": lie.as_widget(attrs=attrs),
        "est_case": lie.widget_type == "checkbox",
        "important": important,
        "vide_important": important and _vide(reference, champ),
        "etat": etat,
        "erreurs": erreurs,
    }
    html = render_to_string("socle/_champ.html", contexte)
    if oob:
        html = html.replace('<div class="champ', '<div hx-swap-oob="true" class="champ', 1)
    return mark_safe(html)


#: Champs à re-rendre (hors bande, hx-swap-oob) quand un champ change.
def _dependants(objet, champ: str) -> list[tuple[object, str]]:
    if isinstance(objet, Lieu) and champ == "mode_facturation":
        return [(objet, "email_facturation")] + [
            (e, "email_facturation") for e in objet.entites.select_related("lieu")]
    if isinstance(objet, Contact):
        if champ == "type":
            return [(objet, c) for c in (*CHAMPS_MEDECIN, "telephone_portable")]
        if champ in ("email", "adresse_apicrypt"):
            return [(objet, "adresse_apicrypt" if champ == "email" else "email")]
    if isinstance(objet, Patient) and champ == "lieu_de_vie":
        return [(objet, "entite_facturation")]
    return []


MESSAGE_LIEU_EN_ATTENTE = ("Ce lieu facture séparément plusieurs entités : choisissez-en une "
                           "dans la fenêtre pour terminer le changement de lieu.")


def _lieu_de_vie_a_plusieurs_entites(request, patient: Patient, ecran: dict):
    """Nouveau lieu de vie qui facture plusieurs entités (D12) : rien n'est enregistré ;
    la réponse remet le champ à sa valeur et ouvre la fenêtre de choix, qui enregistrera
    le lieu et l'entité ensemble (``patient_entite``). None si rien à demander."""
    valeur = str(request.POST.get("lieu_de_vie") or "")
    if not valeur.isdigit() or int(valeur) == patient.lieu_de_vie_id:
        return None
    nouveau = Lieu.objects.actifs().filter(pk=int(valeur)).first()
    if nouveau is None:
        return None
    entites = entites_a_choisir(patient, nouveau)
    if not entites:
        return None
    persistant = Patient.objects.get(pk=patient.pk)
    champ_html = rendre_champ(persistant, "lieu_de_vie", etat="erreur",
                              erreurs=[MESSAGE_LIEU_EN_ATTENTE], **ecran)
    fenetre = fenetre_entite(
        patient_designation=patient.reference, lieu=nouveau, entites=entites,
        action=reverse("referentiels:patient_entite", args=[patient.pk]), lieu_de_vie=nouveau,
        retour=url_fiche(patient), annuler_fermer=True,
        annuler_libelle="Garder l'ancien lieu de vie")
    zone = render_to_string("referentiels/_zone_fenetre.html",
                            {"fenetre": fenetre, "oob": True}, request=request)
    return HttpResponse(champ_html + zone)


#: Champs dont le changement modifie l'arborescence de gauche.
CHAMPS_ARBRE = {"lieu": {"nom_affichage", "nom_simple", "type"},
                "patient": {"nom", "prenom", "lieu_de_vie", "date_naissance"}}


@require_POST
def edition(request, modele: str, pk: int, champ: str) -> HttpResponse:
    config = ed.config_pour("referentiels", modele)
    if config is None or champ not in config.champs:
        raise Http404("Champ non éditable.")
    gestionnaire = config.modele._default_manager
    objet = get_object_or_404(gestionnaire, pk=pk)
    ecran = _affichage_ecran(request)

    if config.modifiable and not config.modifiable(objet):
        return HttpResponse(rendre_champ(objet, champ, etat="erreur",
                                         erreurs=["Cet élément est archivé : il n'est plus modifiable."],
                                         **ecran),
                            status=409)

    if isinstance(objet, Patient) and champ == "lieu_de_vie":
        reponse = _lieu_de_vie_a_plusieurs_entites(request, objet, ecran)
        if reponse is not None:
            return reponse
    if isinstance(objet, Patient) and champ == "lieu_de_vie" and objet.entite_facturation_id:
        # DÉCISION PROVISOIRE : changer de lieu de vie retire l'entité de facturation
        # de l'ancien lieu (elle doit appartenir au lieu de vie).
        if str(objet.entite_facturation.lieu_id) != request.POST.get("lieu_de_vie", ""):
            objet.entite_facturation = None

    form = _formulaire(objet, champ, data=request.POST)
    if not form.is_valid():
        persistant = gestionnaire.get(pk=pk)
        return HttpResponse(rendre_champ(objet, champ, form=form, etat="erreur",
                                         persistant=persistant, **ecran), status=422)

    change = form.has_changed()
    if change:
        try:
            with transaction.atomic():
                form.save()
                tracer("modification", objet, utilisateur=request.user, champ=champ)
        except IntegrityError:
            persistant = gestionnaire.get(pk=pk)
            return HttpResponse(rendre_champ(
                objet, champ, form=form, etat="erreur", persistant=persistant,
                erreurs=["Cette valeur est déjà utilisée par un autre élément."], **ecran),
                status=422)
        logger.info("edition objet=%s#%s champ=%s", objet._meta.label_lower, objet.pk, champ)

    objet = gestionnaire.get(pk=pk)
    morceaux = [rendre_champ(objet, champ, etat="ok", **ecran)]
    if change:
        morceaux += [rendre_champ(o, c, oob=True) for o, c in _dependants(objet, champ)]
        if isinstance(objet, Patient) and champ in ("mesure_protection", "date_deces"):
            morceaux.append(render_to_string("referentiels/_bandeaux_patient.html",
                                             {**_bandeaux(objet), "oob": True}))
        if isinstance(objet, Patient) and champ == "date_deces":
            morceaux.append(render_to_string("referentiels/_succession.html", {
                "patient": objet, "notaire": objet.notaire() if objet.est_decede else None,
                "form_notaire": CreationNotaireForm(auto_id="nouveau-notaire-%s"),
                "oob": True}, request=request))
    reponse = HttpResponse("".join(morceaux))
    if change and champ in CHAMPS_ARBRE.get(modele, ()):
        reponse["HX-Trigger"] = "dossiers-modifies"
    return reponse


# =====================================================================================
# Arborescence Établissement › Patient › Historique
# =====================================================================================

def _jetons(q: str) -> list[str]:
    return cle(q).split()


def _correspond(cle_rapprochement: str, jetons: list[str]) -> bool:
    return all(j in cle_rapprochement for j in jetons)


def donnees_arbre(q: str = "", archives: bool = False, lieu_courant: int | None = None,
                  patient_courant: int | None = None) -> list[dict]:
    """Lieux et patients de l'arborescence : deux requêtes, quel que soit leur nombre."""
    jetons = _jetons(q)
    lieux = Lieu.objects.all()
    patients = Patient.objects.all()
    if not archives:
        lieux = lieux.filter(Q(archive_le__isnull=True) | Q(pk=lieu_courant))
        patients = patients.filter(Q(archive_le__isnull=True) | Q(pk=patient_courant))
    if jetons:
        q_lieu, q_patient = Q(), Q()
        for j in jetons:
            q_lieu &= Q(cle_rapprochement__contains=j)
            q_patient &= Q(cle_rapprochement__contains=j)
        lieux_trouves = lieux.filter(q_lieu)
        patients_trouves = patients.filter(q_patient)
        lieux = lieux.filter(Q(pk__in=lieux_trouves.values("pk"))
                             | Q(pk__in=patients_trouves.values("lieu_de_vie_id")))
        patients = patients.filter(q_patient | Q(lieu_de_vie__in=lieux_trouves.values("pk")))
    lieux = list(lieux.only("pk", "nom_affichage", "type", "archive_le", "cle_rapprochement")
                 .order_by("nom_affichage", "pk"))
    par_lieu: dict[int, list[Patient]] = {}
    for p in patients.only("pk", "nom", "prenom", "lieu_de_vie_id", "archive_le",
                           "date_naissance", "cle_rapprochement").order_by("nom", "prenom", "pk"):
        par_lieu.setdefault(p.lieu_de_vie_id, []).append(p)
    resultat = []
    for lieu in lieux:
        siens = par_lieu.get(lieu.pk, [])
        ouvert = lieu.pk == lieu_courant or any(p.pk == patient_courant for p in siens)
        if jetons and not _correspond(lieu.cle_rapprochement, jetons):
            siens = [p for p in siens if _correspond(p.cle_rapprochement, jetons)]
            ouvert = True
        resultat.append({"lieu": lieu, "patients": siens, "ouvert": ouvert})
    return resultat


def contexte_arbre(q="", archives=False, lieu=None, patient=None) -> dict:
    lieu_id = lieu.pk if lieu else (patient.lieu_de_vie_id if patient else None)
    return {
        "noeuds": donnees_arbre(q, archives, lieu_id, patient.pk if patient else None),
        "q": q,
        "archives": archives,
        "lieu_courant": lieu_id,
        "patient_courant": patient,
        "historique": historique_patient(patient) if patient else [],
        "courant": f"patient:{patient.pk}" if patient else (f"lieu:{lieu.pk}" if lieu else ""),
    }


@require_GET
def arbre(request):
    """Fragment HTMX de l'arborescence filtrée (`?q=…&archives=1&courant=patient:12`)."""
    lieu = patient = None
    genre, _, ident = request.GET.get("courant", "").partition(":")
    if ident.isdigit():
        if genre == "patient":
            patient = Patient.objects.filter(pk=int(ident)).first()
        elif genre == "lieu":
            lieu = Lieu.objects.filter(pk=int(ident)).first()
    contexte = contexte_arbre(request.GET.get("q", "").strip()[:100],
                              request.GET.get("archives") == "1", lieu, patient)
    return render(request, "referentiels/_arbre_liste.html", contexte)


# =====================================================================================
# Établissements : entrée de la hiérarchie Établissement › Patient › Acte (refonte D141)
# =====================================================================================

def _contexte_etablissements(q: str, archives: bool) -> dict:
    noeuds = donnees_arbre(q, archives)
    return {
        "q": q, "archives": archives,
        "etablissements": [n for n in noeuds if n["lieu"].type != TypeLieu.DOMICILE],
        "domiciles": [n for n in noeuds if n["lieu"].type == TypeLieu.DOMICILE],
        "recherche_en_cours": bool(_jetons(q)),
    }


@require_GET
def etablissements(request):
    """Liste des établissements (et des domiciles), avec recherche d'un lieu ou d'un patient."""
    contexte = _contexte_etablissements(request.GET.get("q", "").strip()[:100],
                                        request.GET.get("archives") == "1")
    if request.headers.get("HX-Request"):
        return render(request, "referentiels/_etablissements_liste.html", contexte)
    return render(request, "referentiels/etablissements.html", contexte)


# =====================================================================================
# Création rapide
# =====================================================================================

def _creation(request, form, *, titre: str, gabarit_aide: str = "", fenetre=None, extra=None):
    """Valide, signale les doublons probables, crée puis ouvre la fiche (mêmes règles que
    la fenêtre « + » : ``creation.creer_fiche``).

    ``fenetre(form, entites)`` : contexte de la fenêtre de choix obligatoire de l'entité à
    afficher avant de créer (décision D12).
    """
    doublons = []
    contexte_fenetre = None
    if request.method == "POST":
        resultat = creation.creer_fiche(form, request.POST, request.user)
        if resultat.cree:
            if request.POST.get("suite") == "programmer" and isinstance(resultat.objet, Patient):
                # « Créer et programmer la visite » : on enchaîne sur le jour de la visite.
                messages.success(request, "Patient créé. Choisissez maintenant le jour de la "
                                          "visite.")
                return redirect("actes:programmer", pk=resultat.objet.pk)
            messages.success(request, "Créé : complétez la fiche, chaque champ s'enregistre seul.")
            return redirect(url_fiche(resultat.objet))
        doublons = resultat.doublons
        if resultat.entites and fenetre:
            contexte_fenetre = fenetre(form, resultat.entites)
    return render(request, "referentiels/creation.html", {
        "titre": titre, "form": form, "doublons": doublons, "aide": gabarit_aide,
        "fenetre": contexte_fenetre, "suite": request.POST.get("suite", ""),
        "creation_patient": isinstance(form.instance, Patient), **(extra or {}),
    })


def creer_lieu(request):
    form = CreationLieuForm(request.POST or None)
    return _creation(request, form, titre="Nouveau lieu")


def creer_patient(request):
    initial = {}
    lieu = request.GET.get("lieu", "")
    if lieu.isdigit():
        initial["lieu_de_vie"] = int(lieu)
    form = CreationPatientForm(request.POST or None, initial=initial)

    def fenetre(form, entites):
        """Lieu de vie à plusieurs entités : la création attend le choix (D12)."""
        return fenetre_entite(
            patient_designation=form.instance.reference, lieu=form.cleaned_data["lieu_de_vie"],
            entites=entites, action=request.get_full_path(),
            champs=champs_a_reposter(request.POST),
            annuler_fermer=True, annuler_libelle="Revenir au formulaire sans créer")

    return _creation(request, form, titre="Nouveau patient", fenetre=fenetre)


def creer_contact(request):
    initial = {}
    if request.GET.get("type") in TypeContact.values:
        initial["type"] = request.GET["type"]
    # Assistant : champs trouvés dans un texte collé (``?assistant=<demande>``), à vérifier
    # avant de créer ; rien n'est créé sans le bouton « Créer ».
    demande = ia_contact.demande_de_creation(request.GET.get("assistant"))
    trouves = ia_contact.champs_pour_creation(demande)
    if trouves:
        initial.update(trouves)
        form = formulaire_creation_assiste(trouves, request.POST or None, initial=initial)
    else:
        form = CreationContactForm(request.POST or None, initial=initial)
    return _creation(request, form, titre="Nouveau contact",
                     extra=_contexte_assistant_creation(request, demande, trouves))


# --- Assistant : remplir une fiche contact depuis un texte collé ----------------------------
# L'assistant propose, l'utilisatrice vérifie (apps/referentiels/ia.py). Le texte collé
# reste dans la demande (base locale), jamais dans un journal.


def _contexte_assistant_creation(request, demande, trouves) -> dict:
    from apps.assistant import services as assistant

    actif = assistant.actif()
    if not actif and demande is None:
        return {}
    libelles = [ia_contact._libelle(c) for c in ia_contact.CHAMPS_FICHE if c in trouves]
    return {"assistant_creation": {
        "actif": actif,
        "demande": demande,
        "ouverte": demande is not None and demande.ouverte,
        "trouves": libelles,
        "rien": (demande is not None and demande.statut == "terminee" and not trouves),
        "type": request.GET.get("type", "") if request.GET.get("type") in TypeContact.values
        else "",
        "patience": "Cela peut prendre quelques minutes ; vous pouvez continuer à travailler.",
    }}


@require_POST
def contact_texte_creation(request):
    """« Remplir avec l'assistant » de la création rapide : mise en file, puis retour au
    formulaire, qui se pré-remplira quand l'assistant aura lu le texte."""
    from django.core.exceptions import ValidationError

    type_ = request.POST.get("type", "")
    suite = reverse("referentiels:creer_contact")
    parametres = {"type": type_} if type_ in TypeContact.values else {}
    try:
        demande = ia_contact.demander_pour_creation(request.POST.get("texte"), request.user)
    except ValidationError as erreur:
        messages.error(request, " ".join(erreur.messages))
        demande = None
    else:
        if demande is None:
            messages.info(request, "L'assistant est éteint ou pas encore réglé (écran "
                                   "Assistant).")
    if demande is not None:
        parametres["assistant"] = demande.pk
    from urllib.parse import urlencode

    return redirect(suite + (f"?{urlencode(parametres)}" if parametres else ""))


@require_GET
def contact_texte_creation_etat(request):
    """Suivi de la lecture pendant la création : le même fragment tant qu'elle est en
    cours ; ensuite la page se recharge (HX-Refresh) pour afficher le formulaire rempli."""
    demande = ia_contact.demande_de_creation(request.GET.get("assistant"))
    if demande is None or not demande.ouverte:
        reponse = HttpResponse("")
        reponse["HX-Refresh"] = "true"
        return reponse
    return render(request, "referentiels/_assistant_creation_etat.html", {
        "demande": demande,
        "patience": "Cela peut prendre quelques minutes ; vous pouvez continuer à travailler.",
    })


@require_POST
def contact_texte(request, pk: int):
    """« Remplir avec l'assistant » sur la fiche d'un contact : nouvelle lecture en file ;
    la réponse est le bloc des propositions (il se rafraîchit seul)."""
    from django.core.exceptions import ValidationError

    from apps.assistant import rendu

    objet = get_object_or_404(Contact, pk=pk)
    message = ""
    demande = None
    if objet.est_archive:
        message = "Ce contact est archivé : sa fiche n'est plus modifiable."
    else:
        try:
            demande = ia_contact.demander_pour_fiche(objet, request.POST.get("texte"),
                                                     request.user)
        except ValidationError as erreur:
            message = " ".join(erreur.messages)
        else:
            if demande is None:
                message = "L'assistant est éteint ou pas encore réglé (écran Assistant)."
    if request.headers.get("HX-Request") != "true":
        if message:
            messages.error(request, message)
        return redirect(url_fiche(objet) + "#assistant-texte")
    html = rendu.rendre_bloc(objet._meta.label_lower, objet.pk, ia_contact.TITRE_BLOC,
                             message=message, competences=ia_contact.CODE)
    reponse = HttpResponse(html)
    if demande is not None:
        reponse["HX-Trigger-After-Swap"] = rendu.EVENEMENT
    return reponse


def _contexte_champs_contact(objet: Contact) -> dict:
    from apps.assistant import services as assistant

    return {"contact": objet, "assistant_actif": assistant.actif(),
            **contexte_numeros(objet)}


# =====================================================================================
# Autres numéros de téléphone d'une fiche (décision D124)
# =====================================================================================

MODELES_NUMEROS = {"contact": Contact, "lieu": Lieu}


def id_numeros(fiche) -> str:
    return f"numeros-{'lieu' if isinstance(fiche, Lieu) else 'contact'}-{fiche.pk}"


def contexte_numeros(fiche, *, message: str = "", erreur: str = "", retire=None,
                     saisie: dict | None = None) -> dict:
    """Bloc « Autres numéros » d'une fiche : liste (bouton « Appeler » et « Retirer » par
    numéro), ajout en un geste, numéros lus dans un e-mail à accepter."""
    modele = "lieu" if isinstance(fiche, Lieu) else "contact"
    return {"numeros": {
        "fiche": fiche, "modele": modele, "id": id_numeros(fiche),
        "autres": list(telephones.autres_actifs(fiche)),
        "modifiable": not fiche.est_archive,
        "sortes": SorteNumero.choices,
        "code_proposition": telephones.CODE,
        # Le bloc d'un lieu se recharge seul après une proposition acceptée ; sur la fiche
        # d'un contact, c'est la zone des champs qui l'englobe qui se recharge.
        "recharger": modele == "lieu",
        "message": message, "erreur": erreur, "retire": retire,
        "saisie": saisie or {},
    }}


def _rendre_numeros(request, fiche, *, status: int = 200, **extra):
    if request.headers.get("HX-Request"):
        return render(request, "referentiels/_numeros.html", contexte_numeros(fiche, **extra),
                      status=status)
    if extra.get("erreur"):
        messages.error(request, extra["erreur"])
    elif extra.get("message"):
        messages.success(request, extra["message"])
    return redirect(url_fiche(fiche) + f"#{id_numeros(fiche)}")


def _fiche_numeros(modele: str, pk: int):
    classe = MODELES_NUMEROS.get(modele)
    if classe is None:
        raise Http404("Type de fiche inconnu.")
    return get_object_or_404(classe, pk=pk)


@require_GET
def numeros(request, modele: str, pk: int):
    fiche = _fiche_numeros(modele, pk)
    return render(request, "referentiels/_numeros.html", contexte_numeros(fiche))


@require_POST
def numero_ajouter(request, modele: str, pk: int):
    """Ajoute un numéro aux « Autres numéros » de la fiche, sans la quitter."""
    fiche = _fiche_numeros(modele, pk)
    saisie = {"numero": request.POST.get("numero", "")[:40],
              "sorte": request.POST.get("sorte", ""),
              "note": request.POST.get("note", "")[:telephones.NOTE_MAX]}
    try:
        ajout = telephones.ajouter(fiche, saisie["numero"], sorte=saisie["sorte"],
                                   note=saisie["note"], regle=telephones.AUTRES,
                                   utilisateur=request.user, source="fiche")
    except ValidationError as erreur:
        return _rendre_numeros(request, fiche, status=422, erreur=" ".join(erreur.messages),
                               saisie=saisie)
    return _rendre_numeros(request, fiche, message=f"Numéro {ajout.numero} ajouté.")


def _autre_numero(pk: int):
    autre = get_object_or_404(NumeroTelephone, pk=pk)
    return autre, autre.fiche


@require_POST
def numero_retirer(request, pk: int):
    """Retire un numéro : archivé (gardé en base avec sa date), « Remettre » possible."""
    autre, fiche = _autre_numero(pk)
    try:
        telephones.retirer(autre, request.user)
    except ValidationError as erreur:
        return _rendre_numeros(request, fiche, status=422, erreur=" ".join(erreur.messages))
    return _rendre_numeros(request, fiche, message=f"Numéro {autre.numero} retiré de la fiche.",
                           retire=autre)


@require_POST
def numero_remettre(request, pk: int):
    autre, fiche = _autre_numero(pk)
    try:
        telephones.remettre(autre, request.user)
    except ValidationError as erreur:
        return _rendre_numeros(request, fiche, status=422, erreur=" ".join(erreur.messages))
    return _rendre_numeros(request, fiche, message=f"Numéro {autre.numero} remis sur la fiche.")


@require_GET
def contact_champs(request, pk: int):
    """Champs de la fiche, rechargés quand une proposition de l'assistant est acceptée
    (zone unique de la page qui écoute « assistant-change »)."""
    objet = get_object_or_404(Contact, pk=pk)
    return render(request, "referentiels/_contact_champs.html", _contexte_champs_contact(objet))


# =====================================================================================
# Archivage (jamais de suppression)
# =====================================================================================

MODELES_ARCHIVABLES = {"lieu": Lieu, "patient": Patient, "contact": Contact,
                       "entite": EntiteFacturation}


def _objet_archivable(modele: str, pk: int):
    classe = MODELES_ARCHIVABLES.get(modele)
    if classe is None:
        raise Http404("Type d'objet inconnu.")
    return get_object_or_404(classe, pk=pk)


def _retour_archive(request, objet) -> str:
    """Après un archivage lancé depuis la liste des patients d'un établissement, on y revient."""
    if request.POST.get("retour") == "lieu" and isinstance(objet, Patient):
        return reverse("referentiels:lieu", args=[objet.lieu_de_vie_id])
    return url_fiche(objet)


@require_POST
def archiver(request, modele: str, pk: int):
    objet = _objet_archivable(modele, pk)
    if isinstance(objet, Lieu):
        actifs = objet.patients.actifs().count()
        if actifs:
            # DÉCISION PROVISOIRE : un lieu qui loge encore des patients actifs ne
            # s'archive pas, pour qu'aucun patient ne disparaisse de l'arborescence.
            messages.error(request, f"Ce lieu a encore {actifs} patient(s) actif(s) : "
                                    "archivez-les ou changez leur lieu de vie d'abord.")
            return redirect(url_fiche(objet))
    if not objet.est_archive:
        with transaction.atomic():
            objet.archiver()
            tracer("archivage", objet, utilisateur=request.user)
        messages.success(request, "Archivé. L'historique est conservé ; « Désarchiver » le rétablit.")
    return redirect(_retour_archive(request, objet))


@require_POST
def desarchiver(request, modele: str, pk: int):
    objet = _objet_archivable(modele, pk)
    if objet.est_archive:
        with transaction.atomic():
            objet.desarchiver()
            tracer("desarchivage", objet, utilisateur=request.user)
        messages.success(request, "Désarchivé.")
    return redirect(_retour_archive(request, objet))


def _refuser_si_archive(request, *objets) -> bool:
    if any(o.est_archive for o in objets):
        messages.error(request, "Élément archivé : désarchivez-le pour le modifier.")
        return True
    return False


# =====================================================================================
# Fiche lieu
# =====================================================================================

# États d'un patient dans la liste de son établissement (demande du 01/01/2027) : ceux qui
# restent à voir, ceux dont le bilan est en cours, ceux dont le bilan est fait et envoyé.
GROUPES_PATIENTS = (
    ("a_voir", "À voir", "Pas encore vus, ou une nouvelle visite est demandée."),
    ("en_cours", "Bilan à terminer ou à envoyer", ""),
    ("envoye", "Bilan réalisé et envoyé", ""),
    ("autres", "Autres patients suivis", "Des actes, mais pas de bilan."),
    ("archives", "Archivés", ""),
)


def _etat_du_patient(patient: Patient, bilan, demande, nb_actes: int,
                     acte_sans_compte_rendu: bool) -> tuple[str, str]:
    """(groupe, précision affichée) ; voir ``GROUPES_PATIENTS``."""
    if patient.est_archive:
        if patient.archive_automatique:
            return "archives", (f"archivé automatiquement le {patient.archive_le:%d/%m/%Y} : "
                                "bilan remis et facture réglée")
        return "archives", ""
    if demande is not None:
        if demande.visite_id:
            return "a_voir", f"visite programmée le {demande.visite.date:%d/%m/%Y}"
        return "a_voir", "visite à programmer"
    if nb_actes == 0:
        return "a_voir", "pas de visite programmée"
    if bilan is None:
        if acte_sans_compte_rendu:
            return "en_cours", "compte rendu à commencer"
        return "autres", ""
    if bilan.statut == "envoye":
        return "envoye", f"bilan du {bilan.acte.date:%d/%m/%Y}"
    if bilan.statut == "finalise":
        if bilan.telecharge_le:
            return "en_cours", f"compte rendu téléchargé le {bilan.telecharge_le:%d/%m/%Y}"
        return "en_cours", "compte rendu terminé, à envoyer"
    return "en_cours", "compte rendu à terminer"


def _patients_du_lieu(lieu: Lieu) -> list[Patient]:
    """Patients du lieu, avec leur dernier acte et leur état (``etat_groupe``,
    ``etat_detail``, ``url_suite``)."""
    from django.apps import apps as registre
    from django.db.models import Count, Max

    Acte = registre.get_model("actes", "Acte")
    Bilan = registre.get_model("bilans", "Bilan")
    Demande = registre.get_model("actes", "Demande")
    patients = list(lieu.patients.annotate(dernier_acte=Max("actes__date"),
                                           nb_actes=Count("actes"))
                    .order_by("archive_le", "nom", "prenom"))
    bilans, demandes, sans_compte_rendu = {}, {}, {}
    for bilan in (Bilan.objects.filter(acte__patient__in=patients).select_related("acte")
                  .order_by("acte__date", "acte__pk")):
        bilans[bilan.acte.patient_id] = bilan  # le plus récent l'emporte
    for demande in (Demande.objects.filter(patient__in=patients,
                                           statut__in=("a_planifier", "planifiee"))
                    .select_related("visite").order_by("date", "pk")):
        demandes[demande.patient_id] = demande
    for patient_id, acte_id in (Acte.objects.filter(
            patient__in=patients, bilan__isnull=True,
            type__in=("bilan_initial", "bilan_renouvellement"))
            .order_by("date", "pk").values_list("patient_id", "pk")):
        sans_compte_rendu[patient_id] = acte_id  # le plus récent l'emporte
    for patient in patients:
        bilan = bilans.get(patient.pk)
        patient.etat_groupe, patient.etat_detail = _etat_du_patient(
            patient, bilan, demandes.get(patient.pk), patient.nb_actes,
            patient.pk in sans_compte_rendu)
        patient.url_bilan, patient.libelle_bilan = "", ""
        if patient.etat_groupe == "en_cours" and bilan is not None:
            patient.url_bilan = reverse("bilans:bilan", args=[bilan.pk])
            patient.libelle_bilan = "Ouvrir le compte rendu"
        elif patient.etat_groupe == "en_cours":
            patient.url_bilan = reverse("bilans:acte", args=[sans_compte_rendu[patient.pk]])
            patient.libelle_bilan = "Commencer le compte rendu"
    return patients


def _visites_a_venir(lieu: Lieu) -> list[dict]:
    """Visites programmées dans ce lieu, à partir d'aujourd'hui, avec leurs patients attendus."""
    from django.apps import apps as registre

    from apps.socle import horloge

    Demande = registre.get_model("actes", "Demande")
    visites: dict = {}
    for demande in (Demande.objects.filter(lieu=lieu, statut="planifiee",
                                           visite__date__gte=horloge.aujourdhui())
                    .select_related("visite", "patient").order_by("visite__date", "pk")):
        ligne = visites.setdefault(demande.visite_id, {"visite": demande.visite, "noms": []})
        ligne["noms"].append(demande.patient.reference if demande.patient_id
                             else demande.nom_patient_libre)
    return list(visites.values())


def _groupes_de_patients(patients: list[Patient]) -> list[dict]:
    return [{"code": code, "titre": titre, "aide": aide,
             "patients": [p for p in patients if p.etat_groupe == code]}
            for code, titre, aide in GROUPES_PATIENTS
            if any(p.etat_groupe == code for p in patients)]


def _contexte_lieu(lieu: Lieu, **extra) -> dict:
    return {
        "lieu": lieu,
        "onglet": extra.pop("onglet", "patients"),
        "form_patient": extra.pop("form_patient", None) or CreationPatientIciForm(
            initial={"lieu_de_vie": lieu.pk}, auto_id="nouveau-patient-%s"),
        "entites": lieu.entites.select_related("lieu").order_by("archive_le", "nom"),
        "rattachements": (lieu.rattachements.select_related("contact", "lieu")
                          .order_by("contact__nom", "contact__prenom")),
        "patients": (patients := _patients_du_lieu(lieu)),
        "groupes_patients": _groupes_de_patients(patients),
        "visites_a_venir": _visites_a_venir(lieu),
        "form_entite": extra.pop("form_entite", None) or EntiteForm(lieu=lieu),
        "form_rattache": extra.pop("form_rattache", None) or CreationContactRattacheForm(
            auto_id="nouveau-contact-%s"),
        "dossier_lieu": lieu,
        **contexte_numeros(lieu),
        **extra,
    }


ONGLETS_LIEU = ("patients", "contacts", "fiche")
ONGLETS_PATIENT = ("actes", "fiche", "contacts")


def _onglet(request, permis: tuple[str, ...]) -> str:
    voulu = request.GET.get("onglet", "")
    return voulu if voulu in permis else permis[0]


def lieu(request, pk: int):
    objet = get_object_or_404(Lieu, pk=pk)
    return render(request, "referentiels/lieu.html",
                  _contexte_lieu(objet, onglet=_onglet(request, ONGLETS_LIEU)))


@require_POST
def ajouter_entite(request, pk: int):
    objet = get_object_or_404(Lieu, pk=pk)
    if _refuser_si_archive(request, objet):
        return redirect(url_fiche(objet))
    form = EntiteForm(request.POST, lieu=objet)
    if not form.is_valid():
        return render(request, "referentiels/lieu.html",
                      _contexte_lieu(objet, form_entite=form, onglet="fiche"), status=422)
    with transaction.atomic():
        entite = form.save(commit=False)
        entite.lieu = objet
        entite.save()
        tracer("creation", entite, utilisateur=request.user)
    messages.success(request, "Entité de facturation ajoutée.")
    return redirect(url_fiche(entite))


def _rattacher(request, lieu_: Lieu, contact: Contact, fonction: str) -> None:
    _lien, cree = creation.rattacher_contact_lieu(lieu_, contact, fonction, request.user)
    if cree:
        messages.success(request, f"{contact} est rattaché(e) à ce lieu.")
    else:
        messages.info(request, f"{contact} était déjà rattaché(e) à ce lieu.")


@require_POST
def rattacher_contact(request, pk: int):
    objet = get_object_or_404(Lieu, pk=pk)
    form = RattachementForm(request.POST)
    if not _refuser_si_archive(request, objet) and form.is_valid():
        contact = form.cleaned_data["contact"]
        _rattacher(request, objet, contact, form.cleaned_data["fonction"])
        email = form.cleaned_data["email"]
        if email and email != contact.email:
            # Refonte D141 : l'e-mail saisi en rattachant va sur la fiche du contact.
            contact.email = email
            contact.save(update_fields=["email", "modifie_le"])
            tracer("modification", contact, utilisateur=request.user, champ="email")
    elif form.errors.get("email"):
        messages.error(request, "Cette adresse e-mail n'est pas valide : le contact n'a pas "
                                "été rattaché.")
    elif form.errors:
        messages.error(request, "Choisissez un contact actif.")
    return redirect(url_fiche(objet) + "?onglet=contacts#contacts")


@require_POST
def creer_contact_rattache(request, pk: int):
    objet = get_object_or_404(Lieu, pk=pk)
    if _refuser_si_archive(request, objet):
        return redirect(url_fiche(objet))
    form = CreationContactRattacheForm(request.POST, auto_id="nouveau-contact-%s")
    resultat = creation.creer_fiche(
        form, request.POST, request.user,
        apres=lambda contact: _rattacher(request, objet, contact, ""))
    if resultat.cree:
        return redirect(url_fiche(objet) + "?onglet=contacts#contacts")
    if form.is_valid():
        doublons = resultat.doublons
        return render(request, "referentiels/creation.html", {
            "titre": f"Nouveau contact pour {objet}", "form": form, "doublons": doublons,
            "action": reverse("referentiels:creer_contact_rattache", args=[objet.pk]),
            "lier_action": reverse("referentiels:rattacher_contact", args=[objet.pk]),
            "lier_valeurs": {"fonction": ""},
            "dossier_lieu": objet,
        })
    return render(request, "referentiels/lieu.html",
                  _contexte_lieu(objet, form_rattache=form, onglet="contacts"), status=422)


# =====================================================================================
# Fiche patient
# =====================================================================================

def _bandeaux(patient: Patient) -> dict:
    representants = [lien.contact for lien in patient.liens_contacts.filter(
        role=RoleContact.REPRESENTANT_LEGAL, archive_le__isnull=True,
        contact__archive_le__isnull=True).select_related("contact").order_by("pk")]
    return {"patient": patient, "representants": representants}


def actes_du_patient(patient: Patient) -> list[dict]:
    """Actes du patient, du plus récent au plus ancien, avec leur compte rendu (refonte
    D141 : troisième niveau de la hiérarchie Établissement › Patient › Acte)."""
    from django.apps import apps as registre

    Acte = registre.get_model("actes", "Acte")
    Bilan = registre.get_model("bilans", "Bilan")
    actes = list(Acte.objects.filter(patient=patient).select_related("nomenclature",
                                                                      "visite__lieu")
                 .order_by("-date", "-pk"))
    bilans = {b.acte_id: b for b in Bilan.objects.filter(acte__in=actes)}
    lignes = []
    for acte in actes:
        bilan = bilans.get(acte.pk)
        if bilan is not None:
            url, suite = reverse("bilans:bilan", args=[bilan.pk]), (
                "Continuer le compte rendu" if bilan.statut == "brouillon"
                else "Ouvrir le compte rendu")
        elif acte.type in ("bilan_initial", "bilan_renouvellement"):
            url, suite = reverse("bilans:acte", args=[acte.pk]), "Commencer le compte rendu"
        else:
            url, suite = reverse("actes:acte", args=[acte.pk]), "Ouvrir l'acte"
        lignes.append({"acte": acte, "bilan": bilan, "url": url, "suite": suite,
                       "url_acte": reverse("actes:acte", args=[acte.pk])})
    return lignes


def _contexte_patient(patient: Patient, **extra) -> dict:
    liens = list(patient.liens_contacts.select_related("contact")
                 .order_by("-payeur_par_defaut", "role", "contact__nom", "pk"))
    return {
        **_bandeaux(patient),
        "onglet": extra.pop("onglet", "actes"),
        "actes": actes_du_patient(patient),
        "url_demarrer": reverse("actes:demarrer", args=[patient.pk]),
        "medecins_de_l_etablissement": (patient.lieu_de_vie_id is not None
                                        and patient.lieu_de_vie.type != TypeLieu.DOMICILE),
        "aide_medecin_traitant": (f"Médecins rattachés à {patient.lieu_de_vie}. Le « + » en "
                                  "ajoute un." if patient.lieu_de_vie_id else ""),
        "liens": [lien for lien in liens if lien.archive_le is None],
        "liens_retires": [lien for lien in liens if lien.archive_le is not None],
        "roles": RoleContact.choices,
        "form_contact": extra.pop("form_contact", None) or CreationContactLieForm(
            auto_id="nouveau-contact-%s"),
        "historique": historique_patient(patient),
        "dossier_patient": patient,
        "notaire": patient.notaire() if patient.est_decede else None,
        "form_notaire": extra.pop("form_notaire", None) or CreationNotaireForm(
            auto_id="nouveau-notaire-%s"),
        # Lieu de vie à plusieurs entités sans rattachement : choix forcé (D12).
        "fenetre": fenetre_entite_du_patient(patient, url_fiche(patient), sur_la_fiche=True),
        **extra,
    }


def patient(request, pk: int):
    objet = get_object_or_404(Patient.objects.select_related(
        "lieu_de_vie", "medecin_traitant", "prescripteur_habituel", "entite_facturation"), pk=pk)
    return render(request, "referentiels/patient.html",
                  _contexte_patient(objet, onglet=_onglet(request, ONGLETS_PATIENT)))


# --- Suppression définitive d'un patient (demande du 01/01/2027, décision D146) ---------------
#
# La règle du logiciel reste « on archive, on ne supprime jamais ». Seule exception : un
# patient qui n'a RIEN produit (ni acte, ni facture, ni ordonnance, ni document, ni relance),
# typiquement créé par erreur ou en double. Dès qu'une pièce existe, elle doit rester :
# la suppression est refusée et l'archivage proposé.

def obstacles_suppression(patient: Patient) -> list[str]:
    """Ce qui interdit de supprimer ce patient, en clair (« 2 actes », « 1 facture »)."""
    from django.apps import apps as registre

    Demande = registre.get_model("actes", "Demande")
    obstacles = []
    for relation in Patient._meta.related_objects:
        modele = relation.related_model
        if modele is ContactPatient:
            continue  # ses liens avec ses contacts partent avec lui (les contacts restent)
        lies = modele._base_manager.filter(**{relation.field.name: patient})
        if modele is Demande:
            # Une demande sans acte ni ordonnance n'a rien produit : elle est annulée et
            # détachée. Les autres retiennent le patient.
            lies = lies.exclude(acte__isnull=True, ordonnance__isnull=True,
                                photo_ordonnance__isnull=True)
        nombre = lies.count()
        if nombre:
            nom = modele._meta.verbose_name if nombre == 1 else modele._meta.verbose_name_plural
            obstacles.append(f"{nombre} {nom}")
    return sorted(set(obstacles))


def supprimer_definitivement(patient: Patient, utilisateur) -> None:
    """Efface la fiche d'un patient sans aucune pièce. Lève ``ValidationError`` sinon."""
    from django.apps import apps as registre
    from django.db.models import ProtectedError

    from apps.actes import demandes as dem

    Demande = registre.get_model("actes", "Demande")
    with transaction.atomic():
        if obstacles_suppression(patient):
            raise ValidationError("Ce patient a des pièces à conserver : il ne se supprime pas.")
        for demande in Demande.objects.filter(patient=patient):
            if demande.ouverte:
                demande = dem.annuler(demande, "Patient supprimé.", utilisateur)
            demande.patient = None
            demande.nom_patient_libre = "Patient supprimé"
            demande.save(update_fields=["patient", "nom_patient_libre", "modifie_le"])
        ContactPatient.objects.filter(patient=patient).delete()
        # Journal : ni nom ni prénom, seulement l'établissement.
        tracer("patient_supprime", patient, utilisateur=utilisateur, lieu=patient.lieu_de_vie_id)
        try:
            models.Model.delete(patient)  # contourne « on archive, on ne supprime jamais »
        except ProtectedError:
            raise ValidationError("Ce patient a des pièces à conserver : il ne se supprime "
                                  "pas.") from None
    logger.info("patient_supprime lieu=%s", patient.lieu_de_vie_id)


@require_http_methods(["GET", "POST"])
def supprimer_patient(request, pk: int):
    """Page de confirmation (GET), puis suppression définitive (POST)."""
    objet = get_object_or_404(Patient.objects.select_related("lieu_de_vie"), pk=pk)
    lieu = objet.lieu_de_vie
    obstacles = obstacles_suppression(objet)
    if request.method == "POST" and not obstacles:
        reference = objet.reference
        try:
            supprimer_definitivement(objet, request.user)
        except ValidationError as erreur:
            messages.error(request, " ".join(erreur.messages))
            return redirect("referentiels:supprimer_patient", pk=pk)
        messages.success(request, f"{reference} : fiche supprimée définitivement.")
        return redirect("referentiels:lieu", pk=lieu.pk)
    return render(request, "referentiels/supprimer_patient.html", {
        "patient": objet, "lieu": lieu, "obstacles": obstacles, "dossier_patient": objet,
        "nb_liens": objet.liens_contacts.count(),
        "nb_demandes": objet.demandes_bilan.filter(statut__in=("a_planifier", "planifiee")).count(),
    }, status=409 if request.method == "POST" else 200)


@require_POST
def deces(request, pk: int):
    """Bouton « Décès : oui / non » de la fiche (refonte D141). « Oui » note le décès à la
    date du jour (corrigeable ensuite : elle est reprise dans le courrier au notaire) ;
    « Non » l'efface. Même enregistrement que le champ « date de décès » d'avant."""
    from apps.socle import horloge

    objet = get_object_or_404(Patient, pk=pk)
    retour = url_fiche(objet) + "?onglet=fiche#situation"
    if _refuser_si_archive(request, objet):
        return redirect(retour)
    voulu = request.POST.get("deces")
    if voulu not in ("oui", "non") or (voulu == "oui") == objet.est_decede:
        return redirect(retour)
    valeur = horloge.aujourdhui().isoformat() if voulu == "oui" else ""
    form = _formulaire(objet, "date_deces", data={"date_deces": valeur})
    if not form.is_valid():
        messages.error(request, "Le décès n'a pas pu être enregistré.")
        return redirect(retour)
    with transaction.atomic():
        form.save()
        tracer("modification", objet, utilisateur=request.user, champ="date_deces")
    if voulu == "oui":
        messages.success(request, "Décès noté à la date d'aujourd'hui. Corrigez la date juste "
                                  "en dessous si besoin.")
    else:
        messages.success(request, "Le décès n'est plus noté.")
    return redirect(retour)


# --- Succession : notaire d'un patient décédé (décision D45) --------------------------------

@require_POST
def creer_notaire(request, pk: int):
    """Création rapide d'un contact de type notaire, lié au patient décédé avec le rôle
    « notaire (succession) »."""
    objet = get_object_or_404(Patient, pk=pk)
    retour = url_fiche(objet) + "#succession"
    if _refuser_si_archive(request, objet):
        return redirect(retour)
    if not objet.est_decede:
        messages.error(request, "Le notaire se renseigne seulement pour un patient décédé.")
        return redirect(url_fiche(objet))
    form = CreationNotaireForm(request.POST, auto_id="nouveau-notaire-%s")
    resultat = creation.creer_fiche(
        form, request.POST, request.user,
        apres=lambda contact: _lier(request, objet, contact, RoleContact.NOTAIRE))
    if resultat.cree:
        return redirect(retour)
    if form.is_valid():
        doublons = resultat.doublons
        return render(request, "referentiels/creation.html", {
            "titre": "Nouveau notaire (succession)", "form": form, "doublons": doublons,
            "action": reverse("referentiels:creer_notaire", args=[objet.pk]),
            "lier_action": reverse("referentiels:lier_contact", args=[objet.pk]),
            "lier_valeurs": {"role": RoleContact.NOTAIRE},
            "dossier_patient": objet,
        })
    return render(request, "referentiels/patient.html",
                  _contexte_patient(objet, form_notaire=form), status=422)


def exporter_patient(request, pk: int):
    """Export complet des données du patient (demande d'accès, brief §10) : page de
    confirmation explicite, puis téléchargement du zip. Le nom du fichier ne porte pas
    le nom du patient. L'archive est construite dans un dossier temporaire du dossier des
    données, supprimé aussitôt."""
    import tempfile
    from pathlib import Path

    from django.conf import settings

    from . import export

    objet = get_object_or_404(Patient.objects.select_related("lieu_de_vie"), pk=pk)
    erreur = ""
    if request.method == "POST":
        if request.POST.get("confirmer") == "oui":
            # DÉCISION PROVISOIRE : archive lue en mémoire puis dossier temporaire supprimé
            # (pas de fichier en clair qui traîne hors du dossier des données).
            with tempfile.TemporaryDirectory(dir=settings.DATA_DIR, prefix=".export-") as dossier:
                chemin = export.exporter_patient(objet, Path(dossier), request.user)
                contenu, nom = chemin.read_bytes(), chemin.name
            reponse = HttpResponse(contenu, content_type="application/zip")
            reponse["Content-Disposition"] = f'attachment; filename="{nom}"'
            reponse["Cache-Control"] = "no-store"
            return reponse
        erreur = "Cochez la case de confirmation pour lancer l'export."
    elif request.method != "GET":
        return HttpResponse(status=405)
    return render(request, "referentiels/export_patient.html", {
        **_bandeaux(objet), "dossier_patient": objet, "erreur": erreur,
    }, status=422 if erreur else 200)


def _lier(request, patient_: Patient, contact: Contact, role: str) -> ContactPatient:
    # DÉCISION PROVISOIRE (dans creation.lier_contact_patient) : le premier payeur ajouté
    # devient le payeur par défaut.
    lien, deja = creation.lier_contact_patient(patient_, contact, role, request.user)
    if deja:
        messages.info(request, f"{contact} a déjà ce rôle auprès du patient.")
        return lien
    messages.success(request, f"{contact} est lié(e) au patient ({lien.get_role_display()}).")
    return lien


@require_POST
def lier_contact(request, pk: int):
    objet = get_object_or_404(Patient, pk=pk)
    form = LienPatientForm(request.POST)
    if not _refuser_si_archive(request, objet):
        if form.is_valid():
            _lier(request, objet, form.cleaned_data["contact"], form.cleaned_data["role"])
        else:
            messages.error(request, "Choisissez un contact actif et un rôle.")
    return redirect(url_fiche(objet) + "#contacts")


@require_POST
def creer_contact_lie(request, pk: int):
    objet = get_object_or_404(Patient, pk=pk)
    if _refuser_si_archive(request, objet):
        return redirect(url_fiche(objet))
    form = CreationContactLieForm(request.POST, auto_id="nouveau-contact-%s")
    resultat = creation.creer_fiche(
        form, request.POST, request.user,
        apres=lambda contact: _lier(request, objet, contact, form.cleaned_data["role"]))
    if resultat.cree:
        return redirect(url_fiche(objet) + "#contacts")
    if form.is_valid():
        doublons = resultat.doublons
        return render(request, "referentiels/creation.html", {
            "titre": "Nouveau contact du patient", "form": form, "doublons": doublons,
            "action": reverse("referentiels:creer_contact_lie", args=[objet.pk]),
            "lier_action": reverse("referentiels:lier_contact", args=[objet.pk]),
            "lier_valeurs": {"role": form.cleaned_data["role"]},
            "dossier_patient": objet,
        })
    return render(request, "referentiels/patient.html", _contexte_patient(objet, form_contact=form),
                  status=422)


@require_POST
def payeur_par_defaut(request, pk: int):
    lien = get_object_or_404(ContactPatient.objects.select_related("patient", "contact"), pk=pk)
    if not _refuser_si_archive(request, lien.patient):
        if lien.archive_le is not None:
            messages.error(request, "Ce lien a été retiré.")
        elif not lien.payeur_par_defaut:
            precedents = list(ContactPatient.objects.filter(
                patient=lien.patient, payeur_par_defaut=True).values_list("contact_id", flat=True))
            with transaction.atomic():
                lien.definir_payeur_par_defaut()
                tracer("payeur_par_defaut", lien.patient, utilisateur=request.user, lien_id=lien.pk)
            # Le précédent payeur est désigné par update() : pas de signal, on revérifie.
            for contact in Contact.objects.filter(pk__in=precedents):
                coordonnees.verifier_contact(contact)
            messages.success(request, f"{lien.contact} est le payeur par défaut.")
    return redirect(url_fiche(lien.patient) + "#contacts")


@require_POST
def retirer_lien(request, pk: int):
    """Retire un contact du patient : le lien est archivé, jamais supprimé."""
    lien = get_object_or_404(ContactPatient.objects.select_related("patient", "contact"), pk=pk)
    if not _refuser_si_archive(request, lien.patient) and lien.archive_le is None:
        with transaction.atomic():
            lien.archive_le = timezone.now()
            lien.payeur_par_defaut = False
            lien.save(update_fields=["archive_le", "payeur_par_defaut"])
            tracer("retrait_lien", lien.patient, utilisateur=request.user, lien_id=lien.pk)
        messages.success(request, f"{lien.contact} n'est plus lié(e) au patient "
                                  f"({lien.get_role_display()}). Le lien reste dans l'historique.")
    return redirect(url_fiche(lien.patient) + "#contacts")


# =====================================================================================
# Contacts
# =====================================================================================

def _filtrer_contacts(qs, q: str):
    for j in _jetons(q):
        qs = qs.filter(cle_rapprochement__contains=j)
    return qs


def contacts(request):
    type_ = request.GET.get("type", "")
    q = request.GET.get("q", "").strip()[:100]
    archives = request.GET.get("archives") == "1"
    qs = Contact.objects.all() if archives else Contact.objects.actifs()
    if type_ in TypeContact.values:
        qs = qs.filter(type=type_)
    qs = _filtrer_contacts(qs, q).order_by("nom", "prenom", "pk")
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    return render(request, "referentiels/contacts.html", {
        "page": page, "q": q, "type": type_, "archives": archives,
        "types": TypeContact.choices,
    })


CRITERES_ANNUAIRE = ("rpps", "nom", "prenom", "code_postal")


def _proposition_sure(fonction, *args, **kwargs) -> annuaire.PropositionAnnuaire:
    """Annuaire absent ou illisible : l'écran s'affiche quand même."""
    import sqlite3

    try:
        return fonction(*args, **kwargs)
    except (annuaire.ErreurAnnuaire, sqlite3.Error, OSError) as erreur:
        logger.warning("annuaire erreur=%s", type(erreur).__name__)
        return annuaire.PropositionAnnuaire(annuaire.ETAT_ABSENT)


def _contexte_annuaire(request, contact: Contact) -> dict:
    """Bloc « Annuaire Santé » d'une fiche médecin : recherche pré-remplie avec son nom,
    proposition automatique (RPPS, sinon nom + prénom), ou résultats d'une recherche
    saisie (``?annuaire_nom=…``). Lecture seule : seul « Reprendre sur la fiche » écrit."""
    saisis = {c: request.GET.get(f"annuaire_{c}", "").strip()[:100] for c in CRITERES_ANNUAIRE}
    manuelle = any(saisis.values())
    if manuelle:
        proposition = _proposition_sure(annuaire.proposer_recherche, contact, **saisis)
    else:
        proposition = _proposition_sure(annuaire.proposer, contact)
    criteres = saisis if manuelle else {"rpps": "", "nom": contact.nom, "prenom": contact.prenom,
                                        "code_postal": ""}
    return {
        "etat": annuaire.etat(),
        "proposition": proposition,
        "criteres": criteres,
        "manuelle": manuelle,
        "retour": request.get_full_path(),
    }


@require_POST
def annuaire_reprendre(request, pk: int):
    """« Reprendre sur la fiche » : écrit UNE information de l'Annuaire Santé absente de
    la fiche du médecin, relue dans l'annuaire (jamais prise du formulaire), tracée au
    journal sans sa valeur. Retour à la page d'origine (fiche contact ou fiche d'appel)."""
    from apps.socle.middleware import url_sure

    objet = get_object_or_404(Contact, pk=pk)
    retour = url_sure(request, request.POST.get("retour")) or url_fiche(objet)
    try:
        champs = annuaire.reprendre(objet, rpps=request.POST.get("rpps", ""),
                                    champ=request.POST.get("champ", ""),
                                    choix=request.POST.get("choix", ""),
                                    utilisateur=request.user)
    except annuaire.RepriseImpossible as erreur:
        messages.error(request, str(erreur))
    else:
        noms = ", ".join(str(Contact._meta.get_field(c).verbose_name) for c in champs)
        messages.success(request, f"Repris de l'Annuaire Santé sur la fiche : {noms}.")
    return redirect(retour)


# --- Ordre des moyens de contact d'un médecin (décision D22) -------------------------------

#: Les quatre moyens proposés, et l'ordre par défaut si les paramètres sont indisponibles.
CANAUX_ORDONNABLES = (Canal.EMAIL, Canal.APICRYPT, Canal.MSSANTE, Canal.COURRIER)
LIBELLES_CANAUX = {Canal.EMAIL: "E-mail", Canal.APICRYPT: "Apicrypt (messagerie sécurisée)",
                   Canal.MSSANTE: "MSSanté (messagerie sécurisée)",
                   Canal.COURRIER: "Courrier postal"}


def ordre_canaux_par_defaut() -> list[str]:
    """Ordre par défaut des paramètres des ordonnances (lecture seule), complété des
    moyens qu'il ne cite pas ; e-mail, Apicrypt, MSSanté, courrier s'il est indisponible."""
    valeurs = [c.value for c in CANAUX_ORDONNABLES]
    from django.db import DatabaseError

    try:
        from apps.ordonnances.models import ParametresOrdonnances

        parametres = list(ParametresOrdonnances.charger().ordre_canaux or [])
    except (ImportError, DatabaseError, AttributeError, TypeError):
        # Paramètres absents ou illisibles : l'ordre de la décision D22.
        logger.warning("ordre_canaux_par_defaut indisponible")
        parametres = []
    ordre = [c for c in parametres if c in valeurs]
    return ordre + [c for c in valeurs if c not in ordre]


def _adresse_du_canal(contact: Contact, canal: str) -> str:
    if canal == Canal.EMAIL:
        return contact.email
    if canal == Canal.APICRYPT:
        return contact.adresse_apicrypt
    if canal == Canal.MSSANTE:
        return contact.adresse_mssante
    if canal == Canal.COURRIER and contact.a_adresse_postale:
        rue = " ".join(p for p in (contact.adresse_numero, contact.adresse_rue) if p)
        return ", ".join(p for p in (rue, contact.adresse_complement,
                                     f"{contact.code_postal} {contact.ville}") if p)
    return ""


def ordre_canaux_du_contact(contact: Contact) -> list[str]:
    """Les quatre moyens, dans l'ordre propre au contact (puis l'ordre par défaut)."""
    valeurs = {c.value for c in CANAUX_ORDONNABLES}
    return [c for c in contact.canaux_ordonnes(ordre_canaux_par_defaut()) if c in valeurs]


def lignes_ordre_canaux(contact: Contact) -> list[dict]:
    return [{"canal": canal, "libelle": LIBELLES_CANAUX[Canal(canal)],
             "adresse": _adresse_du_canal(contact, canal)}
            for canal in ordre_canaux_du_contact(contact)]


@require_POST
def ordre_canaux(request, pk: int):
    """« Monter » / « Descendre » un moyen de contact, ou revenir à l'ordre par défaut.
    Chaque changement est enregistré et tracé au journal (codes des moyens seulement)."""
    objet = get_object_or_404(Contact, pk=pk)
    retour = url_fiche(objet) + "#ordre-canaux"
    if _refuser_si_archive(request, objet):
        return redirect(retour)
    if request.POST.get("defaut") == "1":
        with transaction.atomic():
            # L'ancien « canal préféré » (champ conservé en base, retiré de l'écran) placerait
            # encore son moyen en tête : il est vidé avec l'ordre propre.
            objet.ordre_canaux = []
            objet.canal_prefere = Canal.NON_PRECISE
            objet.save(update_fields=["ordre_canaux", "canal_prefere", "modifie_le"])
            tracer("ordre_canaux", objet, utilisateur=request.user, ordre="defaut")
        messages.success(request, "Ordre par défaut rétabli.")
        return redirect(retour)
    ordre = ordre_canaux_du_contact(objet)
    canal, sens = request.POST.get("canal", ""), request.POST.get("sens", "")
    if canal not in ordre or sens not in ("monter", "descendre"):
        messages.error(request, "Choix de moyen de contact inconnu.")
        return redirect(retour)
    i = ordre.index(canal)
    j = i - 1 if sens == "monter" else i + 1
    if 0 <= j < len(ordre):
        ordre[i], ordre[j] = ordre[j], ordre[i]
        with transaction.atomic():
            objet.ordre_canaux = ordre
            objet.save(update_fields=["ordre_canaux", "modifie_le"])
            tracer("ordre_canaux", objet, utilisateur=request.user, ordre=ordre)
        messages.success(request, f"{LIBELLES_CANAUX[Canal(canal)]} : "
                                  f"{'monté' if sens == 'monter' else 'descendu'} d'un rang.")
    return redirect(retour)


def contact(request, pk: int):
    objet = get_object_or_404(Contact, pk=pk)
    liens = (objet.liens_patients.select_related("patient")
             .order_by("archive_le", "patient__nom", "patient__prenom"))
    suivis = Patient.objects.filter(Q(medecin_traitant=objet) | Q(prescripteur_habituel=objet)) \
        .select_related("lieu_de_vie").order_by("nom", "prenom")
    est_medecin = objet.type == TypeContact.MEDECIN
    # Écran d'où l'on vient (par exemple la revue des relances : « Saisir son e-mail… ») :
    # un bouton y ramène. Seule une adresse de ce logiciel est acceptée.
    retour = request.GET.get("retour", "")
    if not (retour.startswith("/") and url_has_allowed_host_and_scheme(
            retour, allowed_hosts={request.get_host()})):
        retour = ""
    from apps.assistant import rendu

    return render(request, "referentiels/contact.html", {
        **_contexte_champs_contact(objet),
        "id_bloc_assistant": rendu.id_bloc(objet._meta.label_lower, objet.pk, ia_contact.CODE),
        "code_assistant": ia_contact.CODE,
        "titre_assistant": ia_contact.TITRE_BLOC,
        "url_retour": retour,
        "est_medecin": est_medecin,
        "annuaire": _contexte_annuaire(request, objet) if est_medecin else None,
        "ordre_canaux": lignes_ordre_canaux(objet) if est_medecin else None,
        "ordre_propre": bool(objet.ordre_canaux or objet.canal_prefere),
        "rattachements": objet.rattachements.select_related("lieu", "contact").order_by("lieu__nom_affichage"),
        "liens": liens,
        "suivis": suivis,
        "taches": Tache.objects.filter(objet_type=objet._meta.label_lower, objet_id=objet.pk,
                                       statut=Tache.Statut.A_FAIRE).order_by("cree_le"),
    })


@require_GET
def chercher_contacts(request):
    """Fragment : contacts actifs à lier à un patient (`pour=patient`) ou à rattacher à
    un lieu (`pour=lieu`)."""
    pour = request.GET.get("pour")
    cible = request.GET.get("cible", "")
    if pour not in ("patient", "lieu", "notaire") or not cible.isdigit():
        raise Http404("Recherche sans destination.")
    q = request.GET.get("q", "").strip()[:100]
    resultats = []
    if _jetons(q):
        qs = _filtrer_contacts(Contact.objects.actifs(), q)
        if pour == "notaire":
            # DÉCISION PROVISOIRE : seuls les contacts de type « notaire » sont proposés.
            qs = qs.filter(type=TypeContact.NOTAIRE)
        resultats = list(qs.order_by("nom", "prenom", "pk")[:20])
    if pour in ("patient", "notaire"):
        action = reverse("referentiels:lier_contact", args=[int(cible)])
    else:
        action = reverse("referentiels:rattacher_contact", args=[int(cible)])
    return render(request, "referentiels/_resultats_contacts.html", {
        "resultats": resultats, "q": q, "pour": pour, "action": action,
        "roles": RoleContact.choices,
    })


def medecins_a_appeler(request):
    medecins = list(coordonnees.medecins_a_appeler())
    etat = annuaire.etat()
    for m in medecins:
        # Numéro du site trouvé dans l'Annuaire Santé local, affiché à côté du médecin.
        m.annuaire = (_proposition_sure(annuaire.proposer, m) if etat.present
                      else annuaire.PropositionAnnuaire(annuaire.ETAT_ABSENT))
    return render(request, "referentiels/medecins_a_appeler.html", {
        "medecins": medecins,
        "etat_annuaire": etat,
    })

