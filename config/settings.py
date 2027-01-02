"""Réglages de l'application locale (brief §3, §10, §11).

Les données (base SQLite, documents, clé de session) vivent HORS du dépôt, dans
ORTHO_DATA_DIR (par défaut %LOCALAPPDATA%\\OrthoGestion). Rien de ce dossier
n'est versionné ni lu par les tests, qui utilisent un dossier temporaire
(voir config/settings_test.py).
"""
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# --- Dossier des données, hors dépôt -------------------------------------
DATA_DIR = Path(
    os.environ.get("ORTHO_DATA_DIR")
    or Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "OrthoGestion"
)
DATA_DIR.mkdir(parents=True, exist_ok=True)
DOCUMENTS_DIR = DATA_DIR / "documents"
JOURNAUX_DIR = DATA_DIR / "journaux"


def _cle_de_session() -> str:
    """Clé Django générée au premier lancement et gardée dans le dossier des données.

    # DÉCISION PROVISOIRE : fichier dans DATA_DIR (hors dépôt). À déplacer dans le
    # gestionnaire d'identifiants de Windows avec les autres secrets (brief §10).
    """
    fichier = DATA_DIR / "cle_session.txt"
    if not fichier.exists():
        fichier.write_text(secrets.token_urlsafe(64), encoding="utf-8")
    return fichier.read_text(encoding="utf-8").strip()


SECRET_KEY = _cle_de_session()
DEBUG = os.environ.get("ORTHO_DEBUG") == "1"

# Le serveur n'écoute que sur la boucle locale (brief §10).
ADRESSE_ECOUTE = "127.0.0.1"
PORT_ECOUTE = int(os.environ.get("ORTHO_PORT", "8765"))
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.socle",
    "apps.sauvegarde",
    "apps.documents",
    "apps.referentiels",
    "apps.actes",
    "apps.facturation",
    "apps.paiements",
    "apps.relances",
    "apps.assistant",
    "apps.ordonnances",
    "apps.bilans",
    "apps.soins2000",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Trace durable des erreurs non prévues (décision D78) : tôt, pour voir les 500 de tout
    # ce qui suit.
    "apps.socle.middleware.IncidentsMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.socle.middleware.VerrouillageMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.socle.context_processors.socle",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "ortho.sqlite3",
        "OPTIONS": {
            "transaction_mode": "IMMEDIATE",
            "init_command": "PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;",
        },
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
     "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

LOGIN_URL = "socle:connexion"
# Refonte D141 : on arrive sur la hiérarchie Établissements › Patient › Acte.
LOGIN_REDIRECT_URL = "referentiels:etablissements"
LOGOUT_REDIRECT_URL = "socle:connexion"

# Connexion par mot de passe : décidée dans les paramètres du cabinet (désactivée par défaut,
# décision de l'utilisateur du 13/11/2026). Ce réglage la force quoi qu'il arrive (tests).
FORCER_MOT_DE_PASSE = os.environ.get("ORTHO_FORCER_MOT_DE_PASSE") == "1"

# Verrouillage après inactivité (brief §10). Valeur de repli ; le délai effectif
# est un paramètre du cabinet, modifiable dans l'application.
VERROUILLAGE_INACTIVITE_MINUTES = 15
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Strict"

LANGUAGE_CODE = "fr-fr"
TIME_ZONE = "Europe/Paris"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = DATA_DIR / "static_collecte"
# Sert static/ directement, sans collectstatic préalable (application locale).
WHITENOISE_USE_FINDERS = True

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Vérification du chiffrement du disque à l'accueil (brief §10). Coupée dans les tests.
CONTROLE_DISQUE_ACTIF = True

# --- Connecteurs externes (brief §9) --------------------------------------
# Tout flux sortant passe par une interface ; la simulation est le mode par
# défaut. Le mode réel s'active service par service, jamais dans les tests.
CONNECTEURS_MODE_SIMULATION = os.environ.get("ORTHO_CONNECTEURS_REELS") != "1"

