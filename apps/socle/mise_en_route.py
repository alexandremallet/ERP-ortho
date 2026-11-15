"""Assistant de première mise en route (proposition C acceptée le 14/11/2026).

Cinq étapes : le cabinet, le compte bancaire, les tarifs, la sauvegarde, la messagerie.
Chaque étape dit « fait » ou « à faire » d'après les DONNÉES (jamais d'après une case
cochée) ; on peut passer une étape et y revenir ; rien n'est bloquant.

Les étapes 1 et 2 s'éditent en ligne (``ParametresCabinet``) ; les étapes 3 à 5 ne font
que lire l'état des applications concernées, en lecture seule, et renvoient vers leur
écran (aucun formulaire dupliqué).

``etats(detail=False)`` ne lit jamais le gestionnaire d'identifiants de Windows : il sert
au bandeau de l'accueil. ``etats(detail=True)`` y lit seulement si la phrase secrète de
sauvegarde est enregistrée (oui / non), pour l'écran de la mise en route.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from django.conf import settings
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from . import horloge
from .controles import CHAMPS_IMPORTANTS_PARAMETRES

logger = logging.getLogger("ortho.mise_en_route")

# Étape 1 : champs du cabinet ; étape 2 : compte bancaire. Les champs « exigés » décident
# de « fait » ; les autres sont proposés sans être obligatoires.
CHAMPS_CABINET = ("civilite", "nom", "prenom", "adresse_ligne1", "adresse_ligne2",
                  "code_postal", "ville", "telephone", "email", "numero_rpps",
                  "numero_adeli", "numero_assurance_maladie")
CHAMPS_BANQUE = ("iban", "bic", "ordre_cheques")
EXIGES_BANQUE = tuple(c for c in CHAMPS_BANQUE if c in CHAMPS_IMPORTANTS_PARAMETRES)
EXIGES_CABINET = tuple(c for c in CHAMPS_IMPORTANTS_PARAMETRES if c not in EXIGES_BANQUE)

AIDES = {
    "numero_rpps": "Numéro national à 11 chiffres de l'orthophoniste (sur la carte CPS).",
    "numero_adeli": "Ancien numéro à 9 chiffres, facultatif.",
    "numero_assurance_maladie": "Numéro de facturation donné par l'Assurance Maladie.",
    "iban": "Les 27 caractères qui commencent par FR, sur le RIB du compte professionnel.",
    "bic": "Code de la banque, 8 ou 11 caractères, sur le même RIB.",
    "ordre_cheques": "Nom à écrire sur les chèques, tel que la banque l'accepte.",
}


def _coffre():
    """Point d'injection des tests (CoffreMemoire) : jamais le vrai coffre dans un test."""
    from apps.sauvegarde.coffre import coffre_par_defaut

    return coffre_par_defaut()


@dataclass
class Etape:
    numero: int
    code: str
    titre: str
    fait: bool
    resume: str                       # une phrase : ce qui est fait ou ce qui manque
    details: list[str] = field(default_factory=list)
    url: str = ""                     # écran existant où l'étape se règle (étapes 3 à 5)
    libelle_url: str = ""
    champs: tuple[str, ...] = ()      # champs édités en ligne (étapes 1 et 2)


def _url(nom: str, *args) -> str:
    try:
        return reverse(nom, args=args)
    except NoReverseMatch:
        return ""


def _manquants(parametres, champs) -> list[str]:
    meta = type(parametres)._meta
    return [str(meta.get_field(c).verbose_name) for c in champs if not getattr(parametres, c)]


def _etape_champs(numero, code, titre, parametres, champs, exiges) -> Etape:
    manquants = _manquants(parametres, exiges)
    if manquants:
        resume = f"À compléter : {', '.join(m.lower() for m in manquants)}."
    else:
        resume = "Tout est rempli."
    return Etape(numero, code, titre, not manquants, resume, champs=champs)


def _etape_tarifs() -> Etape:
    from apps.actes.models import GrilleTarifaire
    from regles.tarifs import AucuneGrilleEnVigueur

    aujourd_hui = horloge.aujourdhui()
    try:
        grille = GrilleTarifaire.objects.en_vigueur(aujourd_hui)
    except (AucuneGrilleEnVigueur, StopIteration):
        grille = None
    url = _url("actes:tarifs")
    if grille is None:
        return Etape(3, "tarifs", "Les tarifs", False,
                     "Aucune grille de tarifs ne s'applique aujourd'hui : elle doit être "
                     "chargée.", url=url, libelle_url="Ouvrir l'écran des tarifs")
    nombre = grille.tarifs.count()
    details = [f"Grille en vigueur depuis le {grille.date_effet:%d/%m/%Y}, "
               f"{nombre} tarif(s) d'acte."]
    if grille.validee_le:
        valide = timezone.localtime(grille.validee_le) if timezone.is_aware(
            grille.validee_le) else grille.validee_le
        details.append(f"Vérifiée et validée le {valide:%d/%m/%Y}.")
    else:
        details.append("Pas encore vérifiée : comparez-la avec la grille officielle, puis "
                       "appuyez sur « Valider » dans l'écran de la grille.")
    fait = nombre > 0 and grille.validee_le is not None
    if fait:
        resume = "La grille du jour est chargée et validée."
    elif nombre == 0:
        resume = "La grille du jour ne contient aucun tarif d'acte."
    else:
        resume = "La grille du jour est chargée mais pas encore validée."
    url_grille = _url("actes:grille", grille.pk)
    return Etape(3, "tarifs", "Les tarifs", fait, resume, details,
                 url=url_grille or url, libelle_url="Ouvrir la grille des tarifs")


