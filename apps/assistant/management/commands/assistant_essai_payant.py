"""`manage.py assistant_essai_payant [--reel] [--image]` : essai réel du modèle payant
(Claude), décision D108 du 22/11/2026.

Sans `--reel`, la commande explique ce qu'elle ferait et s'arrête : rien n'est envoyé.

Avec `--reel`, elle envoie UNE question de quelques mots, sans aucune donnée (« réponds par
le mot OK », réponse attendue sous la forme d'un seul champ) ; avec `--image` en plus, une
image fabriquée sur place (une fausse ordonnance au nom « PATIENT FICTIF »). Elle affiche la
durée, les jetons et la réponse, vérifiée contre la forme attendue. Coût : quelques
centimes au plus. Les jetons sont comptés dans le suivi du coût de l'écran Assistant.

La clé est lue dans le coffre de Windows (enregistrée sur l'écran Plus → Assistant, décision
D120) ; à défaut, dans le dossier « secrets » du dossier des données ou dans le fichier
désigné par la variable ORTHO_FICHIER_CLE_ANTHROPIC. Elle n'est jamais affichée.
"""
from __future__ import annotations

import struct
import zlib

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.assistant import services
from apps.assistant.models import ParametresIA
from apps.socle.journal import tracer
from connecteurs.ia import ErreurIA, ImageIA, RequeteIA

COMPETENCE_ESSAI = "assistant.essai_payant"
SCHEMA_OK = {"type": "object", "properties": {"reponse": {"type": "string"}},
             "required": ["reponse"], "additionalProperties": False}
SCHEMA_IMAGE = {"type": "object", "properties": {"nom_patient": {"type": "string"}},
                "required": ["nom_patient"], "additionalProperties": False}
LIGNES_IMAGE = ("ORDONNANCE FICTIVE", "DR EXEMPLE", "PATIENT FICTIF", "BILAN ORTHOPHONIQUE")

