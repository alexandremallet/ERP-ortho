"""Veille des tarifs (brief §7 « Tarifs et parts », règle 6 ; §6.11 « version de la NGAP à vérifier »).

- Chaque mois, une tâche `veille_ngap` invite à vérifier la version de la NGAP et la
  grille FNO : `ouvrir_tache_de_veille(aujourd_hui)`, idempotente (clé `veille_ngap:AAAA-MM`).
- Un avertissement du tableau de bord signale une grille tarifaire non validée, ou
  l'absence de grille en vigueur aujourd'hui : `controle_des_tarifs`, enregistré dans
  `apps.socle.avertissements` par `ActesConfig.ready()`. Ce contrôle s'exécute à chaque
  affichage de l'accueil ; il ouvre aussi la tâche du mois (idempotent).
- La mise à jour des tarifs se valide à la main (écran « Tarifs et nomenclature »).
"""
from datetime import date

from django.urls import reverse

from apps.socle import horloge, taches
from apps.socle.avertissements import Avertissement
from apps.socle.models import Tache
from regles.tarifs import AucuneGrilleEnVigueur

from .models import GrilleTarifaire


def cle_du_mois(jour: date) -> str:
    return f"veille_ngap:{jour:%Y-%m}"


def ouvrir_tache_de_veille(aujourd_hui: date | None = None) -> Tache:
    """Ouvre (une seule fois par mois) la tâche de veille de la NGAP et de la grille FNO.

    Une tâche du mois déjà close n'est pas rouverte. La tâche d'un mois précédent restée
    ouverte n'est pas close d'office : c'est à l'utilisatrice de la clore.
    """
    jour = aujourd_hui or horloge.aujourdhui()
    return taches.ouvrir(
        Tache.Type.VEILLE_NGAP,
        f"Veille tarifaire {jour:%m/%Y} : vérifier la version de la NGAP et la grille FNO",
        cle=cle_du_mois(jour),
        url_cible=reverse("actes:tarifs"),
    )


def empreinte_source_a_verifier() -> str | None:
    """Comparaison de l'empreinte de la page source de la grille (brief §7 Tarifs, règle 6).

    NON IMPLÉMENTÉ : il faudrait télécharger les pages publiques de la FNO et d'ameli,
    donc un flux sortant (brief §9 « Grille FNO et NGAP ») qui doit passer par un
    connecteur de `connecteurs/`, désactivable et simulé par défaut. En attendant, la
    fonction rend toujours None (« rien à signaler ») et la vérification se fait à la
    main, guidée par la tâche mensuelle.
    """
    return None


def controle_des_tarifs() -> list[Avertissement]:
    """Avertissements « grille non validée » et « aucune grille en vigueur aujourd'hui »."""
    aujourd_hui = horloge.aujourdhui()
    ouvrir_tache_de_veille(aujourd_hui)
    url = reverse("actes:tarifs")
    resultats = []
    try:
        GrilleTarifaire.objects.en_vigueur(aujourd_hui)
    except AucuneGrilleEnVigueur:
        resultats.append(Avertissement(
            "alerte",
            f"Aucune grille tarifaire en vigueur aujourd'hui ({aujourd_hui:%d/%m/%Y}) : "
            "les actes de ce jour ne peuvent pas être chiffrés.",
            url,
        ))
    non_validees = GrilleTarifaire.objects.filter(validee_le__isnull=True).count()
    if non_validees:
        resultats.append(Avertissement(
            "attention",
            f"Grille tarifaire non validée ({non_validees}) : vérifiez-la contre la grille FNO "
            "puis validez-la à la main.",
            url,
        ))
    return resultats
