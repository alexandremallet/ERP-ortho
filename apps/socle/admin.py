from django.contrib import admin

from .models import Journal, ParametresCabinet, Tache


@admin.register(ParametresCabinet)
class ParametresCabinetAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return not ParametresCabinet.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Journal)
class JournalAdmin(admin.ModelAdmin):
    """Consultation seule : ni ajout, ni modification, ni suppression."""

    list_display = ("horodatage", "utilisateur", "action", "objet_type", "objet_id")
    list_filter = ("action",)
    date_hierarchy = "horodatage"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Tache)
class TacheAdmin(admin.ModelAdmin):
    list_display = ("libelle", "type", "statut", "echeance", "cree_le")
    list_filter = ("statut", "type")
    readonly_fields = ("cle", "objet_type", "objet_id", "cree_le", "close_le", "statut")

    def has_delete_permission(self, request, obj=None):
        return False
