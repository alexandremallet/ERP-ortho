"""Écrans du lot 4 « Paiements » (brief §1, §3, §6.6, §7 « Rapprochement », §12 lot 4).

- Revue hebdomadaire, étapes 1 à 3 (l'écran guide est ``relances:revue``) : import du
  relevé, validation des rapprochements proposés, rapprochement à la main, file « à
  expliquer », chèques et remises. **Rien n'est rapproché sans validation** : seules les
  vues POST ``valider``, ``rapprocher``, ``rapprocher_remise`` écrivent un paiement.
- Synthèses : créances par ancienneté, encaissements par mois (export CSV), paiements
  (annulation motivée et confirmée), trop-perçus, créances CPAM en retard.
- Paramètres du rapprochement (édition en ligne).

Toute la logique vient de ``releves``, ``rapprochement``, ``cheques``, ``operations``,
``soldes``, ``cpam`` et ``vues_donnees`` : ces vues ne calculent rien de métier. Les
libellés du relevé contiennent souvent des noms : ils s'affichent à l'écran, jamais dans
un journal (journaux techniques : identifiants seulement).

Aucune vue de suppression : un paiement s'annule, une ligne s'ignore avec une note.
"""
from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.facturation.messages import date_fr, euros
from apps.facturation.models import Creance, Debiteur, StatutFacture
from apps.referentiels.models import Contact
from apps.socle import horloge, taches
from apps.socle.models import Tache
from regles.releves import ReleveIllisible

from . import cheques as service_cheques
from . import cpam, ia, operations, rapprochement, releves, soldes, vues_donnees
from .forms import (
    AnneeForm,
    AnnulationPaiementForm,
    ChequeForm,
    ImportReleveForm,
    NoteLigneForm,
    NoteObligatoireForm,
    RechercheCreancesForm,
    RemiseForm,
    TropPercuForm,
    lire_montant,
)
from .models import (
    LigneReleve,
    ModePaiement,
    Paiement,
    ParametresPaiements,
    ReleveBancaire,
    RemiseCheques,
    StatutTropPercu,
    TropPercu,
)
from .operations import ErreurPaiement

logger = logging.getLogger("ortho.paiements")

ZERO = Decimal("0.00")
CLE_RAPPORT_IMPORT = "paiements_rapport_import"
PAIEMENTS_PAR_PAGE = 50
CREANCES_RECHERCHE_MAX = 60
LIBELLE_ANNULATION = (
    "Je confirme l'annulation de ce paiement : les créances qu'il soldait sont rouvertes "
    "(le paiement reste visible, marqué annulé)."
)
MOIS_COURTS = ("janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.",
               "oct.", "nov.", "déc.")


def url_revue(etape: int, ancre: str = "") -> str:
    """Écran guide de la revue hebdomadaire (application relances), à l'étape voulue."""
    url = f"{reverse('relances:revue')}?etape={etape}"
    return url + (f"#{ancre}" if ancre else "")


def _texte_erreur(erreur: Exception) -> str:
    if isinstance(erreur, ValidationError):
        return " ".join(erreur.messages)
    return str(erreur)


# --- Créances : recherche commune (rapprochement manuel, chèques, trop-perçus) -------------


def chercher_creances(q: str = "", debiteur: str = "", *, sauf_cpam: bool = False,
                      limite: int = CREANCES_RECHERCHE_MAX) -> list[Creance]:
    """Créances ouvertes avec un solde, par nom de patient, de payeur ou numéro de facture."""
    qs = soldes.creances_ouvertes(debiteur or None).filter(solde__gt=0)
    if sauf_cpam:
        qs = qs.exclude(debiteur=Debiteur.CPAM)
    for mot in (q or "").split():
        qs = qs.filter(
            Q(patient__nom__icontains=mot) | Q(patient__prenom__icontains=mot)
            | Q(payeur__nom__icontains=mot) | Q(payeur__prenom__icontains=mot)
            | Q(facture__numero__icontains=mot)
        )
    return list(qs.select_related("patient", "payeur", "facture", "acte")[:limite])


def _creances_annotees(ids) -> dict[int, Creance]:
    return {c.pk: c for c in soldes.creances_ouvertes().filter(pk__in=list(ids))}


# --- Étape 1 : import du relevé --------------------------------------------------------------


def _rendre_releves(request, form, *, erreur: str = "", status: int = 200):
    return render(request, "paiements/releves.html", {
        "form": form,
        "erreur": erreur,
        "releves": ReleveBancaire.objects.select_related("document")[:20],
        "onglet": "releves",
    }, status=status)


@require_GET
def liste_releves(request):
    return _rendre_releves(request, ImportReleveForm())


