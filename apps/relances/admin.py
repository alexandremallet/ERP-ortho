"""Administration technique des relances (gestionnaire) : consultation, aucune suppression.
Les relances se préparent et se valident par les services, jamais ici."""
from django.contrib import admin

from .models import DeclarationCreance, ParametresRelances, Relance, SuiviRecouvrement


class SansSuppressionAdmin(admin.ModelAdmin):
    def has_delete_permission(self, request, obj=None):
        return False


class LectureSeuleAdmin(SansSuppressionAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ParametresRelances)
class ParametresRelancesAdmin(SansSuppressionAdmin):
    def has_add_permission(self, request):
        return not ParametresRelances.objects.exists()


@admin.register(Relance)
class RelanceAdmin(LectureSeuleAdmin):
    # Aucun nom ni texte de message dans la liste.
    list_display = ("pk", "facture", "etape", "statut", "date_due", "montant", "envoyee_le")
    list_filter = ("etape", "statut")


@admin.register(SuiviRecouvrement)
class SuiviRecouvrementAdmin(LectureSeuleAdmin):
    list_display = ("pk", "facture", "contestee_le", "abandonnee_le", "decision_finale")


@admin.register(DeclarationCreance)
class DeclarationCreanceAdmin(LectureSeuleAdmin):
    # Aucun nom dans la liste : identifiants et montants seulement.
    list_display = ("pk", "patient_id", "statut", "montant", "date_lettre", "envoyee_le")
    list_filter = ("statut",)
