"""Export du dossier de recouvrement d'une facture (brief §6.7 « Fin de procédure »).

Archive zip : facture PDF (et pièce d'annulation de l'ancien système, s'il y en a une),
chaque relance (texte du message ou PDF
du courrier), ``preuves.csv`` (date, canal, identifiant externe, statut de chaque envoi),
avis de réception, ``chronologie.txt``. Aucune note de séance ni donnée clinique : seuls
les documents déjà adressés au débiteur y figurent. Écriture atomique, jamais
d'écrasement ; export tracé au journal.
"""
from __future__ import annotations

import csv
import io
import os
import tempfile
import zipfile
from datetime import datetime, time
from pathlib import Path

from django.db import transaction
from django.utils import timezone

from apps.documents.models import Envoi
from apps.documents.stockage import assainir_nom_fichier, ouvrir
from apps.facturation.messages import date_fr, euros
from apps.facturation.models import Facture
from apps.paiements.models import Allocation
from apps.socle import horloge
from apps.socle.journal import tracer

from .models import Relance, StatutRelance, SuiviRecouvrement
from .services import LIBELLES_ETAPES

COLONNES_PREUVES = (
    "piece", "etape", "envoi", "canal", "statut", "adresse", "prepare_le", "confirme_le",
    "envoye_le", "identifiant_externe", "simulation", "numero_suivi",
)


def _horodatage(instant) -> str:
    return timezone.localtime(instant).strftime("%d/%m/%Y %H:%M") if instant else ""


def _texte_envoi(envoi: Envoi, etape: str) -> str:
    lignes = [
        f"Étape : {etape}",
        f"Canal : {envoi.get_canal_display()}",
        f"Destinataire : {envoi.adresse}",
        f"Statut : {envoi.get_statut_display()}",
        f"Envoyé le : {_horodatage(envoi.envoye_le)}",
        f"Identifiant externe : {envoi.identifiant_externe}",
        f"Pièces jointes : {', '.join(d.nom_fichier for d in envoi.pieces.order_by('pk'))}",
        "",
        f"Objet : {envoi.objet}",
        "",
        envoi.corps,
    ]
    return "\n".join(lignes).rstrip() + "\n"


def _ligne_preuve(piece: str, etape: str, envoi: Envoi, numero_suivi: str = "") -> dict:
    return {
        "piece": piece, "etape": etape, "envoi": envoi.pk, "canal": envoi.canal,
        "statut": envoi.statut, "adresse": " / ".join(envoi.adresse.splitlines()),
        "prepare_le": _horodatage(envoi.cree_le), "confirme_le": _horodatage(envoi.confirme_le),
        "envoye_le": _horodatage(envoi.envoye_le),
        "identifiant_externe": envoi.identifiant_externe,
        "simulation": "oui" if envoi.simule else "non", "numero_suivi": numero_suivi,
    }


def _destination(destination: Path, facture: Facture) -> Path:
    destination = Path(destination)
    if destination.suffix.lower() == ".zip":
        destination.parent.mkdir(parents=True, exist_ok=True)
        base = destination
    else:
        destination.mkdir(parents=True, exist_ok=True)
        base = destination / assainir_nom_fichier(f"Dossier recouvrement {facture.numero}.zip")
    candidat, rang = base, 1
    while candidat.exists():
        rang += 1
        candidat = base.with_name(f"{base.stem}-{rang}{base.suffix}")
    return candidat


def _chronologie(facture: Facture, relances, suivi: SuiviRecouvrement | None) -> list[tuple]:
    evenements = []
    if facture.emise_le:
        evenements.append((facture.emise_le, f"Facture {facture.numero} émise : "
                                             f"{euros(facture.total)}, échéance le "
                                             f"{date_fr(facture.echeance)}"))
    if facture.envoyee_le:
        evenements.append((facture.envoyee_le, "Facture envoyée (J0 des relances)"))
    for relance in relances:
        libelle = LIBELLES_ETAPES[relance.code]
        if relance.statut == StatutRelance.ENVOYEE:
            texte = f"{libelle} envoyée : solde relancé {euros(relance.montant)}"
            if relance.date_limite:
                texte += f", date limite de paiement le {date_fr(relance.date_limite)}"
            if relance.numero_suivi:
                texte += f", suivi n° {relance.numero_suivi}"
            evenements.append((relance.envoyee_le, texte))
        elif relance.statut == StatutRelance.ANNULEE:
            evenements.append((relance.annulee_le, f"{libelle} annulée ({relance.motif_annulation})"))
        if relance.avis_reception_id:
            evenements.append((relance.avis_reception.cree_le,
                               f"Avis de réception rattaché à : {libelle.lower()}"))
    allocations = Allocation.objects.filter(creance__facture_id=facture.pk).select_related("paiement")
    for allocation in allocations:
        paiement = allocation.paiement
        etat = " (annulé)" if paiement.annule_le else ""
        evenements.append((timezone.make_aware(datetime.combine(paiement.date, time.min)),
            f"Paiement {paiement.get_mode_display().lower()} de {euros(allocation.montant)}{etat}"))
    for avoir in facture.avoirs.all():
        evenements.append((avoir.emis_le, f"Annulée par la pièce {avoir.numero} (ancien "
                                          f"système) : {euros(avoir.montant)}"))
    if facture.annulee_le and not facture.avoirs.exists():
        evenements.append((facture.annulee_le, "Facture annulée (son numéro ne resservira "
                                               "jamais)"))
    if suivi is not None:
        if suivi.contestee_le:
            evenements.append((suivi.contestee_le, "Facture contestée"))
        if suivi.contestation_levee_le:
            evenements.append((suivi.contestation_levee_le, "Contestation levée"))
        if suivi.decidee_le:
            evenements.append((suivi.decidee_le,
                               f"Décision : {suivi.get_decision_finale_display()}"))
    return sorted((e for e in evenements if e[0] is not None), key=lambda e: e[0])