# Police 5 × 7 points, juste les lettres utiles (aucune bibliothèque d'images).
_POLICE = {
    "A": (".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "B": ("####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."),
    "C": (".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."),
    "D": ("####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."),
    "E": ("#####", "#....", "#....", "####.", "#....", "#....", "#####"),
    "F": ("#####", "#....", "#....", "####.", "#....", "#....", "#...."),
    "H": ("#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "I": (".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."),
    "L": ("#....", "#....", "#....", "#....", "#....", "#....", "#####"),
    "M": ("#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"),
    "N": ("#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"),
    "O": (".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "P": ("####.", "#...#", "#...#", "####.", "#....", "#....", "#...."),
    "Q": (".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"),
    "R": ("####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"),
    "T": ("#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."),
    "U": ("#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "V": ("#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."),
    "X": ("#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"),
    " ": (".....",) * 7,
}
_ECHELLE, _MARGE, _INTERLIGNE = 4, 24, 16


def _morceau(nature: bytes, donnees: bytes) -> bytes:
    return (struct.pack(">I", len(donnees)) + nature + donnees
            + struct.pack(">I", zlib.crc32(nature + donnees) & 0xFFFFFFFF))


def image_fictive(lignes=LIGNES_IMAGE) -> bytes:
    """PNG en niveaux de gris : texte noir sur fond blanc, fabriqué sur place."""
    largeur_car = 6 * _ECHELLE
    largeur = 2 * _MARGE + max(len(l) for l in lignes) * largeur_car
    hauteur = 2 * _MARGE + len(lignes) * (7 * _ECHELLE + _INTERLIGNE)
    pixels = [bytearray(b"\xff" * largeur) for _ in range(hauteur)]
    for rang, ligne in enumerate(lignes):
        haut = _MARGE + rang * (7 * _ECHELLE + _INTERLIGNE)
        for position, lettre in enumerate(ligne):
            gauche = _MARGE + position * largeur_car
            for y, motif in enumerate(_POLICE[lettre]):
                for x, point in enumerate(motif):
                    if point != "#":
                        continue
                    for dy in range(_ECHELLE):
                        rangee = pixels[haut + y * _ECHELLE + dy]
                        debut = gauche + x * _ECHELLE
                        rangee[debut:debut + _ECHELLE] = b"\x00" * _ECHELLE
    brut = b"".join(b"\x00" + bytes(rangee) for rangee in pixels)
    return (b"\x89PNG\r\n\x1a\n"
            + _morceau(b"IHDR", struct.pack(">IIBBBBB", largeur, hauteur, 8, 0, 0, 0, 0))
            + _morceau(b"IDAT", zlib.compress(brut, 9))
            + _morceau(b"IEND", b""))


def requete_ok() -> RequeteIA:
    return RequeteIA(systeme="Réponds par le mot OK.", utilisateur="Réponds par le mot OK.",
                     schema=SCHEMA_OK, max_jetons=20, competence=COMPETENCE_ESSAI)


def requete_image() -> RequeteIA:
    return RequeteIA(systeme="Tu lis une image d'essai, entièrement fictive.",
                     utilisateur="Quel nom de patient est écrit sur cette ordonnance fictive ?",
                     images=(ImageIA(image_fictive(), "image/png"),), schema=SCHEMA_IMAGE,
                     max_jetons=50, competence=COMPETENCE_ESSAI)


class Command(BaseCommand):
    help = ("Essai réel du modèle payant (Claude) : une question de quelques mots, sans aucune "
            "donnée. Sans --reel, explique seulement ce qui serait fait.")

    def add_arguments(self, parser):
        parser.add_argument("--reel", action="store_true",
                            help="Faire vraiment l'essai (appel payant, quelques centimes).")
        parser.add_argument("--image", action="store_true",
                            help="Ajouter la lecture d'une image fictive fabriquée sur place.")

    def handle(self, *args, reel=False, image=False, **options):
        parametres = ParametresIA.charger()
        etat = services.etat_payant(parametres)
        ecrire = self.stdout.write
        ecrire(f"Modèle payant : {etat.modele or '(aucun)'}")
        ecrire("Installation : " + ("faite." if etat.bibliotheque
                                    else "Le modèle payant n'est pas encore installé sur ce poste."))
        if etat.source == "coffre":
            ecrire("Clé : présente (coffre de Windows).")
        elif etat.autre_fichier:
            ecrire("Clé : " + ("présente" if etat.cle == "presente" else etat.cle)
                   + " (fichier désigné par la variable ORTHO_FICHIER_CLE_ANTHROPIC).")
        else:
            ecrire("Clé : " + ("présente" if etat.cle == "presente" else etat.cle)
                   + f" (coffre de Windows, sinon dossier {etat.dossier}, fichier "
                     f"{etat.nom_fichier}).")
        ecrire("Essai prévu : 1 question sans aucune donnée (« réponds par le mot OK »)"
               + (", puis la lecture d'une fausse ordonnance au nom « PATIENT FICTIF », "
                  "fabriquée sur place" if image else "") + ".")
        if not reel:
            ecrire("Rien n'a été envoyé. Ajoutez --reel pour faire l'essai (quelques centimes).")
            return
        if getattr(settings, "ASSISTANT_CLIENT_REEL_INTERDIT", False):
            raise CommandError("Essai réel interdit par les réglages (tests).")
        try:
            client = services.client_payant(parametres)
        except ErreurIA as exc:
            raise CommandError(str(exc)) from None
        essais = [("question OK", requete_ok())]
        if image:
            essais.append(("image fictive", requete_image()))
        for nom, requete in essais:
            try:
                reponse = client.completer(requete)
            except ErreurIA as exc:
                services.noter_consommation(None, exc, False, competence=COMPETENCE_ESSAI)
                tracer("ia_essai_payant", essai=nom, resultat="echec",
                       erreur=type(exc).__name__)
                raise CommandError(f"Essai « {nom} » : {exc}") from None
            services.noter_consommation(None, reponse, True, competence=COMPETENCE_ESSAI)
            tracer("ia_essai_payant", essai=nom, resultat="ok", duree_ms=reponse.duree_ms,
                   jetons_entree=reponse.jetons_entree, jetons_sortie=reponse.jetons_sortie)
            ecrire(f"Essai « {nom} » : réussi en {reponse.duree_ms / 1000:.1f} s".replace(".", ",")
                   + f" ; jetons lus : {reponse.jetons_entree}, jetons écrits : "
                     f"{reponse.jetons_sortie} ; modèle : {reponse.modele}.")
            ecrire(f"  Réponse vérifiée : {reponse.donnees}")
        ecrire("Essai terminé. Le coût apparaît sur l'écran Assistant (total du mois).")
