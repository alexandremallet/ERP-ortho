"""Préparation de la saisie dans Soins 2000 (brief §6.10, §9 « Soins 2000 », annexe A).

L'application ne parle pas à Soins 2000 : ni API, ni import, ni pilotage de l'interface
(lot 9, soumis à décision). Elle PRÉPARE la saisie que l'utilisatrice fait elle-même ;
``SaisieSoins2000`` suit où en est cette saisie, acte par acte.

Règles sans exception (brief §1) :
- le code porteur de la carte CPS n'est jamais demandé, stocké ni journalisé : aucun
  champ ici, ni dans un formulaire, ne le porte ;
- aucune feuille de soins électronique ni télétransmission n'est produite ;
- rien ne se supprime.
"""
from django.db import models

from apps.actes.models import Acte, SansSuppression


class StatutSaisie(models.TextChoices):
    """Statuts du brief §6.10."""

    CARTE_LUE_SANS_ORDONNANCE = "carte_lue_sans_ordonnance", "Carte lue sans ordonnance"
    PRET_A_FACTURER = "pret_a_facturer", "Prêt à facturer"
    FACTURE = "facture", "Facturé"
    PAYE = "paye", "Payé"
    REJETE = "rejete", "Rejeté"


# Statuts déduits de l'acte tant que la saisie n'a pas été marquée faite.
STATUTS_CALCULES = (StatutSaisie.CARTE_LUE_SANS_ORDONNANCE, StatutSaisie.PRET_A_FACTURER)
# Statuts posés par l'utilisatrice (facturé, rejeté) ou par le paiement (payé).
STATUTS_MARQUES = (StatutSaisie.FACTURE, StatutSaisie.PAYE, StatutSaisie.REJETE)
# Ce qui reste à passer dans Soins 2000 : la « liste du soir » par défaut.
STATUTS_A_PASSER = (
    StatutSaisie.PRET_A_FACTURER,
    StatutSaisie.CARTE_LUE_SANS_ORDONNANCE,
    StatutSaisie.REJETE,
)


class SaisieSoins2000(SansSuppression):
    """Suivi de la saisie d'un acte dans Soins 2000 : un par acte, jamais supprimé."""

    acte = models.OneToOneField(
        Acte, on_delete=models.PROTECT, related_name="saisie_soins2000", editable=False,
    )
    statut = models.CharField(
        max_length=30, choices=StatutSaisie.choices,
        default=StatutSaisie.CARTE_LUE_SANS_ORDONNANCE, db_index=True, editable=False,
    )
    # DÉCISION PROVISOIRE : un acte qui sort des circuits Assurance Maladie (passé en F,
    # annulé…) avant d'être saisi garde sa fiche, retirée de la liste du soir ; le brief
    # n'a pas de statut pour ce cas et rien ne se supprime.
    dans_la_liste = models.BooleanField("dans la liste du soir", default=True, editable=False)
    facture_le = models.DateTimeField("facturé dans Soins 2000 le", null=True, blank=True,
                                      editable=False)
    paye_le = models.DateTimeField("payé le", null=True, blank=True, editable=False)
    rejete_le = models.DateTimeField("rejeté le", null=True, blank=True, editable=False)
    motif_rejet = models.TextField("motif du rejet", blank=True, editable=False)
    note = models.TextField(
        "note", blank=True,
        help_text="Note de travail sur la saisie ; aucune donnée clinique.",
    )

    class Meta:
        verbose_name = "saisie Soins 2000"
        verbose_name_plural = "saisies Soins 2000"
        ordering = ["-acte__date", "acte__visite_id", "acte__ordre_saisie", "acte_id"]

    def __str__(self):
        # Aucun nom de patient : peut apparaître dans un journal.
        return f"Saisie Soins 2000 n°{self.pk} (acte n°{self.acte_id})"

    @property
    def marquee(self) -> bool:
        return self.statut in STATUTS_MARQUES