@require_POST
def importer(request):
    """Importe le relevé choisi (rien n'est rapproché) puis ouvre l'étape 2 de la revue."""
    form = ImportReleveForm(request.POST, request.FILES)
    if not form.is_valid():
        return _rendre_releves(request, form, status=422)
    fichier = form.cleaned_data["fichier"]
    try:
        rapport = releves.importer_releve(fichier.read(), nom=fichier.name or "",
                                          utilisateur=request.user)
    except releves.ReleveDejaImporte as erreur:
        logger.info("import refuse motif=deja_importe releve=%s", erreur.releve.pk)
        return _rendre_releves(request, ImportReleveForm(),
                               erreur=f"Relevé déjà importé : {erreur}", status=409)
    except ReleveIllisible as erreur:
        logger.info("import refuse motif=illisible ligne=%s", erreur.numero_ligne)
        return _rendre_releves(request, ImportReleveForm(),
                               erreur=f"Relevé illisible, rien n'a été importé — {erreur}.",
                               status=422)
    except ValueError as erreur:
        return _rendre_releves(request, ImportReleveForm(),
                               erreur=f"Relevé refusé : {erreur}", status=422)
    request.session[CLE_RAPPORT_IMPORT] = {
        "format": rapport.format.upper(), "lues": rapport.lues, "nouvelles": rapport.nouvelles,
        "deja_connues": rapport.deja_connues, "ignorees": rapport.ignorees,
        "a_rapprocher": rapport.a_rapprocher, "assistant": rapport.assistant,
        "date_debut": date_fr(rapport.date_debut), "date_fin": date_fr(rapport.date_fin),
    }
    texte = (f"Relevé importé : {rapport.nouvelles} opération(s) nouvelle(s), dont "
             f"{rapport.a_rapprocher} à rapprocher. Rien n'est rapproché sans votre validation.")
    if rapport.assistant:  # décision D123 : mis d'office dans la file de l'assistant
        texte += f" {ia.texte_regarde(rapport.assistant)} « À vérifier »."
    messages.success(request, texte)
    return redirect(url_revue(2))


def rapport_import(request) -> dict | None:
    """Rapport du dernier import, affiché une seule fois (compteurs seulement, aucun libellé)."""
    return request.session.pop(CLE_RAPPORT_IMPORT, None)


# --- Étape 2 : rapprochements -------------------------------------------------------------------


def _ligne_rapprochable(pk) -> LigneReleve:
    return get_object_or_404(LigneReleve, pk=pk)


@require_POST
def valider(request, pk):
    """« Valider » d'un clic une proposition affichée : seule écriture du rapprochement direct."""
    ligne = _ligne_rapprochable(pk)
    jeton = request.POST.get("proposition", "")
    choisie = next((p for p in rapprochement.propositions(ligne) if p.identifiant == jeton), None)
    if choisie is None:
        messages.error(request, "Cette proposition n'est plus valable (la ligne ou les créances "
                                "ont changé) : rien n'a été rapproché.")
        return redirect(url_revue(2, f"ligne-{ligne.pk}"))
    try:
        rapprochement.valider(ligne, choisie, request.user)
    except (ErreurPaiement, ValidationError) as erreur:
        logger.info("validation refusee ligne=%s motif=%s", ligne.pk, type(erreur).__name__)
        messages.error(request, f"Rapprochement refusé : {_texte_erreur(erreur)}")
        return redirect(url_revue(2, f"ligne-{ligne.pk}"))
    numeros = [f.numero for f in choisie.factures]
    payees = [f.numero for f in choisie.factures
              if type(f).objects.filter(pk=f.pk, statut=StatutFacture.PAYEE).exists()]
    texte = f"Ligne du {date_fr(ligne.date)} ({euros(ligne.montant)}) rapprochée"
    if numeros:
        texte += f" : facture(s) {', '.join(numeros)}"
        if payees:
            texte += f" — payée(s) : {', '.join(payees)}"
    elif choisie.type == rapprochement.TYPE_CPAM:
        texte += f" : {len(choisie.creances)} créance(s) CPAM soldée(s)"
    elif choisie.remise is not None:
        texte += f" : remise de chèques n°{choisie.remise.pk}"
    messages.success(request, texte + ".")
    return redirect(url_revue(2))


def _lire_repartition(post) -> tuple[list[tuple[int, Decimal]], dict[str, str], list[str]]:
    """Montants ``montant_<id>`` saisis : (paires, valeurs brutes, erreurs)."""
    paires, valeurs, erreurs = [], {}, []
    for cle in post:
        if not cle.startswith("montant_"):
            continue
        identifiant = cle.removeprefix("montant_")
        if not identifiant.isdigit():
            continue
        brut = post.get(cle, "").strip()
        valeurs[identifiant] = brut
        if not brut:
            continue
        try:
            montant = lire_montant(brut)
        except ValidationError as erreur:
            erreurs.append(f"Créance n°{identifiant} : {' '.join(erreur.messages)}")
            continue
        paires.append((int(identifiant), montant))
    return paires, valeurs, erreurs


