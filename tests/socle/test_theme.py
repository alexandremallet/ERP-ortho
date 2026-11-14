"""Thème clair / sombre : les deux jeux de couleurs de static/css/theme.css définissent
exactement les mêmes variables ; l'impression reprend le jeu clair à l'identique ; le
script du thème respecte la politique de contenu (fichier externe, sans eval)."""
import re
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
THEME = (RACINE / "static" / "css" / "theme.css").read_text(encoding="utf-8")
SCRIPT = (RACINE / "static" / "js" / "theme.js").read_text(encoding="utf-8")
VARIABLE = re.compile(r"(--[a-z0-9-]+)\s*:\s*([^;]+);")


def sans_commentaires(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def bloc(css: str, selecteur: str, depuis: int = 0) -> str:
    """Contenu entre accolades de la première règle dont le sélecteur est exactement
    ``selecteur`` (après ``depuis``)."""
    motif = re.compile(r"(^|\})\s*" + re.escape(selecteur) + r"\s*\{", re.M)
    trouve = motif.search(css, depuis)
    assert trouve, f"Règle introuvable : {selecteur}"
    debut = trouve.end()
    return css[debut:css.index("}", debut)]


def variables(corps: str) -> dict[str, str]:
    return {nom: " ".join(valeur.split()) for nom, valeur in VARIABLE.findall(corps)}


CSS = sans_commentaires(THEME)
SOMBRE = bloc(CSS, ":root")
CLAIR = bloc(CSS, ':root[data-theme="clair"]')
IMPRESSION = CSS[CSS.index("@media print"):]
IMPRESSION_CLAIR = bloc(IMPRESSION, ':root,\n  :root[data-theme="clair"]')


def test_le_premier_bloc_root_est_le_jeu_sombre():
    assert "color-scheme: dark" in SOMBRE
    assert "color-scheme: light" in CLAIR


def test_les_deux_jeux_definissent_exactement_les_memes_noms():
    sombre, clair = variables(SOMBRE), variables(CLAIR)
    assert len(sombre) >= 40
    assert set(sombre) == set(clair), (
        f"Seulement en sombre : {sorted(set(sombre) - set(clair))} ; "
        f"seulement en clair : {sorted(set(clair) - set(sombre))}")


def test_les_mesures_ne_sont_pas_dans_les_jeux_de_couleurs():
    for nom in ("--cible", "--rayon", "--rail", "--espace"):
        assert nom not in variables(SOMBRE) and nom not in variables(CLAIR)


def test_l_impression_reprend_le_jeu_clair_a_l_identique():
    assert variables(IMPRESSION_CLAIR) == variables(CLAIR)
    assert "color-scheme: light" in IMPRESSION_CLAIR


def test_plus_aucune_couleur_en_dur_hors_des_jeux_de_variables():
    reste = CSS.replace(SOMBRE, "").replace(CLAIR, "").replace(IMPRESSION_CLAIR, "")
    couleurs = re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)", reste)
    # Seule exception : les aperçus de documents restent des feuilles blanches.
    assert couleurs == ["#ffffff"], couleurs


def test_contraste_du_texte_principal_dans_les_variables():
    def luminance(hexa):
        r, g, b = (int(hexa[i:i + 2], 16) / 255 for i in (1, 3, 5))
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    def contraste(a, b):
        la, lb = sorted((luminance(a), luminance(b)), reverse=True)
        return (la + 0.05) / (lb + 0.05)

    for jeu in (variables(SOMBRE), variables(CLAIR)):
        for fond in ("--fond", "--surface"):
            assert contraste(jeu["--texte"], jeu[fond]) >= 7
        assert contraste(jeu["--texte-doux"], jeu["--surface"]) >= 4.5
        assert contraste(jeu["--accent-texte"], jeu["--accent"]) >= 4.5


def test_script_du_theme_sans_eval_ni_reseau():
    for interdit in ("eval(", "new Function", "fetch(", "XMLHttpRequest", "innerHTML",
                     "document.write"):
        assert interdit not in SCRIPT
    assert '"ortho-theme"' in SCRIPT


def test_gabarit_de_tete_charge_le_script_sans_defer():
    tete = (RACINE / "templates" / "socle" / "_theme_tete.html").read_text(encoding="utf-8")
    balise = re.search(r"<script[^>]*>", tete).group(0)
    assert "js/theme.js" in balise and "defer" not in balise and "async" not in balise
    assert "</script>" in tete and re.search(r"<script[^>]*>\s*</script>", tete)
