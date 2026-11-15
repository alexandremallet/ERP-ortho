"""Décision D86 : image de la signature déposée dans les paramètres, imprimée sur chaque
compte rendu. Images FABRIQUÉES par le test (quelques pixels), jamais une vraie signature."""
import struct
import zlib
from pathlib import Path

import pytest
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.bilans import rendu, services
from apps.bilans import signature as signature_mod
from apps.bilans.models import ParametresBilans
from apps.documents.models import Document
from apps.socle.models import Journal
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

pytestmark = pytest.mark.django_db


def png_fictif(largeur: int = 4, hauteur: int = 2) -> bytes:
    """Petite image PNG valide (pixels gris), fabriquée ici."""
    def bloc(nature: bytes, donnees: bytes) -> bytes:
        return (struct.pack(">I", len(donnees)) + nature + donnees
                + struct.pack(">I", zlib.crc32(nature + donnees) & 0xFFFFFFFF))

    lignes = b"".join(b"\x00" + b"\x80" * largeur for _ in range(hauteur))
    return (b"\x89PNG\r\n\x1a\n"
            + bloc(b"IHDR", struct.pack(">IIBBBBB", largeur, hauteur, 8, 0, 0, 0, 0))
            + bloc(b"IDAT", zlib.compress(lignes)) + bloc(b"IEND", b""))


def jpeg_fictif(largeur: int = 3, hauteur: int = 5) -> bytes:
    """En-tête JPEG minimal (SOI, APP0, SOF0, EOI) : assez pour les contrôles de forme."""
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof0 = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, hauteur, largeur, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app0 + sof0 + b"\xff\xd9"


def test_lire_image_controle_le_contenu():
    assert signature_mod.lire_image(png_fictif(4, 2)) == ("image/png", ".png", 4, 2)
    assert signature_mod.lire_image(jpeg_fictif(3, 5)) == ("image/jpeg", ".jpg", 3, 5)
    for contenu in (b"", b"GIF89a-fictif", b"%PDF-1.4 fictif", b"\x89PNG\r\n\x1a\nabime",
                    b"<svg></svg>"):
        with pytest.raises(signature_mod.ImageInvalide):
            signature_mod.lire_image(contenu)
    with pytest.raises(signature_mod.ImageInvalide, match="trop lourde"):
        signature_mod.lire_image(png_fictif() + b"\x00" * signature_mod.TAILLE_MAX)
    with pytest.raises(signature_mod.ImageInvalide, match="Dimensions"):
        signature_mod.lire_image(png_fictif(signature_mod.COTE_MAX + 1, 1))


def test_deposer_range_dans_le_dossier_des_donnees(utilisateur):  # noqa: F811
    document = signature_mod.deposer(png_fictif(), utilisateur)
    chemin = document.chemin_absolu.resolve()
    assert chemin.is_relative_to(Path(settings.DOCUMENTS_DIR).resolve())
    assert not chemin.is_relative_to(Path(settings.BASE_DIR).resolve())  # jamais le dépôt
    assert chemin.read_bytes() == png_fictif()
    assert ParametresBilans.charger().image_signature_id == document.pk
    assert Journal.objects.filter(action="signature_deposee").exists()
    # Remplacer : nouveau document ; l'ancien fichier reste (archivé, rien n'est supprimé).
    nouveau = signature_mod.deposer(jpeg_fictif(), utilisateur)
    assert ParametresBilans.charger().image_signature_id == nouveau.pk
    assert chemin.is_file() and Document.objects.filter(pk=document.pk).exists()
    # Retirer : plus d'image, fichiers conservés.
    signature_mod.retirer(utilisateur)
    assert ParametresBilans.charger().image_signature_id is None
    assert nouveau.chemin_absolu.is_file()
    assert Journal.objects.filter(action="signature_retiree").exists()


def test_imprimee_au_dessus_du_nom_sur_le_compte_rendu(bilan, utilisateur, cabinet,  # noqa: F811
                                                       faux_pdf):
    html = rendu.html_crbo(bilan)
    assert "data-image-signature" not in html  # sans image : espace pour signer à la main
    assert 'class="signataire" data-rubrique="signature"' in html
    signature_mod.deposer(png_fictif(), utilisateur)
    html = rendu.html_crbo(bilan)
    assert 'class="signataire avec-image"' in html
    debut = html.index('data-rubrique="signature"')
    morceau = html[debut:html.index("</td>", debut)]
    assert morceau.index('data-image-signature="oui"') < morceau.index('data-valeur="signature"')
    assert "data:image/png;base64," in morceau
    finalise = services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    assert "data:image/png;base64," in faux_pdf.html[-1]
    assert finalise.document_id is not None


def test_image_alteree_non_imprimee(utilisateur, bilan):  # noqa: F811
    document = signature_mod.deposer(png_fictif(), utilisateur)
    document.chemin_absolu.write_bytes(png_fictif(5, 5))  # modifiée hors du logiciel
    assert signature_mod.image_en_donnees() == ""
    assert "data-image-signature" not in rendu.html_crbo(bilan)


def test_ecran_des_parametres(connecte):  # noqa: F811
    url = reverse("bilans:signature")
    page = connecte.get(reverse("bilans:parametres")).content.decode()
    assert "Image de la signature" in page and 'type="file"' in page
    assert "Proposer la dictée des notes" in page
    # Pas une image : refusée.
    connecte.post(url, {"image": SimpleUploadedFile("signature.png", b"pas une image",
                                                    content_type="image/png")})
    assert ParametresBilans.charger().image_signature_id is None
    # PNG fabriqué : enregistré, visible.
    reponse = connecte.post(url, {"image": SimpleUploadedFile("sig.png", png_fictif(),
                                                              content_type="image/png")})
    assert reponse.status_code == 302
    assert ParametresBilans.charger().image_signature_id is not None
    page = connecte.get(reverse("bilans:parametres")).content.decode()
    assert "data:image/png;base64," in page and "Remplacer la signature" in page
    # Ne plus imprimer d'image.
    connecte.post(url, {"action": "enlever"})
    assert ParametresBilans.charger().image_signature_id is None
    assert connecte.get(url).status_code == 405
