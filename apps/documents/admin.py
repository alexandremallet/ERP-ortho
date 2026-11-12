"""Administration technique, en lecture seule : documents et envois ne se créent, ne se
modifient et ne se suppriment que par `stockage` et `envois` (aperçu et confirmation)."""
from django.contrib import admin

from .models import Document, Envoi


class LectureSeuleAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Document)
class DocumentAdmin(LectureSeuleAdmin):
    # Ni nom de fichier ni patient dans la liste : ils contiennent des noms de patients.
    list_display = ("id", "type", "taille", "cree_le")
    list_filter = ("type",)


@admin.register(Envoi)
class EnvoiAdmin(LectureSeuleAdmin):
    list_display = ("id", "canal", "statut", "simule", "tentatives", "cree_le", "envoye_le")
    list_filter = ("canal", "statut", "simule")
