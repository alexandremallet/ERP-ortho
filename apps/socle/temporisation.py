"""Temporisation après des mots de passe faux (brief §10 « Mot de passe à l'ouverture »).

Connexion, déverrouillage et changement de mot de passe partagent la même règle :

- deux compteurs en base, celui du compte visé et celui du poste entier (application
  mono-poste : il n'y a pas d'adresse IP à distinguer) ;
- à partir du N-ième échec consécutif (N = ParametresCabinet.seuil_echecs_connexion,
  5 par défaut) pour le compte, ou du 2N-ième pour le poste, chaque nouvel échec impose
  une attente : 30 s, puis 1 min, 2 min, 4 min… plafonnée à 15 min ;
- pendant l'attente, le mot de passe n'est même pas vérifié (sinon la temporisation ne
  ralentirait rien) ; l'écran affiche « nouvel essai possible dans … » ;
- une connexion (ou un déverrouillage) réussie remet les deux compteurs à zéro ;
- jamais de blocage définitif : l'attente est toujours bornée, pour ne pas enfermer
  l'orthophoniste hors de son outil ;
- chaque mise en attente est tracée au journal d'audit (jamais le nom saisi ni le mot
  de passe).

Horloge : `apps.socle.horloge.maintenant`, remplacée dans les tests (aucun `sleep`).

# DÉCISION PROVISOIRE : seuils et durées (30 s de départ, doublement, plafond 15 min,
# seuil du poste = 2 × seuil du compte, compteur oublié après 24 h sans échec).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction

from . import horloge
from .models import CompteurEchecs, ParametresCabinet

SEUIL_DEFAUT = 5


def premier_delai_s() -> int:
    return int(getattr(settings, "CONNEXION_PREMIER_DELAI_S", 30))


def delai_max_s() -> int:
    return int(getattr(settings, "CONNEXION_DELAI_MAX_S", 15 * 60))


def oubli_apres() -> timedelta:
    return timedelta(hours=int(getattr(settings, "CONNEXION_OUBLI_HEURES", 24)))


def seuil_compte() -> int:
    seuil = (ParametresCabinet.objects.filter(pk=ParametresCabinet.PK_UNIQUE)
             .values_list("seuil_echecs_connexion", flat=True).first())
    return int(seuil or SEUIL_DEFAUT)


def seuil_poste() -> int:
    return 2 * seuil_compte()


def delai_pour(echecs: int, seuil: int) -> int:
    """Attente (secondes) imposée après `echecs` échecs consécutifs ; 0 sous le seuil."""
    if echecs < seuil:
        return 0
    rang = echecs - seuil  # 0 au seuil
    # Le plafond est atteint bien avant que 2**rang ne pose problème.
    return min(premier_delai_s() * (2 ** min(rang, 32)), delai_max_s())


def utilisateur_de(nom: str):
    """Compte actif ou non dont le nom correspond (sans casse), ou None."""
    nom = (nom or "").strip()
    if not nom or len(nom) > 150:
        return None
    modele = get_user_model()
    champ = modele.USERNAME_FIELD
    exact = modele._default_manager.filter(**{champ: nom}).first()
    return exact or modele._default_manager.filter(**{f"{champ}__iexact": nom}).first()


@dataclass(frozen=True)
class Attente:
    secondes: int

    @property
    def active(self) -> bool:
        return self.secondes > 0

    @property
    def texte(self) -> str:
        return duree_lisible(self.secondes)


def duree_lisible(secondes: int) -> str:
    """« 45 s », « 2 min », « 1 min 30 s »."""
    secondes = max(0, int(secondes))
    minutes, reste = divmod(secondes, 60)
    if not minutes:
        return f"{reste} s"
    return f"{minutes} min {reste} s" if reste else f"{minutes} min"


def _restant(compteur: CompteurEchecs | None, instant: datetime) -> int:
    if compteur is None or compteur.attente_jusqu_a is None:
        return 0
    reste = (compteur.attente_jusqu_a - instant).total_seconds()
    if reste <= 0:
        return 0
    return int(reste) + (0 if reste == int(reste) else 1)  # arrondi au-dessus


def attente(utilisateur=None) -> Attente:
    """Attente restante avant un nouvel essai pour ce compte (None : nom inconnu)."""
    instant = horloge.maintenant()
    cles = (CompteurEchecs.cle_compte(utilisateur), CompteurEchecs.POSTE)
    compteurs = {c.cle: c for c in CompteurEchecs.objects.filter(cle__in=cles)}
    return Attente(max(_restant(compteurs.get(cle), instant) for cle in cles))


def _incrementer(cle: str, seuil: int, instant: datetime) -> tuple[CompteurEchecs, int]:
    compteur, _ = CompteurEchecs.objects.select_for_update().get_or_create(cle=cle)
    if compteur.dernier_echec is not None and instant - compteur.dernier_echec > oubli_apres():
        compteur.echecs = 0
    compteur.echecs += 1
    compteur.dernier_echec = instant
    delai = delai_pour(compteur.echecs, seuil)
    compteur.attente_jusqu_a = instant + timedelta(seconds=delai) if delai else None
    compteur.save(update_fields=["echecs", "dernier_echec", "attente_jusqu_a"])
    return compteur, delai


def noter_echec(utilisateur=None, *, ecran: str) -> Attente:
    """Compte un mot de passe faux ; rend l'attente imposée désormais (peut être nulle).

    `utilisateur` : le compte visé s'il existe, sinon None (nom inconnu). `ecran` :
    « connexion », « deverrouillage » ou « mot_de_passe », pour le journal.
    """
    from .journal import tracer

    instant = horloge.maintenant()
    with transaction.atomic():
        compte, delai_compte = _incrementer(CompteurEchecs.cle_compte(utilisateur),
                                            seuil_compte(), instant)
        poste, delai_poste = _incrementer(CompteurEchecs.POSTE, seuil_poste(), instant)
        for portee, compteur, delai in (("compte", compte, delai_compte),
                                        ("poste", poste, delai_poste)):
            if delai:
                tracer("connexion_temporisee", utilisateur=utilisateur, portee=portee,
                       ecran=ecran, echecs=compteur.echecs, attente_s=delai,
                       compte_connu=utilisateur is not None)
    return Attente(max(delai_compte, delai_poste))


def remettre_a_zero(utilisateur) -> None:
    """Après une connexion ou un déverrouillage réussi : compteurs du compte et du poste."""
    CompteurEchecs.objects.filter(
        cle__in=(CompteurEchecs.cle_compte(utilisateur), CompteurEchecs.POSTE),
    ).update(echecs=0, dernier_echec=None, attente_jusqu_a=None)


def message(attente_: Attente) -> str:
    return (f"Trop de mots de passe faux de suite : nouvel essai possible dans "
            f"{attente_.texte}.")
