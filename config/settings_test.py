"""Réglages des tests : dossier de données temporaire, jamais la base réelle."""
import os
import tempfile

os.environ["ORTHO_DATA_DIR"] = tempfile.mkdtemp(prefix="ortho-test-")
os.environ.pop("ORTHO_CONNECTEURS_REELS", None)

from .settings import *  # noqa: E402,F401,F403

DEBUG = False
CONNECTEURS_MODE_SIMULATION = True
MISE_A_JOUR_ACTIVE = False  # aucune lecture de GitHub pendant les tests
CONTROLE_DISQUE_ACTIF = False  # pas de PowerShell pendant les tests
# Les tests gardent la connexion par mot de passe, même si le réglage du cabinet la désactive.
FORCER_MOT_DE_PASSE = True
# Assistant : réponses simulées seulement ; le client réel est impossible à obtenir
# (apps.assistant.services.client_courant) ; aucun travailleur démarré d'office.
ASSISTANT_SIMULE = True
ASSISTANT_CLIENT_REEL_INTERDIT = True
ASSISTANT_TRAVAILLEUR_AUTO = False
PASSWORD_HASHERS =["django.contrib.auth.hashers.MD5PasswordHasher"]  # tests rapides
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
