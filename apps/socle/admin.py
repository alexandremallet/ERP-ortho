"""Administration technique du socle : CONSULTATION SEULE (dépannage).

Tout se modifie dans l'application, où s'appliquent les règles (journal en ajout seul,
on archive sans supprimer, dernier administrateur protégé) : paramètres du cabinet par
l'écran « Paramètres », tâches par leurs écrans, comptes par l'écran « Comptes ».
Les comptes et les groupes de Django passent donc eux aussi en lecture seule ici : ni
création, ni modification (droits, mot de passe), ni suppression.
"""
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth.models import Group

from .models import CompteurEchecs, Journal, ParametresCabinet, Tache


class LectureSeuleAdmin(admin.ModelAdmin):
    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ParametresCabinet)
class ParametresCabinetAdmin(LectureSeuleAdmin):
    pass


@admin.register(Journal)
class JournalAdmin(LectureSeuleAdmin):
    """Consultation seule : ni ajout, ni modification, ni suppression."""

    list_display = ("horodatage", "utilisateur", "action", "objet_type", "objet_id")
    list_filter = ("action",)
    date_hierarchy = "horodatage"


@admin.register(Tache)
class TacheAdmin(LectureSeuleAdmin):
    list_display = ("libelle", "type", "statut", "echeance", "cree_le")
    list_filter = ("statut", "type")


@admin.register(CompteurEchecs)
class CompteurEchecsAdmin(LectureSeuleAdmin):
    list_display = ("cle", "echecs", "dernier_echec", "attente_jusqu_a")


class CompteLectureSeuleAdmin(LectureSeuleAdmin, UserAdmin):
    list_display = ("username", "is_active", "is_superuser", "last_login")
    list_filter = ("is_active", "is_superuser", "groups")


class GroupeLectureSeuleAdmin(LectureSeuleAdmin, GroupAdmin):
    pass


for _modele, _classe in ((get_user_model(), CompteLectureSeuleAdmin),
                         (Group, GroupeLectureSeuleAdmin)):
    if admin.site.is_registered(_modele):
        admin.site.unregister(_modele)
    admin.site.register(_modele, _classe)
