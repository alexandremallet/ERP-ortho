from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("dossiers/", include("apps.referentiels.urls")),
    path("actes/", include("apps.actes.urls")),
    path("facturation/", include("apps.facturation.urls")),
    path("paiements/", include("apps.paiements.urls")),
    path("relances/", include("apps.relances.urls")),
    path("ordonnances/", include("apps.ordonnances.urls")),
    path("bilans/", include("apps.bilans.urls")),
    path("soins2000/", include("apps.soins2000.urls")),
    path("sauvegarde/", include("apps.sauvegarde.urls")),
    path("envois/", include("apps.documents.urls")),
    path("assistant/", include("apps.assistant.urls")),
    path("", include("apps.socle.urls")),
]
