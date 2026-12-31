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


def numero_national(valeur: str | None) -> str | None:
    """« 06 12 34 56 78 », « +33 6 12… », « 0033 6… », « +33 (0)6… » → « 0612345678 » ;
    None si ce n'est pas un numéro de téléphone français."""
    brut = re.sub(r"[\s.\-()/]", "", str(valeur or ""))
    brut = brut.replace("+33(0)", "+33")
    if re.fullmatch(r"\+330[1-9]\d{8}", brut) or re.fullmatch(r"00330[1-9]\d{8}", brut):
        brut = brut.replace("+330", "+33", 1).replace("00330", "0033", 1)
    if re.fullmatch(r"0[1-9]\d{8}", brut):
        return brut
    trouve = re.fullmatch(r"(?:\+33|0033)([1-9]\d{8})", brut)
    return "0" + trouve[1] if trouve else None


def telephone_comparable(valeur: str | None) -> str:
    """Forme comparable d'un numéro (décision D124, « pas de doublon sur une fiche ») :
    les chiffres de sa forme nationale ; « +33 1 00… », « 0033 1 00… », « 01.00… » et
    « 01 00… » donnent la même valeur. Un numéro étranger garde ses seuls chiffres."""
    return numero_national(valeur) or chiffres(valeur)
