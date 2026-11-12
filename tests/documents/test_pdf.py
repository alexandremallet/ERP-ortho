import hashlib
import re
import subprocess
from urllib.parse import unquote
from pathlib import Path

import pytest

from apps.documents.management.commands.essai_pdf import contexte_essai, euros
from apps.documents.navigateur import trouver_navigateur
from apps.documents.pdf import (
    EchecGenerationPDF,
    NavigateurIntrouvable,
    empreinte_fichier,
    gabarit_vers_pdf,
    html_vers_pdf,
)

FAUX_NAVIGATEUR = Path(r"C:\faux\msedge.exe")
PDF_FICTIF = b"%PDF-1.7\n% fictif\n" + b"0" * 2000 + b"\n%%EOF\n"


def _argument(arguments, prefixe):
    (valeur,) = [a[len(prefixe):] for a in arguments if a.startswith(prefixe)]
    return Path(valeur)


class LanceurSimule:
    def __init__(self, contenu: bytes | None = PDF_FICTIF, exception: Exception | None = None):
        self.contenu, self.exception, self.appels = contenu, exception, []

    def __call__(self, arguments, delai_s):
        self.appels.append((arguments, delai_s))
        page = Path(unquote(arguments[-1].removeprefix("file:///")))
        self.html = page.read_text(encoding="utf-8")
        self.dossier = page.parent
        if self.exception:
            raise self.exception
        if self.contenu is not None:
            _argument(arguments, "--print-to-pdf=").write_bytes(self.contenu)


def test_succes(tmp_path):
    lanceur = LanceurSimule()
    destination = tmp_path / "sous" / "dossier" / "essai.pdf"
    resultat = html_vers_pdf("<p>Montant : 88,37 €</p>", destination, navigateur=FAUX_NAVIGATEUR,
                             lanceur=lanceur, delai_s=7)
    assert resultat == destination
    assert destination.read_bytes() == PDF_FICTIF
    assert lanceur.html == "<p>Montant : 88,37 €</p>"
    (arguments, delai_s), = lanceur.appels
    assert arguments[0] == str(FAUX_NAVIGATEUR) and delai_s == 7
    for attendu in ("--headless=new", "--disable-gpu", "--no-pdf-header-footer"):
        assert attendu in arguments
    assert arguments[-1].startswith("file:///")
    assert _argument(arguments, "--user-data-dir=").parent == lanceur.dossier
    assert "--host-resolver-rules=MAP * ~NOTFOUND" in arguments  # aucun accès réseau
    assert not lanceur.dossier.exists()  # temporaire nettoyé
    assert [p.name for p in destination.parent.iterdir()] == ["essai.pdf"]


def test_remplace_un_pdf_existant(tmp_path):
    destination = tmp_path / "essai.pdf"
    destination.write_bytes(b"ancien")
    html_vers_pdf("<p>x</p>", destination, navigateur=FAUX_NAVIGATEUR, lanceur=LanceurSimule())
    assert destination.read_bytes() == PDF_FICTIF


@pytest.mark.parametrize(
    ("lanceur", "message"),
    [
        (LanceurSimule(contenu=None), "aucun fichier"),
        (LanceurSimule(contenu=b"<html>erreur</html>"), "pas un PDF"),
        (LanceurSimule(contenu=b""), "pas un PDF"),
        (LanceurSimule(exception=subprocess.TimeoutExpired("msedge.exe", 3)), "3 s"),
        (LanceurSimule(exception=FileNotFoundError("absent")), "impossible"),
    ],
)
def test_echecs(lanceur, message, tmp_path):
    destination = tmp_path / "essai.pdf"
    with pytest.raises(EchecGenerationPDF, match=message):
        html_vers_pdf("<p>x</p>", destination, navigateur=FAUX_NAVIGATEUR, lanceur=lanceur, delai_s=3)
    assert not destination.exists()
    assert list(tmp_path.iterdir()) == []
    assert not lanceur.dossier.exists()


def test_navigateur_introuvable(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.documents.pdf.trouver_navigateur", lambda: None)
    with pytest.raises(NavigateurIntrouvable, match="ORTHO_NAVIGATEUR_PDF"):
        html_vers_pdf("<p>x</p>", tmp_path / "essai.pdf", lanceur=LanceurSimule())


def test_gabarit_essai_rendu(tmp_path):
    lanceur = LanceurSimule()
    gabarit_vers_pdf("documents/essai.html", contexte_essai(_Horloge()), tmp_path / "e.pdf",
                     navigateur=FAUX_NAVIGATEUR, lanceur=lanceur)
    html = lanceur.html
    assert "@page { size: A4;" in html
    assert "DONNÉES FICTIVES" in html and "FICTIF Camille – ESSAI-0001" in html
    assert html.count('<td class="montant">') == 3 * 3 + 1
    assert "88,37\u00a0€" in html and "40,30\u00a0€" in html  # total dû : 35,35 + 1,00 + 3,95
    assert "http://" not in html and "https://" not in html  # aucune ressource externe


class _Horloge:
    def strftime(self, motif):
        return "12/11/2026 à 21:00"


@pytest.mark.parametrize(
    ("montant", "texte"),
    [("88.37", "88,37\u00a0€"), ("0", "0,00\u00a0€"), ("1234.5", "1\u202f234,50\u00a0€"),
     ("2.005", "2,01\u00a0€")],
)
def test_euros(montant, texte):
    from decimal import Decimal

    assert euros(Decimal(montant)) == texte


def test_empreinte_fichier(tmp_path):
    fichier = tmp_path / "f.bin"
    fichier.write_bytes(b"contenu fictif" * 100000)
    assert empreinte_fichier(fichier) == hashlib.sha256(fichier.read_bytes()).hexdigest()


@pytest.mark.navigateur
@pytest.mark.skipif(trouver_navigateur() is None, reason="aucun navigateur Edge ou Chrome installé")
def test_vrai_pdf(tmp_path):
    destination = tmp_path / "essai.pdf"
    gabarit_vers_pdf("documents/essai.html", contexte_essai(_Horloge()), destination)
    contenu = destination.read_bytes()
    assert contenu.startswith(b"%PDF-")
    assert 5_000 < len(contenu) < 5_000_000
    assert b"%%EOF" in contenu[-1024:]
    # Une seule page A4 (595 × 842 points) : le pied de page fixe ne déborde pas.
    assert len(re.findall(rb"/Type\s*/Page[^s]", contenu)) == 1
    assert re.search(rb"/MediaBox\s*\[0 0 59[45](\.\d+)? 84[12](\.\d+)?\]", contenu)
