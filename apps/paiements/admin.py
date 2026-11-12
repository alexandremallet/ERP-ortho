"""Administration technique des paiements (gestionnaire) : consultation, aucune suppression.
Les paiements, allocations et rapprochements se créent par les services, jamais ici."""
from django.contrib import admin

from .models import (
    Allocation,
    LigneReleve,
    Paiement,
    ParametresPaiements,
    ReleveBancaire,
    RemiseCheques,
    TropPercu,
)


class SansSuppressionAdmin(admin.ModelAdmin):
    def has_delete_permission(self, request, obj=None):
        return False


class LectureSeuleAdmin(SansSuppressionAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ParametresPaiements)
class ParametresPaiementsAdmin(SansSuppressionAdmin):
    def has_add_permission(self, request):
        return not ParametresPaiements.objects.exists()


@admin.register(ReleveBancaire)
class ReleveBancaireAdmin(LectureSeuleAdmin):
    list_display = ("pk", "format", "date_debut", "date_fin", "importe_le")


@admin.register(LigneReleve)
class LigneReleveAdmin(LectureSeuleAdmin):
    # Pas de libellé dans la liste : il contient souvent un nom.
    list_display = ("pk", "releve", "date", "montant", "statut")
    list_filter = ("statut",)


@admin.register(RemiseCheques)
class RemiseChequesAdmin(LectureSeuleAdmin):
    list_display = ("pk", "date", "ligne_releve")


@admin.register(Paiement)
class PaiementAdmin(LectureSeuleAdmin):
    list_display = ("pk", "date", "mode", "montant", "annule_le")
    list_filter = ("mode",)


@admin.register(Allocation)
class AllocationAdmin(LectureSeuleAdmin):
    list_display = ("pk", "paiement", "creance", "montant")


@admin.register(TropPercu)
class TropPercuAdmin(LectureSeuleAdmin):
    list_display = ("pk", "paiement", "montant", "statut")