def _etat_phrase() -> str:
    """« enregistree », « absente » ou « indisponible » ; jamais la phrase elle-même.

    L'application Sauvegarde n'a pas de fonction publique pour cet état : il est lu ici,
    en lecture seule, comme le fait son écran."""
    from apps.sauvegarde.coffre import NOM_PHRASE_SAUVEGARDE, ErreurCoffre

    try:
        return "enregistree" if _coffre().lire(NOM_PHRASE_SAUVEGARDE) else "absente"
    except ErreurCoffre:
        return "indisponible"
    except Exception as erreur:  # gestionnaire d'identifiants absent ou cassé
        logger.warning("mise en route : coffre illisible (%s)", type(erreur).__name__)
        return "indisponible"


def _etape_sauvegarde(detail: bool) -> Etape:
    from apps.sauvegarde import service

    etat = service.lire_etat(settings.DATA_DIR)
    details = []
    if etat.destination is None:
        details.append("Dossier de destination : pas encore choisi.")
    elif etat.destination.is_dir():
        details.append("Dossier de destination : choisi, support présent.")
    else:
        details.append("Dossier de destination : choisi, mais il n'est pas joignable "
                       "pour l'instant.")
    if detail:
        phrase = _etat_phrase()
        details.append({
            "enregistree": "Mot de passe : enregistré dans Windows.",
            "absente": "Mot de passe : pas encore enregistré.",
            "indisponible": "Mot de passe : impossible à vérifier (gestionnaire "
                            "d'identifiants de Windows indisponible).",
        }[phrase])
    derniere = etat.derniere_reussie
    if derniere is None:
        details.append("Dernière sauvegarde réussie : aucune pour l'instant.")
    else:
        if timezone.is_aware(derniere):
            derniere = timezone.localtime(derniere)
        details.append(f"Dernière sauvegarde réussie : le {derniere:%d/%m/%Y à %H:%M}.")
    # « Fait » : un dossier est choisi et une sauvegarde a déjà réussi (ce qui prouve que
    # la phrase secrète était enregistrée).
    fait = etat.destination is not None and etat.derniere_reussie is not None
    if fait:
        resume = "La sauvegarde est réglée et a déjà fonctionné."
    elif etat.destination is None:
        resume = "Choisissez le dossier de la sauvegarde (Google Drive, par exemple), puis le " \
                 "mot de passe."
    else:
        resume = "Le dossier est choisi ; il reste à réussir une première sauvegarde."
    return Etape(4, "sauvegarde", "La sauvegarde", fait, resume, details,
                 url=_url("sauvegarde:ecran"), libelle_url="Ouvrir l'écran Sauvegarde")


def _etape_messagerie() -> Etape:
    from apps.documents import messagerie
    from apps.documents.models import ModeMessagerie, ParametresMessagerie

    parametres = ParametresMessagerie.lire()
    url = _url("documents:messagerie")
    mode = parametres.get_mode_display()
    if parametres.mode == ModeMessagerie.SIMULATION:
        return Etape(5, "messagerie", "La messagerie", False,
                     "Les e-mails restent en simulation : aucun réglage de compte "
                     "n'est encore fait.", [f"Mode choisi : {mode}."], url=url,
                     libelle_url="Ouvrir le réglage des e-mails")
    # Hors simulation seulement : le diagnostic peut lire le mot de passe du compte
    # (oui / non) dans le gestionnaire d'identifiants.
    diagnostic = messagerie.diagnostiquer(parametres, coffre=_coffre())
    details = [f"Mode choisi : {mode}."]
    if diagnostic.manques:
        details.append("À compléter : " + " ; ".join(diagnostic.manques) + ".")
    if diagnostic.garde_fou:
        details.append("Sur ce poste, l'application tourne encore en mode d'essai : les "
                       "e-mails confirmés ne partent pas.")
    fait = not diagnostic.manques
    resume = ("Le compte de messagerie est réglé." if fait
              else "Le réglage du compte de messagerie est incomplet.")
    return Etape(5, "messagerie", "La messagerie", fait, resume, details, url=url,
                 libelle_url="Ouvrir le réglage des e-mails")


def etats(detail: bool = False) -> list[Etape]:
    """Les cinq étapes, dans l'ordre, avec leur état calculé d'après les données."""
    from .models import ParametresCabinet

    parametres = ParametresCabinet.charger()
    etapes = [
        _etape_champs(1, "cabinet", "Le cabinet", parametres, CHAMPS_CABINET, EXIGES_CABINET),
        _etape_champs(2, "banque", "Le compte bancaire", parametres, CHAMPS_BANQUE,
                      EXIGES_BANQUE),
    ]
    for calcul in (_etape_tarifs, lambda: _etape_sauvegarde(detail), _etape_messagerie):
        try:
            etapes.append(calcul())
        except Exception as erreur:  # une application cassée ne masque pas les autres
            logger.error("mise en route : étape illisible (%s)", type(erreur).__name__)
            numero = len(etapes) + 1
            code, titre = {3: ("tarifs", "Les tarifs"), 4: ("sauvegarde", "La sauvegarde"),
                           5: ("messagerie", "La messagerie")}[numero]
            etapes.append(Etape(numero, code, titre, False,
                                "État impossible à lire pour le moment."))
    return etapes


def restantes(liste: list[Etape] | None = None) -> int:
    return sum(1 for e in (liste if liste is not None else etats()) if not e.fait)


def bandeau() -> dict | None:
    """Bandeau de l'accueil : None si tout est fait ou si l'utilisateur l'a masqué."""
    from .models import ParametresCabinet

    if ParametresCabinet.charger().mise_en_route_masquee:
        return None
    liste = etats(detail=False)
    reste = restantes(liste)
    if reste == 0:
        return None
    return {"restantes": reste, "total": len(liste),
            "titres": [e.titre.lower() for e in liste if not e.fait]}
