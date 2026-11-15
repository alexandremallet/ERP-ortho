"""`manage.py deposer_message_fictif [--ordonnance IMAGE] [--relever]` : démonstration de la
boîte de réception (décisions D74 et D75).

Dépose dans la boîte SIMULÉE (``<dossier des données>/boite-reception-simulee/``) :

- un message vocal FICTIF : un e-mail de messagerie vocale avec un petit fichier audio
  fabriqué (un bip d'une demi-seconde) et sa transcription simulée (une IDEC inventée d'un
  EHPAD inventé demande trois bilans de déglutition et laisse un numéro fictif) ;
- avec ``--ordonnance IMAGE`` : un e-mail fictif d'une IDEC avec cette image (ou ce PDF) en
  pièce jointe, comme une ordonnance envoyée avant la visite.

``--relever`` relève tout de suite la boîte (sinon : écran « Assistant », « Relever
maintenant »). Aucune donnée réelle, aucun envoi, aucun appel réseau.
"""
from __future__ import annotations

import io
import math
import os
import tempfile
import wave
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.socle import horloge
from connecteurs.boite_reception import SOUS_DOSSIER_TRANSCRIPTIONS, dossier_simule
from connecteurs.transcription import empreinte

DOMAINE = "exemple.invalid"
TRANSCRIPTION_FICTIVE = (
    "Bonjour, ici Madame Exempla, infirmière coordinatrice de l'EHPAD Les Exemples "
    "Fictifs. Je vous appelle pour une demande de trois bilans de déglutition pour des "
    "résidents. Vous pouvez me rappeler au 01 23 45 67 89. Merci, au revoir.")
EMAIL_ORDONNANCE = (
    "Bonjour,\n\nVeuillez trouver ci-joint l'ordonnance pour le bilan de déglutition de "
    "Mme FICTIVE Jeanne.\n\nCordialement,\nMme Exempla, IDEC\nEHPAD Les Exemples Fictifs\n")


def wav_fictif(graine: int) -> bytes:
    """Un bip d'une demi-seconde (8 kHz, mono) ; la graine change la note, donc l'empreinte."""
    frequence = 440 + (graine % 200)
    echantillons = bytearray()
    for i in range(4000):
        valeur = int(8000 * math.sin(2 * math.pi * frequence * i / 8000))
        echantillons += valeur.to_bytes(2, "little", signed=True)
    tampon = io.BytesIO()
    with wave.open(tampon, "wb") as sortie:
        sortie.setnchannels(1)
        sortie.setsampwidth(2)
        sortie.setframerate(8000)
        sortie.writeframes(bytes(echantillons))
    return tampon.getvalue()


def _ecrire(destination: Path, contenu: bytes) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporaire = tempfile.mkstemp(dir=destination.parent, prefix=".depot-", suffix=".partiel")
    try:
        with os.fdopen(fd, "wb") as sortie:
            sortie.write(contenu)
        os.replace(temporaire, destination)
    except BaseException:
        Path(temporaire).unlink(missing_ok=True)
        raise


def _courriel(expediteur: str, objet: str, texte: str) -> EmailMessage:
    courriel = EmailMessage()
    courriel["From"] = expediteur
    courriel["To"] = f"cabinet@{DOMAINE}"
    courriel["Subject"] = objet
    courriel["Date"] = format_datetime(horloge.maintenant())
    courriel["Message-ID"] = make_msgid(domain=DOMAINE)
    courriel.set_content(texte)
    return courriel


class Command(BaseCommand):
    help = ("Dépose un message vocal fictif (et, au choix, un e-mail avec une ordonnance "
            "fictive) dans la boîte de réception simulée.")

    def add_arguments(self, parser):
        parser.add_argument("--ordonnance", type=Path, default=None,
                            help="Image (PNG, JPEG, WebP) ou PDF FICTIF à joindre à un e-mail.")
        parser.add_argument("--relever", action="store_true",
                            help="Relever la boîte tout de suite.")

    def handle(self, *args, ordonnance=None, relever=False, **options):
        dossier = dossier_simule(Path(settings.DATA_DIR))
        horodatage = horloge.maintenant().strftime("%Y%m%d-%H%M%S-%f")

        audio = wav_fictif(int(horloge.maintenant().timestamp()))
        vocal = _courriel(f"Messagerie vocale <messagerie-vocale@{DOMAINE}>",
                          "Nouveau message vocal du 01 23 45 67 89",
                          "Vous avez reçu un nouveau message vocal. Le fichier est joint.")
        vocal.add_attachment(audio, maintype="audio", subtype="wav",
                             filename="message-vocal.wav")
        _ecrire(dossier / f"{horodatage}-1-vocal.eml", bytes(vocal))
        _ecrire(dossier / SOUS_DOSSIER_TRANSCRIPTIONS / f"{empreinte(audio)}.txt",
                TRANSCRIPTION_FICTIVE.encode("utf-8"))
        self.stdout.write("Message vocal fictif déposé (avec sa transcription simulée).")

        if ordonnance is not None:
            from apps.ordonnances.forms import type_de_fichier

            if not ordonnance.is_file():
                raise CommandError("Fichier de l'ordonnance introuvable.")
            contenu = ordonnance.read_bytes()
            trouve = type_de_fichier(contenu[:16])
            if trouve is None:
                raise CommandError("L'ordonnance doit être une image (PNG, JPEG, WebP) ou un PDF.")
            principal, secondaire = trouve[1].split("/", 1)
            courriel = _courriel(f"Mme Exempla <idec@{DOMAINE}>",
                                 "Ordonnance pour le bilan de déglutition", EMAIL_ORDONNANCE)
            courriel.add_attachment(contenu, maintype=principal, subtype=secondaire,
                                    filename=f"ordonnance{trouve[0]}")
            _ecrire(dossier / f"{horodatage}-2-ordonnance.eml", bytes(courriel))
            self.stdout.write("E-mail fictif avec l'ordonnance déposé.")

        if relever:
            from apps.assistant import boite

            rapport = boite.relever()
            self.stdout.write(rapport.message)
        else:
            self.stdout.write("Relevez la boîte : écran « Assistant », bouton « Relever "
                              "maintenant » (ou --relever).")