def _prerempli_par_l_assistant(request, ligne) -> tuple[dict[str, str], bool]:
    """« Répartir à la main » depuis une proposition de l'assistant (``?assistant=<pk>``) :
    montants pré-remplis sur les créances proposées, les plus anciennes d'abord, au plus
    leur solde (règle de répartition existante). Rien n'est enregistré ici."""
    from apps.assistant.models import Proposition
    from regles.rapprochement import repartir_paiement

    brut = request.GET.get("assistant", "")
    if not brut.isdigit():
        return {}, False
    proposition = Proposition.objects.filter(
        pk=int(brut), demande__competence=ia.CODE, objet_type=ia.OBJET_TYPE,
        objet_id=ligne.pk, statut="proposee").first()
    valeur = proposition.valeur if proposition is not None else None
    if not isinstance(valeur, dict) or not isinstance(valeur.get("creances"), list):
        return {}, False
    ids = [pk for pk in valeur["creances"] if isinstance(pk, int)]
    annotees = _creances_annotees(ids)
    faits = [rapprochement._fait_creance(annotees[pk]) for pk in ids if pk in annotees]
    repartition = repartir_paiement(Decimal(ligne.montant), faits)
    return {str(pk): f"{montant:.2f}".replace(".", ",")
            for pk, montant in repartition.allocations}, True


def _rendre_rapprocher(request, ligne, recherche, *, valeurs=None, erreurs=(), note="",
                       trop_percu_accepte=False, status=200, par_assistant=False):
    q = recherche.cleaned_data.get("q", "") if recherche.is_valid() else ""
    debiteur = recherche.cleaned_data.get("debiteur", "") if recherche.is_valid() else ""
    propositions = rapprochement.propositions(ligne)
    trouvees = chercher_creances(q, debiteur)
    deja = {c.pk for c in trouvees}
    # Les créances déjà saisies et celles des propositions restent affichées.
    autres = [int(i) for i in (valeurs or {}) if int(i) not in deja]
    autres += [c.pk for p in propositions for c in p.creances if c.pk not in deja]
    supplement = _creances_annotees(dict.fromkeys(autres))
    creances = list(supplement.values()) + trouvees
    return render(request, "paiements/rapprocher.html", {
        "ligne": ligne,
        "recherche": recherche,
        "propositions": propositions,
        "creances": creances,
        "valeurs": valeurs or {},
        "erreurs": list(erreurs),
        "note": note,
        "trop_percu_accepte": trop_percu_accepte,
        "url_retour": url_revue(2, f"ligne-{ligne.pk}"),
        "onglet": "revue",
        "par_assistant": par_assistant,
        "lignes_assistant": [ligne],
    }, status=status)


@require_http_methods(["GET", "POST"])
def rapprocher(request, pk):
    """Rapprochement à la main : répartition libre, paiement partiel accepté, excédent
    enregistré comme trop-perçu après une case à cocher."""
    ligne = _ligne_rapprochable(pk)
    if ligne.statut not in rapprochement.STATUTS_RAPPROCHABLES or ligne.montant <= 0:
        messages.info(request, "Cette ligne du relevé n'est pas à rapprocher.")
        return redirect(url_revue(2))
    source = request.POST if request.method == "POST" else request.GET
    recherche = RechercheCreancesForm({"q": source.get("q", ""),
                                       "debiteur": source.get("debiteur", "")})
    if request.method == "GET":
        valeurs, par_assistant = _prerempli_par_l_assistant(request, ligne)
        return _rendre_rapprocher(request, ligne, recherche, valeurs=valeurs,
                                  par_assistant=par_assistant)

    note = (request.POST.get("note") or "").strip()[:500]
    accepte = request.POST.get("accepter_trop_percu") == "on"
    paires, valeurs, erreurs = _lire_repartition(request.POST)
    montant_ligne = Decimal(ligne.montant)
    total = sum((m for _, m in paires), ZERO)
    if not erreurs and total > montant_ligne:
        erreurs.append(f"Le total réparti ({euros(total)}) dépasse le montant de la ligne "
                       f"({euros(montant_ligne)}).")
    if not erreurs and not paires and not accepte:
        erreurs.append("Indiquez au moins un montant à affecter à une créance.")
    excedent = montant_ligne - total
    if not erreurs and excedent > 0 and not accepte:
        erreurs.append(f"L'excédent de {euros(excedent)} deviendra un trop-perçu à traiter : "
                       "cochez la case pour le confirmer.")
    if erreurs:
        return _rendre_rapprocher(request, ligne, recherche, valeurs=valeurs, erreurs=erreurs,
                                  note=note, trop_percu_accepte=accepte, status=422)
    creances = {c.pk: c for c in Creance.objects.filter(pk__in=[i for i, _ in paires])}
    try:
        repartition = [(creances[i], m) for i, m in paires]
        rapprochement.rapprocher_manuellement(ligne, repartition, request.user, note=note)
    except KeyError:
        erreurs = ["Une créance choisie est introuvable."]
    except (ErreurPaiement, ValidationError) as erreur:
        logger.info("rapprochement manuel refuse ligne=%s motif=%s", ligne.pk,
                    type(erreur).__name__)
        erreurs = [_texte_erreur(erreur)]
    if erreurs:
        return _rendre_rapprocher(request, ligne, recherche, valeurs=valeurs, erreurs=erreurs,
                                  note=note, trop_percu_accepte=accepte, status=409)
    morceaux = []
    for identifiant, montant in paires:
        creance = Creance.objects.select_related("facture", "patient").get(pk=identifiant)
        reste = soldes.solde_creance(creance)
        quoi = f"facture {creance.facture.numero}" if creance.facture_id and creance.facture.numero \
            else f"créance n°{creance.pk}"
        morceaux.append(f"{quoi} ({creance.patient.reference}) : {euros(montant)} reçus, "
                        f"solde restant {euros(reste)}")
    texte = f"Ligne du {date_fr(ligne.date)} rapprochée à la main — " + " ; ".join(morceaux) \
        if morceaux else f"Ligne du {date_fr(ligne.date)} enregistrée"
    if excedent > 0:
        texte += (f". Excédent de {euros(excedent)} enregistré comme trop-perçu, à traiter "
                  "dans l'onglet « Trop-perçus »")
    messages.success(request, texte + ".")
    return redirect(url_revue(2))


