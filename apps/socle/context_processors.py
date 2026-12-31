from . import mise_a_jour


def socle(request):
    """Délai de verrouillage pour le minuteur du navigateur (static/js/socle.js) ; aucun
    minuteur sans mot de passe (mode direct) ; `mot_de_passe_requis` pour les gabarits ;
    `mode_dictee` pour le micro des champs de texte (static/js/dictee.js, décision D105)."""
    from .middleware import delai_verrouillage, mot_de_passe_requis

    requis = mot_de_passe_requis()
    # Fonction, pas valeur : le gabarit ne l'appelle (une requête) que s'il s'en sert, soit
    # base.html ; les fragments HTMX n'en paient pas le prix.
    contexte = {"mot_de_passe_requis": requis, "mode_dictee": mode_dictee,
                "mise_a_jour": mise_a_jour.situation}
    user = getattr(request, "user", None)
    if not requis or user is None or not user.is_authenticated:
        contexte["verrouillage_minutes"] = None
    else:
        contexte["verrouillage_minutes"] = int(delai_verrouillage().total_seconds() // 60)
    return contexte


def mode_dictee() -> str:
    """Mode de la dictée lu dans les paramètres du cabinet ; « sur la tablette » tant que
    les paramètres n'existent pas encore (le défaut ne fait rien sortir du poste)."""
    from .models import ModeDictee, ParametresCabinet

    valeur = (ParametresCabinet.objects.filter(pk=ParametresCabinet.PK_UNIQUE)
              .values_list("mode_dictee", flat=True).first())
    return valeur if valeur in ModeDictee.values else ModeDictee.APPAREIL
