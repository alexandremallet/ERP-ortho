"""Administration technique des actes et tarifs (gestionnaire). Aucune suppression."""
from django.contrib import admin

from .models import Acte, GrilleTarifaire, Nomenclature, NoteSeance, TarifActe, Visite


class SansSuppressionAdmin(admin.ModelAdmin):
    def has_delete_permission(self, request, obj=None):
        return False


class TarifActeEnLigne(admin.TabularInline):
    model = TarifActe
    extra = 0
    can_delete = False


@admin.register(Nomenclature)
class NomenclatureAdmin(SansSuppressionAdmin):
    list_display = ("code", "libelle", "type", "archive_le")
    list_filter = ("type",)
    search_fields = ("code", "libelle")


@admin.register(GrilleTarifaire)
class GrilleTarifaireAdmin(SansSuppressionAdmin):
    list_display = ("date_effet", "valeur_lettre_cle_amo", "ifd", "tarif_km", "validee_le")
    inlines = [TarifActeEnLigne]


@admin.register(TarifActe)
class TarifActeAdmin(SansSuppressionAdmin):
    list_display = (
        "nomenclature",
        "grille",
        "renouvellement",
        "coefficient",
        "tarif",
        "part_obligatoire",
        "ticket_moderateur",
    )
    list_filter = ("grille", "renouvellement")


@admin.register(Visite)
class VisiteAdmin(SansSuppressionAdmin):
    list_display = ("date", "lieu", "acte_porteur", "mention_a_domicile_a_demander")
    readonly_fields = ("acte_porteur", "mention_a_domicile_a_demander")


@admin.register(Acte)
class ActeAdmin(SansSuppressionAdmin):
    list_display = ("pk", "date", "visite", "nomenclature", "type", "realisation", "circuit")
    list_filter = ("circuit", "realisation", "type")
    readonly_fields = (
        "grille",
        "coefficient",
        "montant_acte",
        "part_obligatoire",
        "ticket_moderateur",
        "porte_deplacement",
        "type_if",
        "indemnite_forfaitaire",
        "indemnite_kilometrique",
        "km_aller_retour",
        "circuit",
        "ald_en_rapport",
        "motifs_circuit",
        "part_cpam",
        "part_payeur",
        "part_etablissement",
        "calcule_le",
        "fige_le",
    )


@admin.register(NoteSeance)
class NoteSeanceAdmin(SansSuppressionAdmin):
    # Le texte confidentiel n'apparaît jamais dans les listes.
    list_display = ("pk", "acte", "cree_le", "modifie_le")