@require_POST
def a_expliquer(request, pk):
    ligne = _ligne_rapprochable(pk)
    form = NoteLigneForm(request.POST)
    note = form.cleaned_data["note"] if form.is_valid() else ""
    try:
        rapprochement.classer_a_expliquer(ligne, note, request.user)
    except ErreurPaiement as erreur:
        messages.error(request, str(erreur))
    else:
        messages.success(request, f"Ligne du {date_fr(ligne.date)} rangée dans la file "
                                  "« à expliquer ».")
    return redirect(url_revue(2, "a-expliquer"))


@require_POST
def ignorer(request, pk):
    ligne = _ligne_rapprochable(pk)
    form = NoteObligatoireForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Ligne non ignorée : une ligne ignorée porte une note qui "
                                "explique pourquoi.")
        return redirect(url_revue(2, f"ligne-{ligne.pk}"))
    try:
        rapprochement.ignorer(ligne, form.cleaned_data["note"], request.user)
    except ErreurPaiement as erreur:
        messages.error(request, str(erreur))
    else:
        messages.success(request, f"Ligne du {date_fr(ligne.date)} ignorée (elle reste "
                                  "consultable et peut être remise à rapprocher).")
    return redirect(url_revue(2))


@require_POST
def remettre(request, pk):
    ligne = _ligne_rapprochable(pk)
    try:
        rapprochement.remettre_a_rapprocher(ligne, request.user)
    except ErreurPaiement as erreur:
        messages.error(request, str(erreur))
    else:
        messages.success(request, f"Ligne du {date_fr(ligne.date)} remise à rapprocher.")
    return redirect(url_revue(2, f"ligne-{ligne.pk}"))


# --- Assistant : « Expliquer une ligne du relevé » -------------------------------------------
# L'assistant propose, l'utilisatrice valide (apps/paiements/ia.py). « Valider » passe par
# le service de rapprochement existant ; un montant différent mène à la répartition à la
# main. Libellés et noms : à l'écran seulement, jamais dans un journal.


def _htmx(request) -> bool:
    return request.headers.get("HX-Request") == "true"


def _suite_assistant(request) -> str:
    from apps.socle.middleware import url_sure

    for candidate in (request.POST.get("suite"), request.GET.get("suite"),
                      request.headers.get("HX-Current-URL")):
        url = url_sure(request, candidate)
        if url:
            return url
    return url_revue(2)


def _proposition_assistant(pk):
    from apps.assistant.models import Proposition

    return get_object_or_404(Proposition.objects.select_related("demande"), pk=pk,
                             demande__competence=ia.CODE, objet_type=ia.OBJET_TYPE)


@require_GET
def assistant_ligne(request, pk):
    ligne = get_object_or_404(LigneReleve, pk=pk)
    return HttpResponse(ia.rendre_ligne(ligne, request, suite=_suite_assistant(request)))


@require_GET
def assistant_zone(request):
    """Zone unique de la page et, hors bande, le fragment de chaque ligne listée."""
    ids = [int(i) for i in request.GET.get("lignes", "").split(",") if i.isdigit()][:200]
    return HttpResponse(ia.rendre_zone(ids, request, avec_lignes=True,
                                       suite=_suite_assistant(request)))


@require_POST
def assistant_demander(request, pk):
    """« Demander à l'assistant » sur une ligne : mise en file, jamais d'attente ici."""
    ligne = get_object_or_404(LigneReleve, pk=pk)
    demande, message = ia.demander_explication(ligne, request.user)
    suite = _suite_assistant(request)
    if _htmx(request):
        reponse = HttpResponse(ia.rendre_ligne(ligne, request, message=message, suite=suite))
        if demande is not None:
            reponse["HX-Trigger-After-Swap"] = "assistant-change"
        return reponse
    if demande is None:
        messages.info(request, message)
    else:
        messages.success(request, "L'assistant cherche à quelle facture correspond ce "
                                  "virement : sa proposition s'affichera sous la ligne.")
    return redirect(suite)


