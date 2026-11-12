"""Créances CPAM restées ouvertes (brief §6.6 « Paiements CPAM »).

``verifier_creances_cpam`` ouvre, pour chaque créance CPAM encore ouverte au-delà de
``ParametresPaiements.delai_verification_cpam_jours``, une tâche « vérifier dans
Soins 2000 » (type ``soins2000``, clé ``cpam:creance:<id>``), et clôt celles des créances
qui ne sont plus ouvertes. Idempotente : à appeler au démarrage puis régulièrement.
La tâche se clôt aussi dès que la créance est soldée (``soldes.actualiser``).
"""
from __future__ import annotations

from datetime import date

from django.db import transaction

from apps.facturation.messages import euros
from apps.facturation.models import Creance, Debiteur, StatutCreance
from apps.socle import horloge, taches
from apps.socle.models import Tache

from .models import ParametresPaiements
from .soldes import cle_tache_cpam, solde_creance


def libelle_tache_cpam(creance: Creance) -> str:
    # Aucun nom de patient : la liste « à faire » s'affiche à l'accueil.
    return (
        f"Vérifier dans Soins 2000 le paiement CPAM de l'acte n°{creance.acte_id} du "
        f"{creance.acte.date:%d/%m/%Y} ({euros(solde_creance(creance))} attendus)"
    )


def verifier_creances_cpam(aujourd_hui: date | None = None) -> int:
    """Ouvre les tâches de vérification dues ; rend le nombre de tâches nouvellement ouvertes.

    Une créance est due quand son ancienneté (``Creance.anciennete``, depuis la date de
    l'acte) atteint le délai paramétré. Une tâche déjà close à la main (vérification
    faite) n'est pas rouverte.
    """
    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    delai = ParametresPaiements.charger().delai_verification_cpam_jours
    ouvertes = 0
    with transaction.atomic():
        for creance in (Creance.objects.filter(debiteur=Debiteur.CPAM, statut=StatutCreance.OUVERTE)
                        .select_related("acte", "facture")):
            if creance.anciennete(aujourd_hui) < delai:
                continue
            cle = cle_tache_cpam(creance.pk)
            if Tache.objects.filter(cle=cle).exists():
                continue
            taches.ouvrir(Tache.Type.SOINS2000, libelle_tache_cpam(creance), cle=cle,
                          objet=creance, echeance=aujourd_hui)
            ouvertes += 1
        for tache in Tache.objects.filter(cle__startswith="cpam:creance:",
                                          statut=Tache.Statut.A_FAIRE):
            creance_id = int(tache.cle.rsplit(":", 1)[1])
            statut = Creance.objects.filter(pk=creance_id).values_list("statut", flat=True).first()
            if statut == StatutCreance.SOLDEE:
                taches.changer_statut(tache, Tache.Statut.FAITE)
            elif statut != StatutCreance.OUVERTE:
                taches.changer_statut(tache, Tache.Statut.ANNULEE)
    return ouvertes
