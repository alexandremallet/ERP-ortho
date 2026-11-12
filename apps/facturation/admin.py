"""Administration technique de la facturation (gestionnaire) : consultation seule pour
les pièces émises, aucune suppression."""
from django.contrib import admin

from .models import (
    Avoir,
    Compteur,
    Creance,
    DemandeAttestation,
    Facture,
    LigneFacture,
    ParametresFacturation,
)


class SansSuppressionAdmin(admin.ModelAdmin):
    def has_delete_permission(self, request, obj=None):
        return False


class LectureSeuleAdmin(SansSuppressionAdmin):
    """Pièces produites par les services : rien ne s'y saisit à la main."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class LigneEnLigne(admin.TabularInline):
    model = LigneFacture
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ParametresFacturation)
class ParametresFacturationAdmin(SansSuppressionAdmin):
    list_display = ("__str__", "format_numero", "echeance_jours", "regroupement_jours")


@admin.register(Compteur)
class CompteurAdmin(LectureSeuleAdmin):
    list_display = ("serie", "dernier_numero")


@admin.register(Facture)
class FactureAdmin(LectureSeuleAdmin):
    list_display = ("__str__", "type", "statut", "date_emission", "echeance", "total")
    list_filter = ("statut", "type")
    inlines = [LigneEnLigne]


@admin.register(Avoir)
class AvoirAdmin(LectureSeuleAdmin):
    list_display = ("numero", "facture", "montant", "date_emission")


@admin.register(Creance)
class CreanceAdmin(LectureSeuleAdmin):
    list_display = ("__str__", "debiteur", "statut", "montant", "echeance", "facture")
    list_filter = ("debiteur", "statut")


@admin.register(DemandeAttestation)
class DemandeAttestationAdmin(LectureSeuleAdmin):
    list_display = ("__str__", "statut", "demandee_le", "nombre_relances")
    list_filter = ("statut",)