@require_POST
def assistant_valider(request, pk):
    """« Valider » une proposition de l'assistant : rapprochement par le service existant."""
    from apps.assistant import services as assistant

    proposition = _proposition_assistant(pk)
    suite = _suite_assistant(request)
    try:
        assistant.accepter(proposition, request.user)
    except ValidationError as erreur:
        logger.info("assistant validation refusee proposition=%s", proposition.pk)
        messages.error(request, " ".join(erreur.messages))
        return redirect(suite)
    ligne = proposition.objet()
    if suite.startswith(reverse("paiements:rapprocher", args=[ligne.pk])):
        suite = url_revue(2)  # la ligne n'est plus à rapprocher : retour à la revue
    cible = proposition.valeur_affichee.removeprefix("Rapprocher cette ligne de ")
    messages.success(request, f"Ligne du {date_fr(ligne.date)} ({euros(ligne.montant)}) "
                              f"rapprochée : {cible}.")
    return redirect(suite)


@require_POST
def assistant_ignorer(request, pk):
    from apps.assistant import services as assistant

    proposition = _proposition_assistant(pk)
    suite = _suite_assistant(request)
    message = ""
    try:
        assistant.ignorer(proposition, request.user)
    except ValidationError as erreur:
        message = " ".join(erreur.messages)
    ligne = LigneReleve.objects.filter(pk=proposition.objet_id).first()
    if _htmx(request) and ligne is not None:
        return HttpResponse(ia.rendre_ligne(ligne, request, message=message, suite=suite))
    if message:
        messages.info(request, message)
    return redirect(suite)


# --- Étape 3 : chèques et remises -------------------------------------------------------------


def _rendre_cheque(request, form, recherche, *, coches=(), erreurs=(), accepte=False,
                   status=200):
    q = recherche.cleaned_data.get("q", "") if recherche.is_valid() else ""
    trouvees = chercher_creances(q, sauf_cpam=True)
    deja = {c.pk for c in trouvees}
    supplement = _creances_annotees([int(i) for i in coches if int(i) not in deja])
    return render(request, "paiements/cheque.html", {
        "form": form,
        "recherche": recherche,
        "creances": list(supplement.values()) + trouvees,
        "coches": {str(i) for i in coches},
        "erreurs": list(erreurs),
        "trop_percu_accepte": accepte,
        "url_retour": url_revue(3),
        "onglet": "revue",
    }, status=status)


@require_http_methods(["GET", "POST"])
def saisir_cheque(request):
    """Saisie d'un chèque reçu : il règle les créances cochées, dans l'ordre affiché."""
    source = request.POST if request.method == "POST" else request.GET
    recherche = RechercheCreancesForm({"q": source.get("q", ""), "debiteur": ""})
    if request.method == "GET":
        form = ChequeForm(initial={"date": horloge.aujourdhui()})
        return _rendre_cheque(request, form, recherche)
    form = ChequeForm(request.POST)
    coches = [c for c in request.POST.getlist("creances") if c.isdigit()]
    accepte = request.POST.get("accepter_trop_percu") == "on"
    erreurs = []
    if not form.is_valid():
        return _rendre_cheque(request, form, recherche, coches=coches, accepte=accepte,
                              status=422)
    if not coches:
        erreurs.append("Cochez la ou les créances réglées par ce chèque.")
    annotees = _creances_annotees(coches)
    if len(annotees) != len(set(coches)):
        erreurs.append("Une créance cochée n'est plus ouverte : rechargez la liste.")
    montant = form.cleaned_data["montant"]
    total_soldes = sum((Decimal(c.solde) for c in annotees.values()), ZERO)
    if not erreurs and montant > total_soldes and not accepte:
        erreurs.append(f"Le chèque dépasse de {euros(montant - total_soldes)} le solde des "
                       "créances cochées : cet excédent deviendra un trop-perçu. Cochez la "
                       "case pour le confirmer.")
    if erreurs:
        return _rendre_cheque(request, form, recherche, coches=coches, erreurs=erreurs,
                              accepte=accepte, status=422)
    # Ordre d'allocation : celui de l'écran (les plus anciennes d'abord).
    creances = sorted(annotees.values(), key=lambda c: (c.cree_le, c.pk))
    payeur_id = operations.payeur_commun(creances)
    try:
        cheque = service_cheques.saisir_cheque(
            date=form.cleaned_data["date"], montant=montant,
            payeur=Contact.objects.get(pk=payeur_id) if payeur_id else None,
            creances=creances, numero_cheque=form.cleaned_data["numero_cheque"],
            utilisateur=request.user, note=form.cleaned_data["note"],
        )
    except (ErreurPaiement, ValidationError) as erreur:
        logger.info("cheque refuse motif=%s", type(erreur).__name__)
        return _rendre_cheque(request, form, recherche, coches=coches,
                              erreurs=[_texte_erreur(erreur)], accepte=accepte, status=409)
    texte = f"Chèque de {euros(cheque.montant)} enregistré (paiement n°{cheque.pk})"
    if cheque.trop_percus.exists():
        texte += " ; excédent enregistré comme trop-perçu"
    messages.success(request, texte + ". Groupez-le dans une remise le jour du dépôt.")
    return redirect(url_revue(3))


