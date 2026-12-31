"""Compétence de l'assistant « Expliquer une ligne du relevé » (décision de l'utilisateur
du 14/11/2026 ; brief §6.6, §7 « Rapprochement »).

Une ligne d'encaissement restée sans proposition des règles va dans la file « à
expliquer ». Le logiciel prépare lui-même une COURTE liste de factures plausibles
(``regles.rapprochement.candidats_ligne`` : montant égal, somme de factures d'un même
payeur, paiement partiel) ; l'assistant lit le libellé et choisit parmi elles, ou
« aucune ». L'utilisatrice valide : rien n'est rapproché sans son geste.

- Mise en file : d'office à l'import d'un relevé (``demander_pour_releve``, jamais
  bloquant, sans bouton : décision D123 du 22/11/2026, « oui tant que tu proposes ») et
  par le bouton « Demander à l'assistant » d'une ligne, qui reste pour relancer. Une
  ligne n'est mise d'office qu'une fois : un second passage ne crée pas de seconde
  demande, même si la première est terminée. Les candidats sont figés dans
  ``DemandeIA.entree`` (base locale) au moment de la demande ; ``preparer`` écarte ceux
  qui ont changé depuis (facture réglée entre-temps).
- ``interpreter`` écarte un choix hors liste, une citation absente du libellé, ou une
  citation sans aucun mot du nom du patient, du payeur ou du numéro de facture.
- ``accepter`` passe par ``rapprochement.valider`` (mêmes contrôles, même journal,
  paiement créé comme à la main). Un montant différent du reste dû n'est jamais validé
  d'un clic : la proposition mène à la répartition manuelle pré-remplie.
- Journal et journaux techniques : identifiants seulement, jamais un libellé ni un nom
  (les noms partent vers le modèle local, réseau privé, jamais dans un journal).
"""
from __future__ import annotations

import logging
import re
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.safestring import mark_safe

from apps.assistant import services as assistant
from apps.assistant.models import STATUTS_OUVERTS, DemandeIA, Proposition, StatutDemande
from apps.assistant.registre import Competence, ErreurDefinitive, ProjetProposition
from apps.facturation.messages import date_fr, euros
from connecteurs.ia import RequeteIA
from regles import rapprochement as regles

from .models import LigneReleve, StatutLigne

logger = logging.getLogger("ortho.paiements.assistant")

CODE = "paiements.ligne_releve"
LIBELLE = "Expliquer une ligne du relevé"
DESCRIPTION = ("Pour un virement reçu que les règles n'ont pas su rattacher, propose la "
               "facture qu'il paie d'après les noms ou le numéro écrits dans son libellé.")
OBJET_TYPE = "paiements.lignereleve"
CHAMP = "rapprochement"
MAX_CANDIDATS = 8
AUCUN = 0
NIVEAUX = ("sûr", "possible")
LONGUEUR_MOTS = 80
MAX_JETONS = 60

# --- Question posée au modèle ------------------------------------------------------------
# Courte : chaque jeton lu coûte 0,15 s sur le modèle local.

CONSIGNE = (
    "Tu aides à retrouver la facture payée par un virement reçu. Choisis le candidat que "
    "le libellé du virement désigne par un nom (patient ou payeur) ou un numéro de facture. "
    "« mots » : recopie mot pour mot les mots du libellé qui désignent ce candidat. Si le "
    "libellé ne cite ni nom ni numéro d'un candidat, réponds candidat 0 et mots null. "
    "« niveau » : « sûr » si le nom ou le numéro est écrit en entier, sinon « possible ». "
    "N'invente rien. Réponds en JSON."
)


def schema(numeros) -> dict:
    """Le modèle ne peut choisir qu'un numéro de la liste envoyée, ou 0 (« aucun »)."""
    return {
        "type": "object",
        "properties": {
            "mots": {"type": ["string", "null"], "maxLength": LONGUEUR_MOTS},
            "candidat": {"type": "integer", "enum": [AUCUN, *numeros]},
            "niveau": {"type": "string", "enum": list(NIVEAUX)},
        },
        "required": ["mots", "candidat", "niveau"],
        "additionalProperties": False,
    }


MESSAGE_ETEINT = "L'assistant est éteint ou pas encore réglé (écran Assistant)."
MESSAGE_PAS_A_RAPPROCHER = "Cette ligne du relevé n'est plus à rapprocher."
MESSAGE_DEJA_PROPOSE = ("Des rapprochements sont déjà proposés pour cette ligne : "
                        "validez celui qui convient.")
