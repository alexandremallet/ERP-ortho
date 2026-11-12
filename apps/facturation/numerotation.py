"""Numérotation des factures et des avoirs (brief §7 « Factures », règle 1).

Chronologique, continue, sans trou ni réutilisation :

- ``suivant`` ne s'appelle que dans la transaction qui enregistre la pièce numérotée ;
  si cette transaction échoue (PDF impossible, par exemple), le compteur revient en
  arrière avec elle et le numéro n'est pas consommé ;
- le compteur est verrouillé pendant la transaction (``select_for_update`` ; sous
  SQLite, l'écriture sérialise déjà les transactions) ;
- format et numéro de départ viennent de ``ParametresFacturation``.

# DÉCISION PROVISOIRE : la séquence est continue d'une année sur l'autre (pas de remise
# à 1 au 1er janvier) ; ``{annee}`` n'est qu'un préfixe lisible. Le numéro de départ ne
# compte que tant qu'aucune pièce de la série n'a été numérotée.
"""
from __future__ import annotations

from datetime import date

from django.db import transaction

from apps.socle import horloge

from .models import Compteur, ParametresFacturation, SerieNumero


class NumerotationHorsTransaction(RuntimeError):
    """Un numéro ne s'attribue que dans la transaction qui enregistre la pièce."""


def _format_et_depart(serie: str, parametres: ParametresFacturation) -> tuple[str, int]:
    if serie == SerieNumero.FACTURE:
        return parametres.format_numero, parametres.numero_depart
    if serie == SerieNumero.AVOIR:
        return parametres.format_numero_avoir, parametres.numero_depart_avoir
    raise ValueError(f"Série de numéros inconnue : {serie}")


def formater(modele: str, *, sequence: int, annee: int) -> str:
    return modele.format(sequence=sequence, annee=annee)


def apercu_suivant(serie: str, le: date | None = None) -> str:
    """Numéro que recevrait la prochaine pièce, sans le réserver (affichage seulement)."""
    parametres = ParametresFacturation.charger()
    modele, depart = _format_et_depart(serie, parametres)
    dernier = Compteur.objects.filter(serie=serie).values_list("dernier_numero", flat=True).first()
    sequence = dernier + 1 if dernier else depart
    return formater(modele, sequence=sequence, annee=(le or horloge.aujourdhui()).year)


def suivant(serie: str, le: date | None = None) -> str:
    """Réserve et rend le numéro suivant de la série ``serie``, daté de ``le``."""
    connexion = transaction.get_connection()
    if not connexion.in_atomic_block:
        raise NumerotationHorsTransaction(
            "Le numéro s'attribue dans la transaction qui enregistre la pièce."
        )
    parametres = ParametresFacturation.charger()
    modele, depart = _format_et_depart(serie, parametres)
    compteur, _ = Compteur.objects.select_for_update().get_or_create(serie=serie)
    sequence = compteur.dernier_numero + 1 if compteur.dernier_numero else depart
    compteur.dernier_numero = sequence
    compteur.save(update_fields=["dernier_numero", "modifie_le"])
    return formater(modele, sequence=sequence, annee=(le or horloge.aujourdhui()).year)