@require_POST
def creer_remise(request):
    form = RemiseForm(request.POST)
    ids = [c for c in request.POST.getlist("cheques") if c.isdigit()]
    if not form.is_valid():
        messages.error(request, "Remise non créée : indiquez la date de la remise.")
        return redirect(url_revue(3, "cheques"))
    if not ids:
        messages.error(request, "Remise non créée : cochez au moins un chèque.")
        return redirect(url_revue(3, "cheques"))
    try:
        remise = service_cheques.creer_remise(ids, form.cleaned_data["date"], request.user)
    except ErreurPaiement as erreur:
        messages.error(request, f"Remise non créée : {erreur}")
        return redirect(url_revue(3, "cheques"))
    messages.success(request, f"Remise n°{remise.pk} du {date_fr(remise.date)} créée : "
                              f"{len(ids)} chèque(s), {euros(remise.total)}. Elle se rapproche "
                              "de sa ligne du relevé dès qu'elle y apparaît.")
    return redirect(url_revue(3, "remises"))


@require_POST
def rapprocher_remise(request, pk):
    remise = get_object_or_404(RemiseCheques, pk=pk)
    identifiant = request.POST.get("ligne", "")
    if not identifiant.isdigit():
        messages.error(request, "Choisissez la ligne du relevé qui porte cette remise.")
        return redirect(url_revue(3, "remises"))
    ligne = get_object_or_404(LigneReleve, pk=int(identifiant))
    try:
        rapprochement.rapprocher_remise(ligne, remise, request.user)
    except ErreurPaiement as erreur:
        messages.error(request, f"Rapprochement refusé : {erreur}")
    else:
        messages.success(request, f"Remise n°{remise.pk} rapprochée de la ligne du "
                                  f"{date_fr(ligne.date)} ({euros(ligne.montant)}).")
    return redirect(url_revue(3, "remises"))


def remises_et_candidates() -> list[dict]:
    """Remises non rapprochées et lignes du relevé de même montant (à valider)."""
    lignes = list(LigneReleve.objects.filter(statut__in=rapprochement.STATUTS_RAPPROCHABLES,
                                             montant__gt=0))
    resultat = []
    for remise in rapprochement.remises_ouvertes().prefetch_related("cheques"):
        total = remise.total
        resultat.append({
            "remise": remise,
            "total": total,
            "cheques": [c for c in remise.cheques.all() if not c.est_annule],
            "candidates": [l for l in lignes if Decimal(l.montant) == total],
        })
    return resultat


# --- Synthèses ------------------------------------------------------------------------------------


def _libelle_action_relance(facture, aujourd_hui) -> str:
    from apps.relances import services as relances
    from regles.relances import Decision, HistoriqueIncoherent

    try:
        resultat = relances.prochaine_action(facture, aujourd_hui)
    except HistoriqueIncoherent:
        return "Historique de relance à examiner"
    libelle = relances.LIBELLES_ETAPES.get(resultat.etape.code) if resultat.etape else ""
    if resultat.decision is Decision.ETAPE_DUE:
        return f"{libelle} due depuis le {date_fr(resultat.date_due)}"
    if resultat.decision is Decision.RIEN and resultat.etape:
        return f"{libelle} le {date_fr(resultat.date_due)}"
    if resultat.decision is Decision.RIEN:
        return "Procédure amiable terminée : décision à prendre"
    return {
        Decision.SUSPENDUE_CONTESTATION: "Relances suspendues : contestation",
        Decision.SUSPENDUE_DECES: "Relances suspendues : décès, décision à prendre",
        Decision.PROPOSER_ABANDON: "Abandon de créance à décider",
        Decision.ARRETEE_ABANDON: "Créance abandonnée",
    }.get(resultat.decision, "En attente de paiement")


def prochaine_action(creance: Creance, aujourd_hui: date, delai_cpam: int) -> str:
    """Prochaine action d'une créance ouverte, en clair (brief §6.6 « Créances »)."""
    if creance.debiteur == Debiteur.CPAM:
        if creance.anciennete(aujourd_hui) >= delai_cpam:
            return "Paiement CPAM en retard : vérifier dans Soins 2000"
        return "Paiement CPAM attendu"
    facture = creance.facture
    if facture is None or facture.statut == StatutFacture.BROUILLON:
        if creance.debiteur == Debiteur.ETABLISSEMENT:
            return "Facture d'établissement à préparer"
        return "À facturer"
    if facture.statut == StatutFacture.EMISE:
        return "Facture à envoyer"
    if facture.statut == StatutFacture.ENVOYEE:
        return _libelle_action_relance(facture, aujourd_hui)
    return "En attente de paiement"


