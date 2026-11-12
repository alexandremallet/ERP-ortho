"""Signaux des paiements.

``paiement_rapproche`` est émis une seule fois, au moment où une facture devient
« payée » parce que toutes ses créances payeur ou établissement sont soldées
(``soldes.actualiser``). Arguments : ``sender=Facture``, ``facture`` (la facture à
jour) et ``utilisateur`` (ou None). Les relances s'y abonnent pour arrêter les étapes
à venir de la facture (brief §7 « Règles de relance », règle 2).

Émis dans la transaction du paiement : si un récepteur échoue, rien n'est enregistré.
"""
from django.dispatch import Signal

paiement_rapproche = Signal()
