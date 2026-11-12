from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("dossiers/", include("apps.referentiels.urls")),
    path("actes/", include("apps.actes.urls")),
    path("facturation/", include("apps.facturation.urls")),
    path("paiements/", include("apps.paiements.urls")),
    path("ordonnances/", include("apps.ordonnances.urls")),
    path("", include("apps.socle.urls")),
]
