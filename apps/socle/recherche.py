"""Recherche unique : une seule case pour retrouver un patient, un lieu, un contact, une
facture ou un écran du logiciel (proposition acceptée par l'utilisateur le 14/11/2026).

- `orchestrer(requete, fournisseurs, limite)` : fonction pure. Elle appelle chaque
  fournisseur, regroupe les résultats, en garde `limite` par groupe et dit s'il y en a
  d'autres (« tout voir »). Un fournisseur en erreur est passé sous silence : la recherche
  continue avec les autres.
- Registre : `enregistrer_fournisseur(fournisseur, groupe=…, ordre=…)`. Signature d'un
  fournisseur : `fournisseur(requete: str, limite: int) -> list[Resultat]`. Une application
  peut ajouter le sien dans son `AppConfig.ready()`.
- Règle de correspondance : sans accents, sans casse, par débuts de mots — chaque mot tapé
  doit commencer un mot de la fiche (« chim mir » trouve « CHIMÉRINETTE Mireille »). Un
  numéro se trouve aussi sans ses zéros de tête (« 12 » trouve la facture « 2026-0012 »).
  La forme comparable vient de `apps.referentiels.normalisation.cle` (même règle que
  l'arborescence et le dédoublonnage).
- Patients, lieux et contacts archivés : après les actifs, marqués « archivé ».
- Nombre de requêtes SQL fixe par frappe, quel que soit le nombre de fiches : une par
  groupe (deux pour les factures). Aucune fonction Python n'est appelée depuis SQLite.
- Confidentialité : le texte cherché n'est écrit dans aucun journal (ni audit ni journal
  technique) ; en cas d'erreur, seuls le nom du fournisseur et le type d'erreur sont notés.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from django.urls import NoReverseMatch, reverse
from django.utils.text import slugify

logger = logging.getLogger("ortho.recherche")

LONGUEUR_MIN = 2           # rien en dessous de 2 caractères
LONGUEUR_MAX = 200         # texte tapé gardé au plus (une question peut être longue)
LIMITE_PANNEAU = 5         # résultats par groupe dans le panneau
LIMITE_PAGE = 50           # résultats par groupe sur la page complète
LIMITE_GROUPE_SEUL = 200   # « tout voir » d'un groupe

GROUPE_PATIENTS = "Patients"
GROUPE_LIEUX = "Lieux"
GROUPE_CONTACTS = "Contacts"
GROUPE_FACTURES = "Factures"
GROUPE_ECRANS = "Écrans"


@dataclass(frozen=True)
class Resultat:
    titre: str
    sous_titre: str = ""
    url: str = ""
    groupe: str = ""
    archive: bool = False


@dataclass
class Groupe:
    nom: str
    resultats: list[Resultat] = field(default_factory=list)
    plus: bool = False  # d'autres résultats existent : lien « tout voir »

    @property
    def code(self) -> str:
        return code_groupe(self.nom)


@dataclass(frozen=True)
class Fournisseur:
    fonction: Callable[[str, int], list[Resultat]]
    groupe: str
    ordre: int = 100

    @property
    def nom(self) -> str:
        return getattr(self.fonction, "__name__", "fournisseur")


def code_groupe(nom: str) -> str:
    """« Écrans » → « ecrans » : code d'un groupe dans l'adresse « tout voir »."""
    return slugify(nom) or "autres"


# --- Normalisation ---------------------------------------------------------------------


def _cle(texte) -> str:
    from apps.referentiels.normalisation import cle

    return cle(texte)


def jetons(requete: str | None) -> list[str]:
    """Mots comparables de la requête (sans accents ni casse ni ponctuation)."""
    return _cle((requete or "")[:LONGUEUR_MAX]).split()


def requete_suffisante(requete: str | None) -> bool:
    texte = (requete or "").strip()
    return len(texte) >= LONGUEUR_MIN and bool(jetons(texte))


def mots_comparables(texte) -> str:
    """« Facture 2026-0012 » → «  facture 2026 0012 12 » : chaque mot précédé d'une espace
    (un mot tapé « commence un mot » s'il figure précédé d'une espace), et chaque nombre
    aussi sans ses zéros de tête."""
    mots = _cle(texte).split()
    complements = [m.lstrip("0") for m in mots if m.isdigit() and m.lstrip("0") not in ("", m)]
    return " " + " ".join(mots + complements)


def correspond(texte, requete_jetons: Iterable[str]) -> bool:
    """Vrai si chaque mot de la requête commence un mot du texte (même règle qu'en SQL)."""
    mots = mots_comparables(texte)
    return all(f" {j}" in mots for j in requete_jetons)


# --- Registre et orchestration -------------------------------------------------------------

_fournisseurs: list[Fournisseur] = []


def enregistrer_fournisseur(fonction, *, groupe: str, ordre: int = 100):
    """Ajoute un fournisseur de résultats (sans doublon ; un nouvel appel le remplace)."""
    global _fournisseurs
    _fournisseurs = [f for f in _fournisseurs if f.fonction is not fonction]
    _fournisseurs.append(Fournisseur(fonction, groupe, ordre))
    _fournisseurs.sort(key=lambda f: f.ordre)
    return fonction


def fournisseurs() -> list[Fournisseur]:
    return list(_fournisseurs)


def orchestrer(requete: str, liste: Iterable[Fournisseur], limite: int) -> list[Groupe]:
    """Appelle chaque fournisseur avec `limite + 1` (pour savoir s'il en reste) ; rend les
    groupes non vides, dans l'ordre des fournisseurs. Fonction pure : elle ne lit ni la
    base ni l'horloge elle-même."""
    groupes: dict[str, Groupe] = {}
    for fournisseur in liste:
        try:
            trouves = list(fournisseur.fonction(requete, limite + 1) or [])
        except Exception as exc:  # un fournisseur cassé ne casse pas la recherche
            logger.warning("recherche fournisseur=%s en échec (%s)", fournisseur.nom,
                           type(exc).__name__)
            continue
        for resultat in trouves:
            nom = resultat.groupe or fournisseur.groupe
            groupe = groupes.setdefault(nom, Groupe(nom))
            if len(groupe.resultats) < limite:
                groupe.resultats.append(resultat)
            else:
                groupe.plus = True
    return [g for g in groupes.values() if g.resultats]


def chercher(requete: str | None, limite: int = LIMITE_PANNEAU, *,
             groupe: str | None = None) -> list[Groupe]:
    """Recherche par mots dans tous les fournisseurs (ou ceux d'un groupe, par son code)."""
    texte = (requete or "").strip()[:LONGUEUR_MAX]
    if not requete_suffisante(texte):
        return []
    liste = _fournisseurs
    if groupe:
        liste = [f for f in liste if code_groupe(f.groupe) == groupe]
    return orchestrer(texte, liste, limite)


def ressemble_a_une_question(requete: str | None) -> bool:
    """Au moins quatre mots, ou un point d'interrogation : on peut la poser à l'assistant."""
    texte = (requete or "").strip()
    return bool(jetons(texte)) and ("?" in texte or len(texte.split()) >= 4)


# --- Filtrage ---------------------------------------------------------------------------------
# Aucune fonction Python appelée depuis SQLite : sur une connexion partagée entre fils (serveur
# des tests), un rappel Python pendant une requête peut bloquer les deux fils. Les patients se
# filtrent en SQL sur leur clé de rapprochement (déjà sans accents) ; les lieux, contacts et
# factures, peu nombreux, sur quelques colonnes lues en une requête puis comparées ici.


def _debut_de_mot(champ: str, jeton: str):
    """Condition SQL : `jeton` commence un mot de `champ` (clé « nom|prenom|… », mots
    séparés par une espace ou « | »)."""
    from django.db.models import Q

    return (Q(**{f"{champ}__startswith": jeton}) | Q(**{f"{champ}__contains": f" {jeton}"})
            | Q(**{f"{champ}__contains": f"|{jeton}"}))


def _rang_archive(archive_le) -> int:
    return 0 if archive_le is None else 1


# --- Fournisseurs du socle (lecture seule de referentiels et facturation) -------------------


def patients(requete: str, limite: int) -> list[Resultat]:
    """Une requête : nom et prénom par la clé de rapprochement du patient (« nom|prenom|
    naissance », sans accents ni casse) ; actifs d'abord, puis par nom."""
    from django.db.models import Case, IntegerField, Q, Value, When

    from apps.referentiels.models import Patient

    condition = Q()
    for j in jetons(requete):
        condition &= _debut_de_mot("cle_rapprochement", j)
    qs = (Patient.objects.filter(condition).select_related("lieu_de_vie")
          .annotate(_archive=Case(When(archive_le__isnull=True, then=Value(0)), default=Value(1),
                                  output_field=IntegerField()))
          .order_by("_archive", "nom", "prenom", "pk")
          .only("pk", "nom", "prenom", "archive_le", "lieu_de_vie__nom_affichage"))
    return [Resultat(titre=p.reference, sous_titre=p.lieu_de_vie.nom_affichage,
                     url=reverse("referentiels:patient", args=[p.pk]), groupe=GROUPE_PATIENTS,
                     archive=p.archive_le is not None)
            for p in qs[:limite]]


def lieux(requete: str, limite: int) -> list[Resultat]:
    """Une requête (quelques colonnes de chaque lieu ; une centaine de lieux) : nom
    d'affichage, nom simple, ville."""
    from apps.referentiels.models import Lieu, TypeLieu

    j = jetons(requete)
    types = dict(TypeLieu.choices)
    trouves = [ligne for ligne in Lieu.objects.values_list(
                   "pk", "nom_affichage", "nom_simple", "ville", "type", "archive_le")
               if correspond(" ".join(ligne[1:4]), j)]
    trouves.sort(key=lambda l: (_rang_archive(l[5]), _cle(l[1]), l[0]))
    return [Resultat(titre=nom, sous_titre=" · ".join(x for x in (types.get(type_, ""), ville) if x),
                     url=reverse("referentiels:lieu", args=[pk]), groupe=GROUPE_LIEUX,
                     archive=archive is not None)
            for pk, nom, _simple, ville, type_, archive in trouves[:limite]]


def contacts(requete: str, limite: int) -> list[Resultat]:
    """Une requête (quelques colonnes de chaque contact) : nom, prénom, ville."""
    from apps.referentiels.models import Contact, TypeContact

    j = jetons(requete)
    types = dict(TypeContact.choices)
    trouves = [ligne for ligne in Contact.objects.values_list(
                   "pk", "nom", "prenom", "ville", "type", "archive_le")
               if correspond(" ".join(ligne[1:4]), j)]
    trouves.sort(key=lambda c: (_rang_archive(c[5]), _cle(c[1]), _cle(c[2]), c[0]))
    return [Resultat(titre=f"{nom.upper()} {prenom}".strip(),
                     sous_titre=" · ".join(x for x in (types.get(type_, ""), ville) if x),
                     url=reverse("referentiels:contact", args=[pk]), groupe=GROUPE_CONTACTS,
                     archive=archive is not None)
            for pk, nom, prenom, ville, type_, archive in trouves[:limite]]


def _montant(valeur) -> str:
    return f"{valeur:.2f}".replace(".", ",") + " €"


def factures(requete: str, limite: int) -> list[Resultat]:
    """Factures numérotées (les brouillons n'ont pas de numéro) : numéro exact ou partiel,
    ou référence de paiement (« NOM Prénom – n° »). Les plus récentes d'abord. Deux
    requêtes : numéros et références (un nombre tapé restreint déjà en SQL), puis le détail
    des seules factures affichées."""
    from django.db.models import Q

    from apps.facturation.models import Facture

    j = jetons(requete)
    qs = Facture.objects.exclude(numero="")
    for nombre in (x for x in j if x.isdigit()):
        # Un nombre se lit tel quel dans le numéro ou la référence (pas d'accent possible).
        qs = qs.filter(Q(numero__contains=nombre) | Q(reference_paiement__contains=nombre))
    lignes = qs.order_by("-date_emission", "-pk").values_list("pk", "numero",
                                                               "reference_paiement")
    retenus = [pk for pk, numero, reference in lignes
               if correspond(f"{numero} {reference}", j)][:limite]
    if not retenus:
        return []
    par_pk = Facture.objects.select_related("patient", "lieu", "entite").in_bulk(retenus)
    resultats = []
    for pk in retenus:
        f = par_pk[pk]
        details = [f.nom_affiche, _montant(f.total), f.get_statut_display()]
        resultats.append(Resultat(titre=f"Facture {f.numero}",
                                  sous_titre=" · ".join(d for d in details if d),
                                  url=reverse("facturation:facture", args=[f.pk]),
                                  groupe=GROUPE_FACTURES))
    return resultats


# --- Index des écrans ------------------------------------------------------------------------


@dataclass(frozen=True)
class Ecran:
    titre: str
    nom_url: str
    requete: str = ""        # paramètres d'adresse (« etape=3 »)
    mots_cles: str = ""

    def url(self) -> str:
        adresse = reverse(self.nom_url)
        return f"{adresse}?{self.requete}" if self.requete else adresse


#: Écrans du logiciel, avec les mots qu'on peut taper pour les retrouver. Chaque nom d'URL
#: est vérifié par tests/socle/test_recherche.py.
ECRANS: tuple[Ecran, ...] = (
    Ecran("Accueil et tableau de bord du mois", "socle:accueil",
          mots_cles="tableau bord mois chiffres résumé accueil"),
    Ecran("Ma journée", "actes:journee", mots_cles="journée aujourd'hui tournée"),
    Ecran("Tâches à faire", "socle:taches", mots_cles="tâches à faire liste rappels"),
    Ecran("Visites", "actes:visites", mots_cles="visites rendez-vous agenda"),
    Ecran("Demandes de bilan", "actes:demandes", mots_cles="demandes bilans attente"),
    Ecran("Photo de l'agenda papier", "actes:agenda", mots_cles="agenda photo papier"),
    Ecran("Ordonnances à contrôler", "ordonnances:liste",
          mots_cles="ordonnances contrôler à traiter non conformes"),
    Ecran("Demandes aux médecins", "ordonnances:demandes",
          mots_cles="demandes médecins courriers corrections régularisation"),
    Ecran("Médecins à appeler", "referentiels:medecins_a_appeler",
          mots_cles="médecins appeler téléphone appels"),
    Ecran("Contacts", "referentiels:contacts",
          mots_cles="contacts médecins infirmières payeurs carnet"),
    Ecran("Comptes rendus de bilan", "bilans:liste", mots_cles="comptes rendus bilans crbo"),
    Ecran("Factures", "facturation:tableau", mots_cles="factures facturation facturer"),
    Ecran("Factures d'établissement", "facturation:etablissements",
          mots_cles="factures établissements ehpad mensuelles"),
    Ecran("Attestations de droits", "facturation:attestations",
          mots_cles="attestations droits vitale"),
    Ecran("Créances et impayés", "paiements:creances",
          mots_cles="créances impayés impayées attente paiement retard dettes"),
    Ecran("Encaissements", "paiements:encaissements",
          mots_cles="encaissements recettes comptabilité paiements reçus"),
    Ecran("Revue de la semaine", "relances:revue", mots_cles="revue hebdomadaire semaine"),
    Ecran("Relevé bancaire", "relances:revue", requete="etape=1",
          mots_cles="relevé banque bancaire importer"),
    Ecran("Rapprochement bancaire", "relances:revue", requete="etape=2",
          mots_cles="rapprochement rapprocher virements"),
    Ecran("Chèques à remettre", "relances:revue", requete="etape=3",
          mots_cles="chèques remise banque"),
    Ecran("Relances dues", "relances:revue", requete="etape=4",
          mots_cles="relances relancer rappels impayés"),
    Ecran("Soins 2000 : liste du soir", "soins2000:liste",
          mots_cles="soins 2000 liste soir saisie"),
    Ecran("Paramètres du cabinet", "socle:parametres",
          mots_cles="paramètres réglages cabinet iban adresse"),
    Ecran("Tarifs et nomenclature", "actes:tarifs", mots_cles="tarifs prix nomenclature ngap"),
    Ecran("Sauvegarde", "sauvegarde:ecran", mots_cles="sauvegarde copie clé usb"),
    Ecran("Messagerie (réglage des e-mails)", "documents:messagerie",
          mots_cles="messagerie e-mail email gmail courriel"),
    Ecran("Envois (e-mails et courriers)", "documents:envois",
          mots_cles="envois courriers e-mails partis"),
    Ecran("Lexique (mots du métier)", "socle:lexique",
          mots_cles="lexique glossaire mots définitions"),
    Ecran("Assistant (réglages)", "assistant:ecran", mots_cles="assistant ia réglages"),
    Ecran("À vérifier (propositions de l'assistant)", "assistant:a_verifier",
          mots_cles="à vérifier propositions assistant"),
    Ecran("Journal des actions", "socle:journal", mots_cles="journal historique traces"),
    Ecran("Mise en route", "socle:mise_en_route", mots_cles="mise en route démarrage"),
)


def ecrans(requete: str, limite: int) -> list[Resultat]:
    """Écrans dont le titre ou les mots-clés commencent par chaque mot tapé. Sans requête
    SQL. Un écran d'une application absente est ignoré."""
    j = jetons(requete)
    resultats = []
    for ecran in ECRANS:
        if not correspond(f"{ecran.titre} {ecran.mots_cles}", j):
            continue
        try:
            url = ecran.url()
        except NoReverseMatch:
            continue
        resultats.append(Resultat(titre=ecran.titre, url=url, groupe=GROUPE_ECRANS))
        if len(resultats) >= limite:
            break
    return resultats


def brancher() -> None:
    """Déclare les fournisseurs du socle (appelé par SocleConfig.ready)."""
    enregistrer_fournisseur(patients, groupe=GROUPE_PATIENTS, ordre=10)
    enregistrer_fournisseur(lieux, groupe=GROUPE_LIEUX, ordre=20)
    enregistrer_fournisseur(contacts, groupe=GROUPE_CONTACTS, ordre=30)
    enregistrer_fournisseur(factures, groupe=GROUPE_FACTURES, ordre=40)
    enregistrer_fournisseur(ecrans, groupe=GROUPE_ECRANS, ordre=90)