def _url_creance(creance: Creance) -> str:
    if creance.facture_id and creance.facture.numero:
        return reverse("facturation:facture", args=[creance.facture_id])
    return reverse("actes:acte", args=[creance.acte_id])


@require_GET
def creances(request):
    """Créances ouvertes par débiteur et par tranche d'ancienneté, prochaine action."""
    aujourd_hui = horloge.aujourdhui()
    synthese = vues_donnees.creances_par_payeur_et_anciennete(aujourd_hui)
    delai = ParametresPaiements.charger().delai_verification_cpam_jours
    toutes = _creances_annotees([pk for l in synthese.lignes for pk in l.creances])
    lignes = []
    for ligne in synthese.lignes:
        details = []
        for pk in ligne.creances:
            creance = toutes.get(pk)
            if creance is None:
                continue
            details.append({
                "creance": creance,
                "anciennete": creance.anciennete(aujourd_hui),
                "action": prochaine_action(creance, aujourd_hui, delai),
                "url": _url_creance(creance),
            })
        details.sort(key=lambda d: (-d["anciennete"], d["creance"].pk))
        lignes.append({"ligne": ligne, "details": details,
                       "action": details[0]["action"] if details else ""})
    return render(request, "paiements/creances.html", {
        "synthese": synthese,
        "lignes": lignes,
        "tranches": [nom for nom, _, _ in vues_donnees.TRANCHES],
        "onglet": "creances",
    })


def _annee_demandee(request) -> int:
    form = AnneeForm(request.GET or None)
    if form.is_bound and form.is_valid():
        return form.cleaned_data["annee"]
    return horloge.aujourdhui().year


@require_GET
def encaissements(request):
    annee = _annee_demandee(request)
    donnees = vues_donnees.encaissements_par_mois(annee)
    premiere = Paiement.objects.order_by("date").values_list("date", flat=True).first()
    courante = horloge.aujourdhui().year
    debut = min(premiere.year if premiere else courante, annee)
    return render(request, "paiements/encaissements.html", {
        "donnees": donnees,
        "annee": annee,
        "annees": list(range(max(courante, annee), debut - 1, -1)),
        "mois": list(enumerate(MOIS_COURTS, start=1)),
        "onglet": "encaissements",
    })


@require_GET
def exporter_encaissements(request):
    """Téléchargement du CSV des encaissements de l'année (tracé au journal par le service)."""
    annee = _annee_demandee(request)
    contenu = vues_donnees.exporter_encaissements_csv(annee, request.user)
    reponse = HttpResponse("﻿" + contenu, content_type="text/csv; charset=utf-8")
    reponse["Content-Disposition"] = content_disposition_header(
        True, f"encaissements-{annee}.csv")
    reponse["Cache-Control"] = "no-store, private"
    logger.info("export encaissements annee=%s", annee)
    return reponse


FILTRES_PAIEMENTS = {
    "actifs": ("Non annulés", {"annule_le__isnull": True}),
    "annules": ("Annulés", {"annule_le__isnull": False}),
    "tous": ("Tous", {}),
}


@require_GET
def liste_paiements(request):
    filtre = request.GET.get("filtre", "actifs")
    if filtre not in FILTRES_PAIEMENTS:
        filtre = "actifs"
    qs = (Paiement.objects.filter(**FILTRES_PAIEMENTS[filtre][1])
          .select_related("payeur", "ligne_releve", "remise")
          .prefetch_related("allocations__creance__facture", "allocations__creance__patient",
                            "trop_percus")
          .order_by("-date", "-pk"))
    return render(request, "paiements/paiements.html", {
        "page": Paginator(qs, PAIEMENTS_PAR_PAGE).get_page(request.GET.get("page")),
        "filtre": filtre,
        "filtres": [(k, v[0]) for k, v in FILTRES_PAIEMENTS.items()],
        "onglet": "paiements",
    })


def _annuler(paiement: Paiement, motif: str, utilisateur) -> Paiement:
    if paiement.ligne_releve_id:
        return rapprochement.annuler_rapprochement(paiement, motif, utilisateur)
    if paiement.mode == ModePaiement.CHEQUE:
        return service_cheques.annuler_cheque(paiement, motif, utilisateur)
    return operations.annuler_paiement(paiement, motif, utilisateur)


