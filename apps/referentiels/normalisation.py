"""Clés de rapprochement pour le dédoublonnage (import CSV, saisie)."""
import re
import unicodedata


def cle(texte: str | None) -> str:
    """Forme comparable d'un texte : sans accent, sans casse, sans ponctuation.

    « Résidence  Les Tilleuls » et « RESIDENCE LES-TILLEULS » donnent la même clé.
    """
    if not texte:
        return ""
    decompose = unicodedata.normalize("NFKD", str(texte))
    sans_accent = "".join(c for c in decompose if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", sans_accent.casefold()).strip()


def chiffres(texte: str | None) -> str:
    """Ne garde que les chiffres (téléphones, identifiants)."""
    return re.sub(r"\D", "", str(texte or ""))
