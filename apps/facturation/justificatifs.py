"""Ordonnances jointes aux factures d'établissement (décision D155).

- ``elements(facture)``               un élément par acte facturé, avec son ordonnance ou None
- ``document_ordonnances(facture)``   un seul PDF de toutes les ordonnances, pour l'e-mail
- ``pdf_a_imprimer(facture)``         la facture suivie des ordonnances, en un seul PDF

L'ordonnance retenue est la dernière rattachée à l'acte (la corrigée remplace la première).
Son fichier d'origine n'est jamais modifié : les photos sont seulement copiées, allégées et
mises sur une page A4. Le PDF archivé de la facture est repris tel quel.
"""
import io
from dataclasses import dataclass

from django.urls import reverse

from apps.documents.models import TypeDocument
from apps.documents.stockage import ouvrir, ranger

from .models import Facture
from .services import ErreurFacturation

# Un e-mail au-delà de 25 Mo est refusé par les messageries ; l'encodage en ajoute un tiers.
TAILLE_MAX_JOINTE = 17 * 1024 * 1024
A4 = (1240, 1754)  # A4 à 150 points par pouce
MARGE = 40


class OrdonnancesManquantes(ErreurFacturation):
    """L'établissement exige les ordonnances et il en manque."""


@dataclass(frozen=True)
class Element:
    acte: object
    ordonnance: object | None

    @property
    def patient(self):
        return self.acte.patient

    @property
    def url_ajout(self) -> str:
        return (reverse("ordonnances:nouvelle")
                + f"?patient={self.acte.patient_id}&acte={self.acte.pk}")


def elements(facture: Facture) -> list[Element]:
    """Dans l'ordre des lignes de la facture : date, puis nom du patient."""
    from apps.ordonnances.services import ordonnance_courante

    creances = (facture.creances.filter(acte__isnull=False).select_related("acte__patient")
                .order_by("acte__date", "acte__patient__nom", "acte__patient__prenom", "acte_id"))
    return [Element(c.acte, ordonnance_courante(c.acte)) for c in creances]


def contexte(facture: Facture) -> dict:
    liste = elements(facture)
    return {
        "facture": facture,
        "elements": liste,
        "manquantes": [e for e in liste if e.ordonnance is None],
        "nombre": len({e.ordonnance.pk for e in liste if e.ordonnance is not None}),
        "exigees": facture.lieu.joindre_ordonnances,
        "papier": facture.lieu.facture_papier,
    }


def exiger_completes(facture: Facture) -> None:
    """Refuse, en nommant les patients, si l'établissement exige les ordonnances."""
    if not facture.lieu.joindre_ordonnances:
        return
    manquantes = [e for e in elements(facture) if e.ordonnance is None]
    if manquantes:
        noms = ", ".join(dict.fromkeys(e.patient.reference for e in manquantes))
        raise OrdonnancesManquantes(
            f"il manque l'ordonnance de : {noms}. Cet établissement les exige avec la "
            "facture : ajoutez-les, puis recommencez.")


def verifier_envoi(facture: Facture) -> None:
    """Ce qui interdit l'e-mail d'une facture d'établissement (à vérifier avant l'émission)."""
    if facture.lieu.facture_papier:
        raise ErreurFacturation("cet établissement n'accepte que le papier (réglage sur sa "
                                "fiche) : imprimez la facture.")
    exiger_completes(facture)


def _page_de_photo(contenu: bytes) -> bytes:
    """Photo remise à l'endroit, réduite et centrée sur une page A4."""
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(contenu)) as source:
        image = ImageOps.exif_transpose(source)
        if image.mode in ("RGBA", "LA", "P"):
            image = image.convert("RGBA")
            fond = Image.new("RGBA", image.size, "white")
            fond.alpha_composite(image)
            image = fond
        image = image.convert("RGB")
    page = Image.new("RGB", A4 if image.height >= image.width else A4[::-1], "white")
    image = ImageOps.contain(image, (page.width - 2 * MARGE, page.height - 2 * MARGE))
    page.paste(image, ((page.width - image.width) // 2, (page.height - image.height) // 2))
    sortie = io.BytesIO()
    page.save(sortie, "PDF", resolution=150, quality=80)
    return sortie.getvalue()


def _ajouter_ordonnances(assemblage, facture: Facture) -> int:
    from pypdf import PdfReader

    vues: set[int] = set()
    for element in elements(facture):
        ordonnance = element.ordonnance
        if ordonnance is None or ordonnance.document_id in vues:
            continue
        vues.add(ordonnance.document_id)
        contenu = ouvrir(ordonnance.document).read_bytes()
        try:
            if not contenu.startswith(b"%PDF-"):
                contenu = _page_de_photo(contenu)
            assemblage.append(PdfReader(io.BytesIO(contenu)))
        except Exception as erreur:  # fichier abîmé ou protégé : jamais une page en moins
            raise ErreurFacturation(
                f"l'ordonnance de {element.patient.reference} est illisible ou protégée : "
                "enregistrez-la de nouveau.") from erreur
    return len(vues)


def _octets(assemblage) -> bytes:
    sortie = io.BytesIO()
    assemblage.write(sortie)
    return sortie.getvalue()


def document_ordonnances(facture: Facture):
    """PDF rangé au dossier de l'établissement, joint à l'e-mail de la facture."""
    from pypdf import PdfWriter

    exiger_completes(facture)
    assemblage = PdfWriter()
    _ajouter_ordonnances(assemblage, facture)
    contenu = _octets(assemblage)
    if len(contenu) > TAILLE_MAX_JOINTE:
        raise ErreurFacturation(
            f"les ordonnances pèsent {len(contenu) // (1024 * 1024)} Mo, trop pour un e-mail. "
            "Téléchargez la facture avec ses ordonnances et remettez-la sur papier.")
    return ranger(contenu, type=TypeDocument.ORDONNANCE,
                  nom=f"Ordonnances de la facture {facture.numero}.pdf", lieu=facture.lieu)


def pdf_a_imprimer(facture: Facture) -> bytes:
    """La facture archivée, puis les ordonnances connues (celles qui manquent sont
    signalées à l'écran, sans empêcher l'impression)."""
    from pypdf import PdfReader, PdfWriter

    assemblage = PdfWriter()
    try:
        assemblage.append(PdfReader(io.BytesIO(ouvrir(facture.document).read_bytes())))
    except OSError:
        raise
    except Exception as erreur:
        raise ErreurFacturation("le PDF de la facture est illisible.") from erreur
    _ajouter_ordonnances(assemblage, facture)
    return _octets(assemblage)