# --- Entretien périodique (brief §11 « Tâches planifiées ») ------------------
# Fonctions sans argument, idempotentes, lancées au démarrage puis à intervalle régulier
# tant que l'application tourne : rien ne tourne quand elle est fermée, tout se rattrape
# à l'ouverture. Une fonction absente ou en échec n'empêche pas les autres.
ENTRETIEN_INTERVALLE_MINUTES = 15
ENTRETIEN_FONCTIONS = [
    "apps.documents.envois.expedier_en_attente",
    "apps.facturation.services.synchroniser_envois",
    "apps.ordonnances.demandes.synchroniser_envois",
    "apps.relances.services.synchroniser_envois",
    "apps.paiements.cpam.verifier_creances_cpam",
    "apps.relances.services.ouvrir_taches_decision",
    "apps.relances.revue.ouvrir_tache_revue",
    "apps.actes.veille.ouvrir_tache_de_veille",
    # Patients dont tout est terminé et réglé (D154).
    "apps.facturation.archivage.archiver_patients_termines",
    "apps.actes.demandes.signaler_demandes_anciennes",
    "apps.referentiels.coordonnees.verifier_tout",
    "apps.assistant.services.reprendre_demandes_interrompues",
    "apps.assistant.services.alleger_demandes_anciennes",
    # Relève de la boîte de réception (D74, D75), si activée et due ; hors transaction.
    "apps.assistant.boite.relever_si_du",
    "apps.socle.journaux.consolider_journaux",
    # Nouvelle version publiée sur GitHub : téléchargée ici, installée à l'ouverture (D140).
    "apps.socle.mise_a_jour.verifier_periodiquement",
    # La sauvegarde reste la dernière (longue, hors transaction).
    "apps.sauvegarde.automatique.sauvegarder_si_due",
]

# --- Mise à jour automatique (décision D140) ---------------------------------------------
# Lit la dernière version publiée du dépôt GitHub. Sans effet sur un poste de développement
# (le logiciel n'y est pas installé). ORTHO_SANS_MISE_A_JOUR=1 la coupe.
MISE_A_JOUR_ACTIVE = os.environ.get("ORTHO_SANS_MISE_A_JOUR") != "1"
MISE_A_JOUR_DEPOT = "alexandremallet/ERP-ortho"

# --- Assistant (modèle de langage sur le réseau privé ; décision du 14/11/2026) --------
# Réglages de l'utilisateur dans l'écran « Assistant » (ParametresIA, éteint par défaut).
# ORTHO_IA_SIMULEE=1 : réponses d'exemple, aucun appel (démonstration).
ASSISTANT_SIMULE = os.environ.get("ORTHO_IA_SIMULEE") == "1"
ASSISTANT_CLIENT_REEL_INTERDIT = False
ASSISTANT_TRAVAILLEUR_AUTO = True  # démarré par `manage.py lancer`
ASSISTANT_INTERVALLE_SECONDES = 2
# Assistant injoignable : nouvel essai après 1, 5 puis 15 minutes (puis toutes les 15).
ASSISTANT_DELAIS_REPRISE_MINUTES = (1, 5, 15)
# Boîte de réception (D74, D75) : à la première relève, messages des N derniers jours ;
# ensuite, recherche depuis la veille de la dernière relève (les messages déjà enregistrés
# sont écartés par leur identifiant). L'intervalle se règle dans l'écran « Assistant ».
BOITE_PREMIERE_RELEVE_JOURS = 7
BOITE_MARGE_JOURS = 1

# --- Journaux techniques : ni nom de patient ni contenu de document -------
# Décision D78 du 15/11/2026 : « On garde des logs sans cesse, on les consolide juste tous
# les 30 jours. » Voir apps/socle/journaux.py.
# - console, et fichier JOURNAUX_DIR/technique-AAAA-MM-JJ.log (sans message d'exception) ;
# - erreurs de l'entretien et du travailleur de l'assistant : aussi un « incident » en base.
# DÉCISION PROVISOIRE : durées réglées ici (réglages techniques), pas dans les paramètres
# du cabinet.
JOURNAUX_CONSOLIDATION_JOURS = 30  # fichiers du jour regroupés par mois au-delà
JOURNAUX_RAPPORT_INCIDENTS_JOURS = 30  # rapport de problème : incidents récents
JOURNAUX_RAPPORT_JOURNAUX_JOURS = 7  # rapport de problème : journaux techniques
JOURNAUX_RAPPORT_AUDIT_ENTREES = 500  # rapport de problème : dernières actions
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "technique": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "technique"},
        "fichier": {"class": "apps.socle.journaux.FichierJournalier",
                    "dossier": str(JOURNAUX_DIR)},
        "incidents": {"class": "apps.socle.journaux.GestionnaireIncidents", "level": "ERROR"},
    },
    "loggers": {
        "ortho.entretien": {"handlers": ["incidents"]},
        "ortho.assistant.travailleur": {"handlers": ["incidents"]},
    },
    "root": {"handlers": ["console", "fichier"], "level": "INFO"},
}
