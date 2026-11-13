def socle(request):
    """Délai de verrouillage pour le minuteur du navigateur (static/js/socle.js) ; aucun
    minuteur sans mot de passe (mode direct) ; `mot_de_passe_requis` pour les gabarits."""
    from .middleware import delai_verrouillage, mot_de_passe_requis

    requis = mot_de_passe_requis()
    user = getattr(request, "user", None)
    if not requis or user is None or not user.is_authenticated:
        return {"verrouillage_minutes": None, "mot_de_passe_requis": requis}
    return {"verrouillage_minutes": int(delai_verrouillage().total_seconds() // 60),
            "mot_de_passe_requis": requis}
