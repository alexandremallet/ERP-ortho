def socle(request):
    """Délai de verrouillage pour le minuteur du navigateur (static/js/socle.js)."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {"verrouillage_minutes": None}
    from .middleware import delai_verrouillage

    return {"verrouillage_minutes": int(delai_verrouillage().total_seconds() // 60)}
