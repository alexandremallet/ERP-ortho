"""Administration technique des ordonnances et demandes aux médecins. Aucune suppression ;
le scan d'origine et les résultats du contrôle ne s'y modifient pas."""
from django.contrib import admin

from .models import DemandeMedecin, Ordonnance, ParametresOrdonnances, PointDemande


class SansSuppressionAdmin(admin.ModelAdmin):
    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ParametresOrdonnances)
class ParametresOrdonnancesAdmin(SansSuppressionAdmin):
    pass


@admin.register(Ordonnance)
class OrdonnanceAdmin(SansSuppressionAdmin):
    list_display = ("pk", "date_ordonnance", "verdict", "question_ald", "recue_le", "controlee_le")
    list_filter = ("verdict",)
    readonly_fields = ("document", "document_export", "verdict", "non_conformites",
                       "question_ald", "controles", "controlee_le")


class PointDemandeEnLigne(admin.TabularInline):
    model = PointDemande
    extra = 0
    can_delete = False
    readonly_fields = ("patient", "acte", "ordonnance", "non_conformites", "question_ald",
                       "demande_ordonnance", "actif", "resolution", "resolu_le")


@admin.register(DemandeMedecin)
class DemandeMedecinAdmin(SansSuppressionAdmin):
    list_display = ("pk", "medecin", "statut", "canal", "demande_adeli", "envoyee_le")
    list_filter = ("statut", "canal")
    readonly_fields = ("objet", "corps", "envoi", "envoi_relance", "tache_appel")
    inlines = [PointDemandeEnLigne]