@require_http_methods(["GET", "POST"])
def annuler_paiement(request, pk):
    paiement = get_object_or_404(
        Paiement.objects.select_related("payeur", "ligne_releve", "remise")
        .prefetch_related("allocations__creance__facture", "allocations__creance__patient"),
        pk=pk)
    form = AnnulationPaiementForm(request.POST or None, libelle=LIBELLE_ANNULATION)
    erreur, status = "", 200
    if request.method == "POST":
        if paiement.est_annule:
            messages.info(request, "Ce paiement est déjà annulé.")
            return redirect("paiements:paiements")
        if not form.is_valid():
            status = 422
        else:
            try:
                _annuler(paiement, form.cleaned_data["motif"], request.user)
            except (ErreurPaiement, ValidationError) as exc:
                logger.info("annulation refusee paiement=%s motif=%s", paiement.pk,
                            type(exc).__name__)
                erreur, status = _texte_erreur(exc), 409
            else:
                texte = f"Paiement n°{paiement.pk} annulé : les créances qu'il soldait sont rouvertes"
                if paiement.ligne_releve_id:
                    texte += " et la ligne du relevé est de nouveau à rapprocher"
                messages.success(request, texte + ".")
                return redirect("paiements:paiements")
    return render(request, "paiements/annuler_paiement.html", {
        "paiement": paiement, "form": form, "erreur": erreur, "onglet": "paiements",
    }, status=status)


def _imputables(trop_percu: TropPercu) -> list[Creance]:
    """Créances ouvertes (hors CPAM) qui peuvent recevoir tout le trop-perçu : celles du même
    payeur d'abord."""
    payeur_id = trop_percu.paiement.payeur_id
    candidates = [c for c in chercher_creances(sauf_cpam=True, limite=200)
                  if Decimal(c.solde) >= Decimal(trop_percu.montant)]
    candidates.sort(key=lambda c: (c.payeur_id != payeur_id, c.cree_le, c.pk))
    return candidates[:40]


@require_GET
def trop_percus(request):
    a_traiter = list(TropPercu.objects.filter(statut=StatutTropPercu.A_TRAITER)
                     .select_related("paiement__payeur", "paiement__ligne_releve")
                     .order_by("cree_le", "pk"))
    return render(request, "paiements/trop_percus.html", {
        "a_traiter": [{"trop_percu": t, "imputables": _imputables(t)} for t in a_traiter],
        "traites": TropPercu.objects.exclude(statut=StatutTropPercu.A_TRAITER)
        .select_related("paiement__payeur").order_by("-traite_le", "-pk")[:30],
        "onglet": "trop_percus",
    })


@require_POST
def traiter_trop_percu(request, pk):
    trop_percu = get_object_or_404(TropPercu, pk=pk)
    form = TropPercuForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Trop-perçu non traité : " + " ".join(
            e for erreurs in form.errors.values() for e in erreurs))
        return redirect(reverse("paiements:trop_percus") + f"#trop-percu-{trop_percu.pk}")
    creance = None
    if form.cleaned_data["statut"] == StatutTropPercu.IMPUTE:
        creance = Creance.objects.filter(pk=form.cleaned_data["creance"]).first()
    try:
        operations.traiter_trop_percu(trop_percu, form.cleaned_data["statut"], request.user,
                                      note=form.cleaned_data["note"], creance=creance)
    except (ErreurPaiement, ValidationError) as erreur:
        messages.error(request, f"Trop-perçu non traité : {_texte_erreur(erreur)}")
    else:
        messages.success(request, f"Trop-perçu de {euros(trop_percu.montant)} traité.")
    return redirect("paiements:trop_percus")


@require_GET
def creances_cpam(request):
    """Créances CPAM restées ouvertes : tâches « vérifier dans Soins 2000 » (ouvertes ici,
    idempotent) et liste par ancienneté."""
    aujourd_hui = horloge.aujourdhui()
    cpam.verifier_creances_cpam(aujourd_hui)
    delai = ParametresPaiements.charger().delai_verification_cpam_jours
    taches_ouvertes = {t.objet_id: t for t in Tache.objects.filter(
        cle__startswith="cpam:creance:", statut=Tache.Statut.A_FAIRE)}
    lignes = []
    for creance in soldes.creances_ouvertes(Debiteur.CPAM).filter(solde__gt=0):
        jours = creance.anciennete(aujourd_hui)
        lignes.append({"creance": creance, "anciennete": jours, "en_retard": jours >= delai,
                       "tache": taches_ouvertes.get(creance.pk)})
    lignes.sort(key=lambda l: (-l["anciennete"], l["creance"].pk))
    return render(request, "paiements/cpam.html", {
        "lignes": lignes,
        "en_retard": [l for l in lignes if l["en_retard"]],
        "delai": delai,
        "onglet": "cpam",
    })


@require_POST
def cpam_verifiee(request, pk):
    tache = get_object_or_404(Tache, pk=pk, cle__startswith="cpam:creance:")
    if tache.ouverte:
        taches.changer_statut(tache, Tache.Statut.FAITE, utilisateur=request.user)
        messages.success(request, "Vérification dans Soins 2000 notée.")
    return redirect("paiements:cpam")


@require_GET
def parametres(request):
    return render(request, "paiements/parametres.html", {
        "parametres": ParametresPaiements.charger(),
        "onglet": "parametres_paiements",
    })