def exporter_dossier(facture: Facture, destination: Path, utilisateur) -> Path:
    """Écrit l'archive zip du dossier de recouvrement et rend son chemin.

    ``destination`` : un dossier (nom de fichier choisi) ou un chemin ``.zip``. Un fichier
    existant n'est jamais écrasé (suffixe -2, -3…).
    """
    if utilisateur is None:
        raise ValueError("Un export se fait par un utilisateur identifié.")
    facture = Facture.objects.select_related("document", "patient").get(pk=facture.pk)
    if not facture.numero:
        raise ValueError("Seule une facture émise a un dossier de recouvrement.")
    relances = list(Relance.objects.filter(facture_id=facture.pk)
                    .select_related("document", "avis_reception").order_by("date_due", "pk"))
    suivi = SuiviRecouvrement.objects.filter(facture_id=facture.pk).first()
    envois_facture = Envoi.objects.filter(objet_type=Facture._meta.label_lower,
                                          objet_id=facture.pk).order_by("pk")

    fichiers: list[tuple[str, bytes]] = []
    preuves: list[dict] = []
    if facture.document_id:
        fichiers.append((f"facture/{facture.document.nom_fichier}",
                         ouvrir(facture.document).read_bytes()))
    for avoir in facture.avoirs.select_related("document"):
        if avoir.document_id:
            fichiers.append((f"facture/{avoir.document.nom_fichier}",
                             ouvrir(avoir.document).read_bytes()))
    for envoi in envois_facture:
        preuves.append(_ligne_preuve("facture", "envoi de la facture", envoi))

    for rang, relance in enumerate(relances, start=1):
        libelle = LIBELLES_ETAPES[relance.code]
        prefixe = f"relances/{rang:02d}-{relance.etape}"
        if relance.document_id:
            fichiers.append((f"{prefixe}-lettre.pdf", ouvrir(relance.document).read_bytes()))
        for envoi in relance.envois.order_by("pk"):
            numero = relance.numero_suivi if envoi.identifiant_externe == relance.numero_suivi else ""
            preuves.append(_ligne_preuve(f"{prefixe}-envoi{envoi.pk}", libelle, envoi, numero))
            pieces = list(envoi.pieces.order_by("pk"))
            if envoi.canal in ("courrier_simple", "recommande_ar"):
                if pieces and pieces[0].pk != relance.document_id:
                    fichiers.append((f"{prefixe}-envoi{envoi.pk}-{envoi.canal}.pdf",
                                     ouvrir(pieces[0]).read_bytes()))
            else:
                fichiers.append((f"{prefixe}-envoi{envoi.pk}-{envoi.canal}.txt",
                                 _texte_envoi(envoi, libelle).encode("utf-8")))
        if relance.avis_reception_id:
            fichiers.append((f"avis_reception/{relance.avis_reception.nom_fichier}",
                             ouvrir(relance.avis_reception).read_bytes()))

    tampon = io.StringIO()
    ecrivain = csv.DictWriter(tampon, fieldnames=COLONNES_PREUVES, delimiter=";",
                              lineterminator="\r\n")
    ecrivain.writeheader()
    ecrivain.writerows(preuves)
    fichiers.append(("preuves.csv", ("﻿" + tampon.getvalue()).encode("utf-8")))

    chronologie = [f"Dossier de recouvrement — facture {facture.numero}",
                   f"Référence : {facture.reference_paiement}",
                   f"Exporté le {_horodatage(horloge.maintenant())}", ""]
    chronologie += [f"{_horodatage(instant)}  {texte}"
                    for instant, texte in _chronologie(facture, relances, suivi)]
    fichiers.append(("chronologie.txt", ("\n".join(chronologie) + "\n").encode("utf-8")))

    chemin = _destination(destination, facture)
    fd, temporaire = tempfile.mkstemp(dir=chemin.parent, prefix=f".{chemin.name}.",
                                      suffix=".partiel")
    try:
        with os.fdopen(fd, "wb") as sortie:
            with zipfile.ZipFile(sortie, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                vus = set()
                for nom, contenu in fichiers:
                    if nom in vus:
                        continue
                    vus.add(nom)
                    archive.writestr(nom, contenu)
            sortie.flush()
            os.fsync(sortie.fileno())
        os.replace(temporaire, chemin)
    except BaseException:
        Path(temporaire).unlink(missing_ok=True)
        raise

    with transaction.atomic():
        suivi, _ = SuiviRecouvrement.objects.get_or_create(facture_id=facture.pk)
        suivi.dossier_exporte_le = horloge.maintenant()
        suivi.save(update_fields=["dossier_exporte_le", "modifie_le"])
        tracer("export_dossier_recouvrement", facture, utilisateur=utilisateur,
               fichiers=len(fichiers), relances=len(relances), envois=len(preuves))
    return chemin