MESSAGE_SANS_CANDIDAT = ("Aucune facture en attente ne s'approche de ce montant : l'assistant "
                         "n'a rien à comparer. Rapprochez à la main si vous savez à quoi "
                         "correspond ce virement.")
MESSAGE_PATIENCE = "Cela peut prendre quelques minutes ; vous pouvez continuer à travailler."


def cle(ligne) -> str:
    """Une seule demande ouverte par ligne du relevé."""
    return f"{CODE}:{ligne.pk}"


def _rapprochable(ligne: LigneReleve) -> bool:
    from .rapprochement import STATUTS_RAPPROCHABLES

    return ligne.statut in STATUTS_RAPPROCHABLES and Decimal(ligne.montant) > 0


# --- Candidats -------------------------------------------------------------------------------


def _montant(texte) -> Decimal | None:
    try:
        return Decimal(str(texte)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _cible(creances, factures: list[str], soldes: list[Decimal]) -> str:
    """« la facture 2026-0012 — DUPOND Marie (35,35 €) »."""
    patients = list(dict.fromkeys(c.patient.reference for c in creances))
    montants = " + ".join(euros(s) for s in soldes)
    if len(factures) > 1:
        quoi = "les factures " + " et ".join(factures)
    elif factures:
        quoi = f"la facture {factures[0]}"
    else:
        quoi = "la créance de l'acte du " + date_fr(min(c.date_origine for c in creances))
    return f"{quoi} — {', '.join(patients)} ({montants})"


def candidats(ligne: LigneReleve, faits=None) -> list[dict]:
    """Liste courte des factures plausibles pour cette ligne (au plus 8), prête à ranger
    dans la demande : numéro d'ordre, créances, noms, numéros, restes dus. Vide pour un
    débit ou si rien ne s'en approche."""
    from . import rapprochement

    faits = faits if faits is not None else rapprochement._faits()
    trouves = regles.candidats_ligne(rapprochement._fait_ligne(ligne), faits.faits,
                                     maximum=MAX_CANDIDATS)
    resultat = []
    for numero, candidat in enumerate(trouves, start=1):
        creances = [faits.creances[pk] for pk in candidat.creances]
        par_facture: dict[str, Decimal] = {}
        sans_facture = Decimal("0.00")
        for c in creances:
            numero_facture = rapprochement._numero_facture(c)
            if numero_facture:
                par_facture[numero_facture] = par_facture.get(numero_facture, Decimal("0.00")) \
                    + Decimal(c.solde)
            else:
                sans_facture += Decimal(c.solde)
        soldes = list(par_facture.values()) + ([sans_facture] if sans_facture else [])
        payeurs = []
        for c in creances:
            if c.payeur_id:
                payeurs.append(str(c.payeur))
            payeurs += list(rapprochement._noms_etablissement(c))[:1]
        resultat.append({
            "n": numero,
            "sorte": candidat.sorte.value,
            "creances": [c.pk for c in creances],
            "total": str(candidat.total),
            "patients": list(dict.fromkeys(c.patient.reference for c in creances)),
            "payeurs": list(dict.fromkeys(payeurs)),
            "factures": list(par_facture),
            "cible": _cible(creances, list(par_facture), soldes),
        })
    return resultat


def _candidats_valides(demande: DemandeIA) -> list[dict]:
    """Candidats de la demande dont les créances sont toujours ouvertes avec le même reste
    dû (une facture réglée entre-temps est écartée ; les numéros restent ceux d'origine)."""
    from . import soldes

    liste = demande.entree.get("candidats") if isinstance(demande.entree, dict) else None
    if not isinstance(liste, list):
        return []
    ids = {pk for c in liste if isinstance(c, dict) for pk in c.get("creances") or []
           if isinstance(pk, int)}
    restes = {c.pk: Decimal(c.solde) for c in soldes.creances_ouvertes().filter(pk__in=ids)
              if Decimal(c.solde) > 0}
    valides = []
    for c in liste:
        if not isinstance(c, dict) or not isinstance(c.get("n"), int):
            continue
        pks = c.get("creances") or []
        total = _montant(c.get("total"))
        if not pks or total is None or any(pk not in restes for pk in pks):
            continue
        if sum((restes[pk] for pk in pks), Decimal("0.00")) != total:
            continue
        valides.append(c)
    return valides


# --- Mise en file -------------------------------------------------------------------------------


def demander_explication(ligne: LigneReleve, utilisateur=None, faits=None
                         ) -> tuple[DemandeIA | None, str]:
    """Met en file la demande d'explication d'une ligne. Rend (demande, "") ou (None,
    message simple) quand il n'y a rien à demander (assistant éteint, ligne déjà
    rapprochée, règles qui proposent déjà quelque chose, aucun candidat)."""
    from . import rapprochement

    if not assistant.actif():
        return None, MESSAGE_ETEINT
    ligne = LigneReleve.objects.get(pk=ligne.pk)
    if not _rapprochable(ligne):
        return None, MESSAGE_PAS_A_RAPPROCHER
    faits = faits if faits is not None else rapprochement._faits()
    if ligne.statut == StatutLigne.A_RAPPROCHER and rapprochement._affichables(ligne, faits):
        return None, MESSAGE_DEJA_PROPOSE
    liste = candidats(ligne, faits)
    if not liste:
        return None, MESSAGE_SANS_CANDIDAT
    demande = assistant.demander(CODE, objet=ligne, entree={"candidats": liste},
                                 utilisateur=utilisateur, cle=cle(ligne))
    return demande, "" if demande is not None else MESSAGE_ETEINT


def deja_demandees(ligne_ids) -> set[int]:
    """Lignes pour lesquelles l'assistant a déjà reçu une demande, quel qu'en soit le sort
    (en file, terminée, en échec, annulée) : la mise en file d'office ne les reprend pas."""
    return set(DemandeIA.objects.filter(competence=CODE, objet_type=OBJET_TYPE,
                                        objet_id__in=list(ligne_ids))
               .values_list("objet_id", flat=True))


def demander_pour_releve(releve, utilisateur=None) -> int:
    """À l'import d'un relevé, d'office (décision D123) : une demande pour chaque nouvelle
    ligne d'encaissement restée sans proposition des règles et qui a au moins un candidat.
    Idempotent : une ligne qui a déjà eu une demande n'en reçoit pas d'autre (le bouton
    de la ligne reste pour relancer). Sans effet si l'assistant est éteint. Rend le nombre
    de demandes mises en file. Ne lève jamais : une erreur est notée (identifiants
    seulement) et l'import reste acquis."""
    from . import rapprochement

    try:
        if releve is None or not assistant.actif():
            return 0
        faits = rapprochement._faits()
        lignes = list(LigneReleve.objects.filter(releve=releve, statut=StatutLigne.A_RAPPROCHER,
                                                 montant__gt=0).order_by("date", "pk"))
        deja = deja_demandees(l.pk for l in lignes)
        lignes = [l for l in lignes if l.pk not in deja]
    except Exception as exc:
        logger.warning("assistant releve=%s mise en file impossible (%s)",
                       getattr(releve, "pk", None), type(exc).__name__)
        return 0
    nombre = 0
    for ligne in lignes:
        try:
            with transaction.atomic():
                demande, _ = demander_explication(ligne, utilisateur, faits)
        except Exception as exc:
            logger.warning("assistant ligne=%s mise en file impossible (%s)", ligne.pk,
                           type(exc).__name__)
            continue
        nombre += demande is not None
    if nombre:
        logger.info("assistant releve=%s demandes=%d", releve.pk, nombre)
    return nombre


def perimer(ligne: LigneReleve, utilisateur=None) -> None:
    """La ligne n'est plus à rapprocher : propositions ouvertes périmées, demande en file
    annulée. Ne lève jamais (un rapprochement n'échoue pas à cause de l'assistant)."""
    try:
        with transaction.atomic():
            assistant.perimer(ligne, competences=CODE, utilisateur=utilisateur)
    except Exception as exc:
        logger.warning("assistant ligne=%s péremption impossible (%s)", ligne.pk,
                       type(exc).__name__)


# --- preparer ------------------------------------------------------------------------------


def _ligne_de(demande: DemandeIA) -> LigneReleve | None:
    objet = demande.objet()
    return objet if isinstance(objet, LigneReleve) else None


def texte_candidat(c: dict) -> str:
    morceaux = []
    if c.get("patients"):
        morceaux.append("patient " + " et ".join(c["patients"]))
    if c.get("payeurs"):
        morceaux.append("payeur " + " et ".join(c["payeurs"]))
    if c.get("factures"):
        morceaux.append("facture " + " et ".join(c["factures"]))
    total = _montant(c.get("total"))
    morceaux.append(f"reste dû {euros(total)}" if total is not None else "")
    return f"{c['n']}. " + " ; ".join(m for m in morceaux if m)


def question(ligne: LigneReleve, liste: list[dict]) -> str:
    lignes = [f"Virement reçu le {date_fr(ligne.date)} : {euros(Decimal(ligne.montant))}",
              f"Libellé : « {ligne.libelle} »", "Candidats :"]
    lignes += [texte_candidat(c) for c in liste]
    return "\n".join(lignes)


def preparer(demande: DemandeIA) -> RequeteIA:
    ligne = _ligne_de(demande)
    if ligne is None or not _rapprochable(ligne):
        raise ErreurDefinitive("Cette ligne du relevé est déjà rapprochée ou ignorée : rien "
                               "à chercher.")
    liste = _candidats_valides(demande)
    if not liste:
        raise ErreurDefinitive("Les factures candidates ont été réglées entre-temps : "
                               "demandez de nouveau à l'assistant si besoin.")
    return RequeteIA(systeme=CONSIGNE, utilisateur=question(ligne, liste),
                     schema=schema([c["n"] for c in liste]), max_jetons=MAX_JETONS)


# --- interpreter -----------------------------------------------------------------------------

# Mots trop généraux pour désigner un candidat : ils ne suffisent jamais à justifier un choix.
MOTS_VIDES = frozenset("""
vir virement virt sepa recu recue emis emetteur de du des la le les et mme mr mlle madame
monsieur ref reference refer fact facture factures paiement pour par avec inst instantane
remise cheque cb carte prlv motif ordre donneur beneficiaire libelle
""".split())


def _mots(texte: str) -> list[str]:
    return [m for m in regles.normaliser_libelle(texte or "").split()
            if len(m) >= 3 and m not in MOTS_VIDES]


def citation_dans(libelle: str, mots) -> str:
    """La citation si elle figure dans le libellé (mots entiers, sans accents, casse ni
    ponctuation), ou si chacun de ses morceaux (séparés par / ; , …) y figure ; sinon "".
    """
    if not isinstance(mots, str):
        return ""
    cite = mots.strip().strip("«»\"'“”").strip()
    if not regles.normaliser_libelle(cite):
        return ""
    if regles.contient_mots(libelle, cite):
        return cite[:LONGUEUR_MOTS]
    morceaux = [m.strip() for m in re.split(r"\s*(?:/|;|…|\.\.\.|,)\s*", cite) if m.strip()]
    if len(morceaux) > 1 and all(regles.contient_mots(libelle, m) for m in morceaux):
        return cite[:LONGUEUR_MOTS]
    return ""


def _mot_du_nom(mot: str, noms: list[str]) -> bool:
    """Le mot cité est un mot du nom, ou son début (4 lettres au moins : les banques
    tronquent les libellés). Contrôle simple, sans intelligence."""
    for nom in noms:
        for partie in _mots(nom):
            if mot == partie or (len(mot) >= 4 and partie.startswith(mot)):
                return True
    return False


def citation_en_rapport(cite: str, candidat: dict) -> bool:
    """Au moins un mot significatif de la citation est un mot du nom d'un patient ou d'un
    payeur du candidat, ou la citation contient un de ses numéros de facture."""
    noms = [*(candidat.get("patients") or []), *(candidat.get("payeurs") or [])]
    if any(_mot_du_nom(mot, noms) for mot in _mots(cite)):
        return True
    return any(regles.contient_numero(cite, numero) for numero in candidat.get("factures") or [])


def interpreter(demande: DemandeIA, reponse) -> list[ProjetProposition]:
    """Une proposition au plus ; rien si « aucun », choix hors liste, citation absente du
    libellé ou sans rapport avec le candidat. N'écrit rien."""
    donnees = reponse.donnees if isinstance(reponse.donnees, dict) else {}
    choix = donnees.get("candidat")
    if not isinstance(choix, int) or isinstance(choix, bool) or choix == AUCUN:
        return []
    candidat = next((c for c in _candidats_valides(demande) if c["n"] == choix), None)
    ligne = _ligne_de(demande)
    if candidat is None or ligne is None:
        return []
    cite = citation_dans(ligne.libelle, donnees.get("mots"))
    if not cite or not citation_en_rapport(cite, candidat):
        return []  # le modèle a déduit ou inventé : rien n'est proposé
    montant = Decimal(ligne.montant)
    total = _montant(candidat["total"])
    partiel = total != montant
    explications = [f"dans le libellé : « {cite} »"]
    if partiel:
        explications.append(f"montant inférieur de {euros(total - montant)} au reste dû : "
                            "paiement partiel ?")
    elif len(candidat.get("factures") or []) > 1:
        explications.append(f"montant égal à la somme des {len(candidat['factures'])} factures")
    else:
        explications.append("montant identique")
    niveau = donnees.get("niveau")
    explications.append("l'assistant est sûr" if niveau == "sûr" else "l'assistant hésite")
    valeur = {"creances": candidat["creances"], "total": str(total), "montant": str(montant),
              "partiel": partiel, "n": candidat["n"]}
    prefixe = "Répartir cette ligne sur " if partiel else "Rapprocher cette ligne de "
    return [ProjetProposition(
        champ=CHAMP, libelle="Rapprochement proposé", valeur=valeur,
        valeur_affichee=(prefixe + candidat["cible"])[:500],
        explication=" · ".join(explications)[:300])]


# --- accepter -------------------------------------------------------------------------------

MESSAGE_MONTANT_DIFFERENT = (
    "Le virement ({recu}) ne fait pas le reste dû ({du}) : rien n'est rapproché d'un clic. "
    "Touchez « Répartir à la main » pour enregistrer un paiement partiel.")


def accepter(proposition: Proposition, utilisateur, valeur) -> None:
    """Rapproche la ligne par le service de validation existant (mêmes contrôles, même
    journal, paiement créé comme à la main). Jamais pour un montant différent du reste dû."""
    from apps.facturation.models import Creance

    from . import rapprochement
    from .operations import ErreurPaiement

    ligne = proposition.objet()
    if not isinstance(ligne, LigneReleve):
        raise ValidationError("Cette ligne du relevé n'existe plus.")
    if not _rapprochable(ligne):
        raise ValidationError(MESSAGE_PAS_A_RAPPROCHER + " Rien n'a été fait.")
    if not isinstance(valeur, dict) or not isinstance(valeur.get("creances"), list):
        raise ValidationError("Proposition illisible : rapprochez à la main.")
    ids = [pk for pk in valeur["creances"] if isinstance(pk, int)]
    creances = list(Creance.objects.filter(pk__in=ids))
    if not ids or len(creances) != len(set(ids)):
        raise ValidationError("Une facture proposée est introuvable : rapprochez à la main.")
    total = _montant(valeur.get("total"))
    if valeur.get("partiel") or total != Decimal(ligne.montant):
        raise ValidationError(MESSAGE_MONTANT_DIFFERENT.format(
            recu=euros(Decimal(ligne.montant)), du=euros(total or Decimal("0.00"))))
    par_pk = {c.pk: c for c in creances}
    try:
        rapprochement.valider(ligne, [par_pk[pk] for pk in ids], utilisateur,
                              origine="assistant")
    except ErreurPaiement as erreur:
        raise ValidationError(f"Rapprochement refusé : {erreur}") from None


# --- Exemple du mode simulé (démonstration) ------------------------------------------------


def exemple(demande: DemandeIA) -> dict:
    """Réponse d'exemple FICTIVE : le premier candidat dont un mot du nom figure dans le
    libellé, avec ce mot comme citation ; sinon « aucun »."""
    ligne = _ligne_de(demande)
    if ligne is not None:
        jetons = [j.strip(".,;:()/-") for j in ligne.libelle.split()]
        for candidat in _candidats_valides(demande):
            noms = [*candidat.get("patients", []), *candidat.get("payeurs", [])]
            for jeton in jetons:
                mots = _mots(jeton)
                if len(mots) == 1 and _mot_du_nom(mots[0], noms):
                    return {"mots": jeton, "candidat": candidat["n"], "niveau": "possible"}
    return {"mots": None, "candidat": AUCUN, "niveau": "possible"}


# --- Écran « À vérifier » ------------------------------------------------------------------


def titre_objet(ligne) -> str:
    return f"Ligne du relevé du {date_fr(ligne.date)} ({euros(Decimal(ligne.montant))})"


def url_objet(ligne) -> str:
    return reverse("paiements:rapprocher", args=[ligne.pk])


COMPETENCE = Competence(
    code=CODE, libelle=LIBELLE, preparer=preparer, interpreter=interpreter, accepter=accepter,
    exemple=exemple, titre_objet=titre_objet, url_objet=url_objet, presentation="propre",
    description=DESCRIPTION)


# --- Fragments de l'écran ----------------------------------------------------------------------


def _propositions_ouvertes(ligne_ids) -> dict[int, list[Proposition]]:
    resultat: dict[int, list[Proposition]] = {}
    for p in (Proposition.objects.filter(objet_type=OBJET_TYPE, objet_id__in=list(ligne_ids),
                                         statut="proposee", demande__competence=CODE)
              .select_related("demande").order_by("id")):
        resultat.setdefault(p.objet_id, []).append(p)
    return resultat


def en_cours(ligne_ids) -> bool:
    return DemandeIA.objects.filter(competence=CODE, objet_type=OBJET_TYPE,
                                    objet_id__in=list(ligne_ids),
                                    statut__in=STATUTS_OUVERTS).exists()


def contexte_ligne(ligne: LigneReleve, *, message: str = "", suite: str = "",
                   propositions=None) -> dict:
    if propositions is None:
        propositions = _propositions_ouvertes([ligne.pk]).get(ligne.pk, [])
    for p in propositions:
        valeur = p.valeur if isinstance(p.valeur, dict) else {}
        p.partiel = bool(valeur.get("partiel"))
        p.url_repartir = reverse("paiements:rapprocher", args=[ligne.pk]) + f"?assistant={p.pk}"
    demandes = DemandeIA.objects.filter(competence=CODE, objet_type=OBJET_TYPE,
                                        objet_id=ligne.pk).exclude(
        statut=StatutDemande.ANNULEE).order_by("-cree_le", "-id")
    derniere = demandes.first()
    ouverte = derniere if derniere is not None and derniere.ouverte else None
    return {
        "ligne": ligne,
        "propositions": propositions,
        "ouverte": ouverte,
        "echec": derniere if derniere is not None and derniere.statut == StatutDemande.ECHEC
        else None,
        "sans_resultat": (derniere is not None and derniere.statut == StatutDemande.TERMINEE
                          and not propositions
                          and not Proposition.objects.filter(demande=derniere).exists()),
        "rapprochable": _rapprochable(ligne),
        "message": message,
        "suite": suite,
        "patience": MESSAGE_PATIENCE,
    }


def rendre_ligne(ligne: LigneReleve, request=None, *, message: str = "", suite: str = "",
                 oob: bool = False, propositions=None) -> str:
    """Fragment « L'assistant propose » d'une ligne du relevé ; vide si l'assistant est
    éteint."""
    if not assistant.actif():
        return ""
    contexte = contexte_ligne(ligne, message=message, suite=suite, propositions=propositions)
    contexte["oob"] = oob
    return mark_safe(render_to_string("paiements/_assistant_ligne.html", contexte,
                                      request=request))


def nombre_en_cours(ligne_ids) -> int:
    """Nombre de virements (lignes) que l'assistant regarde en ce moment."""
    return (DemandeIA.objects.filter(competence=CODE, objet_type=OBJET_TYPE,
                                     objet_id__in=list(ligne_ids), statut__in=STATUTS_OUVERTS)
            .values("objet_id").distinct().count())


def texte_regarde(nombre: int) -> str:
    """« L'assistant regarde 3 virements : ses propositions arriveront dans « À vérifier ». »
    (décision D123) ; vide si rien n'est en cours."""
    if nombre <= 0:
        return ""
    if nombre == 1:
        return "L'assistant regarde 1 virement : sa proposition arrivera dans"
    return f"L'assistant regarde {nombre} virements : ses propositions arriveront dans"


def rendre_zone(ligne_ids, request=None, *, avec_lignes: bool = False, suite: str = "") -> str:
    """Zone unique de la page qui écoute « assistant-change » (et interroge toutes les
    4 s tant qu'une demande de ces lignes est en cours). Elle dit en clair combien de
    virements l'assistant regarde (D123). Avec ``avec_lignes`` : suivie du fragment de
    chaque ligne, remplacé hors bande."""
    if not assistant.actif():
        return ""
    from apps.assistant import plage

    ids = [int(i) for i in ligne_ids][:200]
    nombre = nombre_en_cours(ids) if ids else 0
    html = render_to_string("paiements/_assistant_zone.html", {
        "ids": ",".join(str(i) for i in ids), "en_cours": bool(nombre),
        "texte_regarde": texte_regarde(nombre),
        "reprise": plage.texte_reprise() if nombre else "",
    }, request=request)
    if avec_lignes and ids:
        propositions = _propositions_ouvertes(ids)
        for ligne in LigneReleve.objects.filter(pk__in=ids).order_by("date", "pk"):
            html += rendre_ligne(ligne, request, suite=suite, oob=True,
                                 propositions=propositions.get(ligne.pk, []))
    return mark_safe(html)
