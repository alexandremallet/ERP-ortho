"""Création et clôture des tâches de la liste « à faire » (brief §6.11).

Les règles des autres modules ouvrent leurs tâches avec une clé stable, par exemple
`ouvrir(Tache.Type.ADELI_MANQUANT, "Obtenir le numéro ADELI", cle=f"adeli:{contact.pk}",
objet=contact, url_cible=...)` : rappeler la règle ne crée pas de doublon.
"""
from datetime import date

from django.db import IntegrityError, transaction

from . import horloge
from .journal import tracer
from .models import Tache


def _valider_url(url_cible: str) -> str:
    url_cible = url_cible or ""
    if url_cible and (not url_cible.startswith("/") or url_cible.startswith("//")):
        raise ValueError("url_cible doit être un chemin local de l'application (« /… »).")
    return url_cible


def _creer(type_, libelle, *, cle, objet, echeance, url_cible, utilisateur) -> Tache:
    tache = Tache.objects.create(
        type=type_,
        libelle=libelle,
        cle=cle,
        objet_type=objet._meta.label_lower if objet is not None else "",
        objet_id=objet.pk if objet is not None else None,
        echeance=echeance,
        url_cible=_valider_url(url_cible),
    )
    tracer("tache_ouverte", tache, utilisateur=utilisateur, type=type_)
    return tache


def ouvrir(type, libelle: str, *, cle: str, objet=None, echeance: date | None = None,
           url_cible: str = "", rouvrir: bool = False, utilisateur=None) -> Tache:
    """Ouvre la tâche de clé `cle`, sans jamais créer de doublon.

    - une tâche ouverte de même clé existe : elle est renvoyée telle quelle ;
    - seule une tâche close (faite ou annulée) existe : elle est renvoyée, sans être
      rouverte, sauf si `rouvrir=True`, auquel cas une NOUVELLE tâche est créée ;
    - aucune tâche : elle est créée.
    """
    if type not in Tache.Type.values:
        raise ValueError(f"Type de tâche inconnu : {type!r}")
    if not cle:
        raise ValueError("Une tâche créée par règle doit porter une clé.")
    _valider_url(url_cible)
    ouverte = Tache.objects.filter(cle=cle, statut=Tache.Statut.A_FAIRE).first()
    if ouverte:
        return ouverte
    derniere_close = Tache.objects.filter(cle=cle).order_by("-cree_le", "-id").first()
    if derniere_close and not rouvrir:
        return derniere_close
    try:
        with transaction.atomic():
            return _creer(type, libelle, cle=cle, objet=objet, echeance=echeance,
                          url_cible=url_cible, utilisateur=utilisateur)
    except IntegrityError:
        # Ouverte entre-temps : l'index partiel garantit l'unicité.
        return Tache.objects.get(cle=cle, statut=Tache.Statut.A_FAIRE)


def ajouter_libre(libelle: str, echeance: date | None = None, *, utilisateur=None) -> Tache:
    """Tâche saisie à la main, sans clé de dédoublonnage."""
    libelle = (libelle or "").strip()
    if not libelle:
        raise ValueError("Une tâche libre doit avoir un libellé.")
    return _creer(Tache.Type.LIBRE, libelle, cle=None, objet=None, echeance=echeance,
                  url_cible="", utilisateur=utilisateur)


def changer_statut(tache: Tache, statut: str, *, utilisateur=None) -> Tache:
    """Clôt (faite, annulée) une tâche ouverte, et trace le changement."""
    if statut not in (Tache.Statut.FAITE, Tache.Statut.ANNULEE):
        raise ValueError("Une tâche se clôt comme « faite » ou « annulée ».")
    if tache.statut == statut:
        return tache
    if not tache.ouverte:
        raise ValueError("Cette tâche est déjà close.")
    ancien = tache.statut
    tache.statut = statut
    tache.close_le = horloge.maintenant()
    tache.save(update_fields=["statut", "close_le"])
    tracer("tache_statut", tache, utilisateur=utilisateur, de=ancien, vers=statut)
    return tache


def clore(cle: str, *, statut: str = Tache.Statut.FAITE, utilisateur=None) -> Tache | None:
    """Clôt la tâche ouverte de clé `cle`, si elle existe (sinon ne fait rien)."""
    tache = Tache.objects.filter(cle=cle, statut=Tache.Statut.A_FAIRE).first()
    if tache is None:
        return None
    return changer_statut(tache, statut, utilisateur=utilisateur)
