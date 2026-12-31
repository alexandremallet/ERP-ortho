"""Modèles de l'assistant : réglages, file des demandes, propositions.

L'assistant PROPOSE, l'utilisateur VÉRIFIE : rien ici ne modifie une donnée métier.
Une proposition n'est appliquée que par l'acceptation de l'utilisateur (voir
`apps.assistant.services.accepter`). On archive, on ne supprime jamais.
"""
import re
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q

from apps.socle import horloge
from connecteurs.ia import AdresseIARefusee, verifier_adresse
from connecteurs.ia_claude import MODELE_PAYANT_DEFAUT

MESSAGE_SANS_SUPPRESSION = "On archive, on ne supprime jamais."

# Correction d'une valeur proposée avant acceptation (voir Proposition.type_correction).
CORRECTION_TEXTE = "texte"
CORRECTION_TEXTE_LONG = "texte_long"
CORRECTION_DATE = "date"
CORRECTION_OUI_NON = "oui_non"
CORRECTION_COMPOSEE = "composee"
CORRECTION_CHOIX = "choix"  # valeur {"choix": [[code, libellé], …]} : un bouton par réponse
LONGUEUR_TEXTE_COURT = 80
RE_DATE_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _libelle_heure(heure: int) -> str:
    return f"{heure} h (minuit)" if heure in (0, 24) else f"{heure} h"


HEURES_DEBUT = [(h, _libelle_heure(h)) for h in range(0, 24)]
HEURES_FIN = [(h, _libelle_heure(h)) for h in range(1, 25)]


class SansSuppressionQuerySet(models.QuerySet):
    def delete(self):
        raise ValidationError(MESSAGE_SANS_SUPPRESSION)


class Fournisseur(models.TextChoices):
    """Qui lit pour l'assistant (décision D108 du 22/11/2026)."""

    MAISON = "maison", "Modèle de la maison"
    PAYANT = "payant", "Modèle payant (Claude)"
    REPLI = "maison_puis_payant", ("Maison d'abord, payant si l'ordinateur de la maison ne "
                                   "répond plus")


FOURNISSEURS_PAYANTS = (Fournisseur.PAYANT, Fournisseur.REPLI)


class ParametresIA(models.Model):
    """Réglages de l'assistant : une seule ligne (pk = 1). Éteint par défaut."""

    PK_UNIQUE = 1

    active = models.BooleanField(
        "Assistant allumé", default=False,
        help_text="Éteint, l'assistant ne lit rien et ne propose rien.",
    )
    url = models.CharField(
        "Adresse de l'ordinateur de l'assistant", max_length=200, blank=True,
        help_text="Exemple : http://192.168.1.134:1234",
    )
    modele = models.CharField("Modèle", max_length=200, blank=True)
    modele_images = models.CharField(
        "Modèle pour les images", max_length=200, blank=True,
        help_text="Laisser vide pour utiliser le même modèle.",
    )
    # Mesuré sur le serveur de l'utilisateur : 0,15 s par jeton d'entrée, 0,5 s par jeton
    # de sortie ; une lecture d'image prend de 1 à 5 minutes. D'où 10 minutes par défaut.
    delai_secondes = models.PositiveIntegerField(
        "Temps d'attente maximal d'une réponse (secondes)", default=600,
        validators=[MinValueValidator(5), MaxValueValidator(1800)],
        help_text="L'assistant est lent : une lecture d'image peut prendre plusieurs minutes.",
    )
    raisonnement = models.BooleanField(
        "Laisser l'assistant réfléchir avant de répondre", default=False,
        help_text="Réponses parfois plus justes, mais bien plus lentes (jusqu'à une minute).",
    )
    essais_max = models.PositiveSmallIntegerField(
        "Nombre d'essais avant d'abandonner une demande", default=3,
        validators=[MinValueValidator(1), MaxValueValidator(10)],
        help_text="Si l'assistant répond de travers. Quand il est injoignable, il réessaie "
                  "sans limite.",
    )
    # Décision D78 du 15/11/2026 : « On garde des logs sans cesse, on les consolide juste
    # tous les 30 jours. » Rien n'est effacé : passé ce délai, ce que l'assistant a lu est
    # rangé dans les archives du journal (services.alleger_demandes_anciennes).
    conservation_jours = models.PositiveIntegerField(
        "Ranger dans les archives au bout de (jours)", default=30,
        validators=[MinValueValidator(1), MaxValueValidator(3650)],
        help_text="Au bout de 30 jours, ce que l'assistant a lu est rangé dans les archives "
                  "du journal ; rien n'est effacé.",
    )

    # Heures de travail (décision D76 du 15/11/2026, complétée par D121 du 22/11/2026 :
    # « de 18H a 20H le modele peut tourner à fond sans perturber personne, de 23H a 6H
    # aussi si besoin »). Deux plages, la seconde facultative et pouvant passer minuit.
    # Hors de ces heures, l'assistant n'essaie pas de joindre l'ordinateur de la maison :
    # les demandes attendent, sans alerte (voir apps.assistant.plage).
    heure_debut = models.PositiveSmallIntegerField(
        "L'assistant travaille de", default=18, choices=HEURES_DEBUT,
        help_text="Début de la première plage : l'ordinateur de la maison peut travailler.",
    )
    heure_fin = models.PositiveSmallIntegerField(
        "à", default=20, choices=HEURES_FIN,
        help_text="Fin de la première plage. Même heure de début et de fin : à toute heure.",
    )
    heure_debut_2 = models.PositiveSmallIntegerField(
        "et aussi de (facultatif)", default=23, null=True, blank=True, choices=HEURES_DEBUT,
        help_text="Seconde plage, par exemple la nuit. Choisir « aucune » pour n'en garder "
                  "qu'une.",
    )
    heure_fin_2 = models.PositiveSmallIntegerField(
        "à", default=6, null=True, blank=True, choices=HEURES_FIN,
        help_text="Fin de la seconde plage ; elle peut passer minuit (de 23 h à 6 h).",
    )
    a_toute_heure = models.BooleanField(
        "Travailler à toute heure", default=False,
        help_text="À cocher si l'ordinateur de l'assistant reste allumé jour et nuit : les "
                  "heures ci-dessus ne comptent plus.",
    )
    # État de la connexion, tenu par le logiciel : premier échec de la plage en cours, et
    # prochain essai discret (aucun autre essai avant, sauf geste de l'utilisateur).
    injoignable_depuis = models.DateTimeField(null=True, blank=True, editable=False)
    reprise_le = models.DateTimeField(null=True, blank=True, editable=False)

    # Décision D74 du 15/11/2026 : les boutons où l'on appelle l'assistant soi-même peuvent
    # être cachés. Décision D122 du 22/11/2026 (« Montre-les voir ») : affichés par défaut ;
    # l'interrupteur reste pour les recacher. Ce que l'assistant fait seul (boîte mail,
    # ordonnance importée, relevé bancaire) n'en dépend pas.
    aides_a_la_demande = models.BooleanField(
        "Afficher aussi les aides à la demande (coller un e-mail, photo de l'agenda, "
        "reformuler…)", default=True,
        help_text="Coché : des boutons « Demander à l'assistant » apparaissent dans certains "
                  "écrans. Décoché : ils sont cachés, l'assistant travaille seul sur ce qui "
                  "arrive.",
    )

    # Relève de la boîte de réception (décisions D74 et D75 du 15/11/2026).
    releve_active = models.BooleanField(
        "Relever la boîte de réception", default=False,
        help_text="Le logiciel regarde régulièrement la boîte mail du cabinet (sans rien "
                  "effacer ni marquer comme lu) et dépose les demandes reçues sur l'accueil.",
    )
    releve_intervalle_minutes = models.PositiveIntegerField(
        "Relever toutes les (minutes)", default=120,
        validators=[MinValueValidator(15), MaxValueValidator(1440)],
        help_text="120 minutes = toutes les 2 heures, tant que le logiciel est ouvert.",
    )
    derniere_releve_le = models.DateTimeField("dernière relève réussie", null=True, blank=True,
                                              editable=False)
    releve_message = models.CharField("état de la dernière relève", max_length=300,
                                      blank=True, editable=False)

    # Modèle payant (décision D108 du 22/11/2026, question 28). Décision D132 du 23/11/2026
    # (question 40, réponse « b ») : « Modèle payant pour tout » est le réglage par défaut
    # (migration 0008 pour l'installation existante) ; le modèle de la maison reste au choix
    # dans Plus → Assistant. Les heures de travail ne valent que pour lui.
    fournisseur = models.CharField(
        "Qui lit pour l'assistant", max_length=20, choices=Fournisseur.choices,
        default=Fournisseur.PAYANT,
        help_text="Modèle de la maison : rien ne sort du poste. Modèle payant : ce que "
                  "l'assistant lit est envoyé à Anthropic.",
    )
    modele_payant = models.CharField(
        "Nom du modèle payant", max_length=100, default=MODELE_PAYANT_DEFAUT,
        validators=[RegexValidator(r"^[a-z0-9][a-z0-9.\-]*$",
                                   "Lettres minuscules, chiffres, points et tirets seulement "
                                   f"(exemple : {MODELE_PAYANT_DEFAUT}).")],
        help_text=f"Par défaut : {MODELE_PAYANT_DEFAUT} (rapide et bon marché).",
    )
    delai_payant_secondes = models.PositiveIntegerField(
        "Temps d'attente maximal du modèle payant (secondes)", default=120,
        validators=[MinValueValidator(5), MaxValueValidator(1800)],
        help_text="Le modèle payant répond en général en quelques secondes.",
    )
    # Prix publiés par Anthropic pour le modèle par défaut, à mettre à jour s'ils changent
    # ou si l'on choisit un autre modèle. Ils ne servent qu'à l'estimation affichée.
    prix_entree_million = models.DecimalField(
        "Prix pour un million de jetons lus (dollars)", max_digits=8, decimal_places=3,
        default=Decimal("0.100"), validators=[MinValueValidator(Decimal("0"))],
        help_text="Sert seulement à estimer le coût affiché.",
    )
    prix_sortie_million = models.DecimalField(
        "Prix pour un million de jetons écrits (dollars)", max_digits=8, decimal_places=3,
        default=Decimal("0.500"), validators=[MinValueValidator(Decimal("0"))],
        help_text="Sert seulement à estimer le coût affiché.",
    )
    # Décision D120 du 22/11/2026 : la clé du modèle payant se saisit dans le logiciel et
    # se range dans le coffre de Windows (apps.assistant.cle). La base ne garde que la DATE
    # de l'enregistrement, jamais la clé.
    cle_enregistree_le = models.DateTimeField(
        "clé du modèle payant enregistrée le", null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "réglages de l'assistant"
        verbose_name_plural = "réglages de l'assistant"

    def __str__(self) -> str:
        return "Réglages de l'assistant"

    @classmethod
    def charger(cls) -> "ParametresIA":
        objet, _ = cls.objects.get_or_create(pk=cls.PK_UNIQUE)
        return objet

    @classmethod
    def from_db(cls, db, field_names, values):
        instance = super().from_db(db, field_names, values)
        instance._url_enregistree = instance.url
        return instance

    def clean(self):
        """Contrôle de l'adresse (voir connecteurs.ia.verifier_adresse).

        Une adresse nouvelle ou modifiée est contrôlée en entier, nom résolu compris ;
        une adresse déjà enregistrée n'est pas re-résolue à chaque modification d'un
        autre réglage (la tablette peut être hors de la maison). De toute façon, chaque
        connexion refait le contrôle complet.
        """
        super().clean()
        if self.url:
            nouvelle = self.url != getattr(self, "_url_enregistree", None)
            try:
                self.url = verifier_adresse(self.url, resoudre=nouvelle)
            except AdresseIARefusee as exc:
                raise ValidationError({"url": str(exc)}) from exc

    def save(self, *args, **kwargs):
        self.pk = self.PK_UNIQUE
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Les réglages de l'assistant ne se suppriment pas.")


class StatutDemande(models.TextChoices):
    EN_ATTENTE = "en_attente", "En file d'attente"
    EN_COURS = "en_cours", "En cours"
    TERMINEE = "terminee", "Terminée"
    ECHEC = "echec", "En échec"
    ANNULEE = "annulee", "Annulée"


STATUTS_OUVERTS = (StatutDemande.EN_ATTENTE, StatutDemande.EN_COURS)


class DemandeIA(models.Model):
    """Une demande à l'assistant, dans la file traitée en arrière-plan.

    `entree` : ce dont la compétence a besoin pour retrouver ses données (identifiants,
    texte collé). Jamais d'image : elles se relisent depuis le document au traitement.
    """

    competence = models.CharField("compétence", max_length=100, db_index=True)
    objet_type = models.CharField(max_length=100, blank=True)
    objet_id = models.PositiveBigIntegerField(null=True, blank=True)
    # Une seule demande ouverte par clé (idempotence) ; vide = pas de contrôle.
    cle = models.CharField(max_length=200, blank=True, default="", db_index=True)
    entree = models.JSONField(default=dict, blank=True, encoder=DjangoJSONEncoder)
    statut = models.CharField(max_length=12, choices=StatutDemande.choices,
                              default=StatutDemande.EN_ATTENTE, db_index=True)
    resultat = models.JSONField(null=True, blank=True, encoder=DjangoJSONEncoder)
    message_erreur = models.CharField(max_length=300, blank=True)
    essais = models.PositiveSmallIntegerField(default=0)
    essais_injoignable = models.PositiveIntegerField(default=0)
    prochain_essai_le = models.DateTimeField(null=True, blank=True)
    cree_le = models.DateTimeField(default=horloge.maintenant)
    debut_le = models.DateTimeField(null=True, blank=True)
    fin_le = models.DateTimeField(null=True, blank=True)
    duree_ms = models.PositiveIntegerField(null=True, blank=True)
    jetons_entree = models.PositiveIntegerField(null=True, blank=True)
    jetons_sortie = models.PositiveIntegerField(null=True, blank=True)
    simulee = models.BooleanField(default=False)
    cree_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                 on_delete=models.PROTECT, related_name="+")
    # « Réessayer » de l'utilisateur : la demande part au prochain passage, même hors des
    # heures de travail (geste volontaire). Remis à faux quand elle est prise.
    essai_force = models.BooleanField(default=False)
    # Décision D78 : texte lu et réponse brute rangés dans les archives du journal à cette
    # date, puis retirés de la base (marqueur : jamais archivée deux fois).
    archivee_le = models.DateTimeField(null=True, blank=True)

    objects = SansSuppressionQuerySet.as_manager()

    class Meta:
        verbose_name = "demande à l'assistant"
        verbose_name_plural = "demandes à l'assistant"
        ordering = ["-cree_le", "-id"]
        indexes = [models.Index(fields=["objet_type", "objet_id"])]
        constraints = [
            models.UniqueConstraint(
                fields=["cle"],
                condition=Q(statut__in=["en_attente", "en_cours"]) & ~Q(cle=""),
                name="assistant_demande_cle_unique_si_ouverte",
            ),
        ]

    def __str__(self) -> str:
        return f"Demande {self.pk} ({self.competence})"

    @property
    def ouverte(self) -> bool:
        return self.statut in STATUTS_OUVERTS

    @property
    def libelle_competence(self) -> str:
        from .registre import competence_ou_none

        trouvee = competence_ou_none(self.competence)
        return trouvee.libelle if trouvee else self.competence

    def objet(self):
        """Objet métier visé, ou None."""
        return objet_depuis(self.objet_type, self.objet_id)

    def delete(self, *args, **kwargs):
        raise ValidationError(MESSAGE_SANS_SUPPRESSION)


class ConsommationIA(models.Model):
    """Un appel au modèle payant : nombre de jetons lus et écrits rendus par le service
    (suivi du coût, décision D108). Jamais de contenu. Un appel qui échoue après avoir été
    facturé (réponse coupée, refus…) compte aussi."""

    le = models.DateTimeField(default=horloge.maintenant, db_index=True)
    demande = models.ForeignKey(DemandeIA, on_delete=models.PROTECT, null=True, blank=True,
                                related_name="consommations")
    competence = models.CharField("compétence", max_length=100, blank=True)
    modele = models.CharField(max_length=100, blank=True)
    jetons_entree = models.PositiveIntegerField(default=0)
    jetons_sortie = models.PositiveIntegerField(default=0)
    aboutie = models.BooleanField(default=True)

    objects = SansSuppressionQuerySet.as_manager()

    class Meta:
        verbose_name = "appel au modèle payant"
        verbose_name_plural = "appels au modèle payant"
        ordering = ["-le", "-id"]

    def __str__(self) -> str:
        return f"Appel au modèle payant n°{self.pk}"

    def delete(self, *args, **kwargs):
        raise ValidationError(MESSAGE_SANS_SUPPRESSION)


class StatutProposition(models.TextChoices):
    PROPOSEE = "proposee", "Proposée"
    ACCEPTEE = "acceptee", "Acceptée"
    CORRIGEE = "corrigee", "Corrigée puis acceptée"
    IGNOREE = "ignoree", "Ignorée"
    PERIMEE = "perimee", "Périmée"


class Proposition(models.Model):
    """Une valeur proposée par l'assistant, en attente de la décision de l'utilisateur."""

    demande = models.ForeignKey(DemandeIA, on_delete=models.PROTECT,
                                related_name="propositions")
    objet_type = models.CharField(max_length=100, blank=True)
    objet_id = models.PositiveBigIntegerField(null=True, blank=True)
    champ = models.CharField(max_length=100)
    libelle = models.CharField(max_length=200)
    valeur = models.JSONField(null=True, blank=True, encoder=DjangoJSONEncoder)
    valeur_affichee = models.CharField(max_length=500, blank=True)
    explication = models.CharField(max_length=300, blank=True)
    # Information seulement : se marque « Vu » (statut « ignorée »), ne s'accepte pas.
    information = models.BooleanField(default=False)
    # Valeur finalement retenue par l'utilisateur (identique, ou corrigée).
    valeur_retenue = models.JSONField(null=True, blank=True, encoder=DjangoJSONEncoder)
    statut = models.CharField(max_length=10, choices=StatutProposition.choices,
                              default=StatutProposition.PROPOSEE, db_index=True)
    cree_le = models.DateTimeField(default=horloge.maintenant)
    decidee_le = models.DateTimeField(null=True, blank=True)
    decidee_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.PROTECT, related_name="+")

    objects = SansSuppressionQuerySet.as_manager()

    class Meta:
        verbose_name = "proposition de l'assistant"
        verbose_name_plural = "propositions de l'assistant"
        ordering = ["id"]
        indexes = [models.Index(fields=["objet_type", "objet_id", "statut"])]

    def __str__(self) -> str:
        return f"Proposition {self.pk} ({self.champ})"

    @property
    def ouverte(self) -> bool:
        return self.statut == StatutProposition.PROPOSEE

    @property
    def valeur_modifiable(self) -> str:
        """Valeur à préremplir dans le champ « corriger » (texte simple seulement)."""
        if isinstance(self.valeur, bool) or self.valeur is None:
            return ""
        if isinstance(self.valeur, (str, int, float)):
            return str(self.valeur)
        return ""

    @property
    def type_correction(self) -> str:
        """Champ proposé pour corriger la valeur avant de l'accepter :
        « composee » (liste, dictionnaire : pas de correction ici), « oui_non », « date »
        (texte AAAA-MM-JJ), « texte_long » (plus de 80 caractères ou plusieurs lignes),
        sinon « texte ». Une valeur à choisir (voir `choix`) : « choix »."""
        valeur = self.valeur
        if not self.information and self.choix:
            return CORRECTION_CHOIX
        if self.information or isinstance(valeur, (list, dict)):
            return CORRECTION_COMPOSEE
        if isinstance(valeur, bool):
            return CORRECTION_OUI_NON
        if isinstance(valeur, str):
            if RE_DATE_ISO.match(valeur):
                return CORRECTION_DATE
            if len(valeur) > LONGUEUR_TEXTE_COURT or "\n" in valeur:
                return CORRECTION_TEXTE_LONG
        return CORRECTION_TEXTE

    @property
    def choix(self) -> list[tuple[str, str]]:
        """Réponses à choisir [(code, libellé)] quand la valeur est
        {"choix": [[code, libellé], …]} (rien n'est pré-coché) ; [] sinon."""
        valeur = self.valeur
        if not isinstance(valeur, dict) or not isinstance(valeur.get("choix"), list):
            return []
        reponses = []
        for element in valeur["choix"]:
            if (isinstance(element, (list, tuple)) and len(element) == 2
                    and all(isinstance(x, str) and x for x in element)):
                reponses.append((element[0], element[1]))
        return reponses

    @property
    def a_relire(self) -> bool:
        """Proposition qui se relit sur un écran propre (fiche lue par l'assistant…) : ni
        « Accepter » générique, ni « Tout accepter » (voir `registre.Competence.relecture`)."""
        from .registre import est_a_relire

        return est_a_relire(self.demande.competence)

    @property
    def url_relecture(self) -> str:
        """Adresse de l'écran de relecture (adresse de l'application seulement), ou « »."""
        from .registre import competence_ou_none

        trouvee = competence_ou_none(self.demande.competence)
        if trouvee is None or trouvee.relecture is None:
            return ""
        try:
            url = trouvee.relecture(self)
        except Exception:  # jamais un écran cassé par une compétence
            return ""
        if not isinstance(url, str) or not url.startswith("/") or url.startswith("//") \
                or "\\" in url:
            return ""
        return url

    @property
    def date_proposee(self):
        """La valeur proposée en date (affichage jj/mm/aaaa), ou None."""
        if self.type_correction != CORRECTION_DATE:
            return None
        try:
            return date.fromisoformat(self.valeur)
        except ValueError:
            return None

    def objet(self):
        return objet_depuis(self.objet_type, self.objet_id)

    def delete(self, *args, **kwargs):
        raise ValidationError(MESSAGE_SANS_SUPPRESSION)


# --- Boîte de réception (décisions D74 et D75 du 15/11/2026) --------------------------------


class GenreMessage(models.TextChoices):
    NOTAIRE = "notaire", "Réponse d'un notaire"
    VOCAL = "vocal", "Message vocal"
    ORDONNANCE = "ordonnance", "E-mail avec pièce jointe"
    CONNU = "connu", "E-mail d'un correspondant connu"
    ORDINAIRE = "ordinaire", "E-mail"


class EtatMessage(models.TextChoices):
    RECU = "recu", "Reçu"
    A_ECOUTER = "a_ecouter", "Message vocal à écouter"
    EN_LECTURE = "en_lecture", "En attente de lecture"
    LIEU_A_CHOISIR = "lieu_a_choisir", "Établissement à choisir"
    TRAITE = "traite", "Traité"
    A_TRIER = "a_trier", "À trier"
    A_REPRENDRE = "a_reprendre", "À reprendre"


ETATS_A_TRAITER = (EtatMessage.A_ECOUTER, EtatMessage.EN_LECTURE, EtatMessage.LIEU_A_CHOISIR,
                   EtatMessage.A_REPRENDRE)


class MessageRecu(models.Model):
    """Un message relevé dans la boîte de réception, enregistré une seule fois
    (``identifiant`` unique). Le texte reste dans la base locale ; il ne va ni au journal
    d'audit ni aux journaux techniques. On archive, on ne supprime jamais."""

    identifiant = models.CharField(max_length=255, unique=True)
    expediteur_nom = models.CharField("expéditeur", max_length=200, blank=True)
    expediteur_adresse = models.CharField("adresse de l'expéditeur", max_length=254,
                                          blank=True, db_index=True)
    objet = models.CharField(max_length=300, blank=True)
    recu_le = models.DateTimeField("reçu le", db_index=True)
    releve_le = models.DateTimeField("relevé le", default=horloge.maintenant)
    texte = models.TextField(blank=True)
    genre = models.CharField(max_length=12, choices=GenreMessage.choices,
                             default=GenreMessage.ORDINAIRE)
    etat = models.CharField(max_length=16, choices=EtatMessage.choices,
                            default=EtatMessage.RECU, db_index=True)
    resume = models.CharField("ce qui en a été fait", max_length=300, blank=True)
    erreur = models.CharField(max_length=200, blank=True)
    # Message vocal : texte transcrit par le moteur, ou tapé par l'utilisateur.
    transcription = models.TextField(blank=True)
    transcription_tapee = models.BooleanField(default=False)
    # Ce que l'assistant a lu (après les garde-fous), gardé pour créer les demandes une
    # fois l'établissement choisi.
    lecture = models.JSONField(null=True, blank=True, encoder=DjangoJSONEncoder)
    demande_ia = models.ForeignKey(DemandeIA, on_delete=models.PROTECT, null=True, blank=True,
                                   related_name="+")
    lieu = models.ForeignKey("referentiels.Lieu", on_delete=models.PROTECT, null=True,
                             blank=True, related_name="+")
    lieu_cree = models.BooleanField(default=False)
    telephone = models.CharField("numéro à rappeler", max_length=30, blank=True)
    nombre_bilans = models.PositiveSmallIntegerField(null=True, blank=True)
    # Renseignements trouvés sur l'établissement : proposés, jamais écrits d'office.
    renseignements = models.JSONField(default=dict, blank=True, encoder=DjangoJSONEncoder)
    pieces_ecartees = models.JSONField(default=list, blank=True)
    vu_le = models.DateTimeField("marqué comme vu le", null=True, blank=True)

    objects = SansSuppressionQuerySet.as_manager()

    class Meta:
        verbose_name = "message reçu"
        verbose_name_plural = "messages reçus"
        ordering = ["-recu_le", "-id"]

    def __str__(self) -> str:
        # Jamais l'expéditeur ni l'objet : peut apparaître dans un journal.
        return f"Message reçu n°{self.pk}"

    @property
    def est_vocal(self) -> bool:
        return self.genre == GenreMessage.VOCAL

    @property
    def texte_a_lire(self) -> str:
        """Ce que l'assistant lit : l'objet, puis le texte (ou la transcription)."""
        corps = self.transcription if self.est_vocal else self.texte
        morceaux = [f"Objet : {self.objet}" if self.objet else "", corps or ""]
        return "\n".join(m for m in morceaux if m).strip()

    def delete(self, *args, **kwargs):
        raise ValidationError(MESSAGE_SANS_SUPPRESSION)


class GenrePiece(models.TextChoices):
    AUDIO = "audio", "Message vocal"
    IMAGE = "image", "Image"
    PDF = "pdf", "PDF"
    AUTRE = "autre", "Autre fichier"


class EtatPiece(models.TextChoices):
    A_CLASSER = "a_classer", "À classer"
    CLASSEE = "classee", "Classée"
    IGNOREE = "ignoree", "Pas une ordonnance"


class PieceRecue(models.Model):
    """Pièce jointe d'un message, rangée dans le dossier des données (``Document``)."""

    message = models.ForeignKey(MessageRecu, on_delete=models.PROTECT, related_name="pieces")
    nom = models.CharField(max_length=150)
    type_mime = models.CharField(max_length=100)
    genre = models.CharField(max_length=8, choices=GenrePiece.choices,
                             default=GenrePiece.AUTRE)
    taille = models.PositiveIntegerField(default=0)
    document = models.ForeignKey("documents.Document", on_delete=models.PROTECT,
                                 related_name="+")
    etat = models.CharField(max_length=10, choices=EtatPiece.choices,
                            default=EtatPiece.CLASSEE)
    # Ordonnance créée depuis cette pièce (identifiant ; pas de clé étrangère pour ne pas
    # lier les migrations de l'assistant à celles des ordonnances).
    ordonnance_pk = models.PositiveBigIntegerField(null=True, blank=True)

    objects = SansSuppressionQuerySet.as_manager()

    class Meta:
        verbose_name = "pièce jointe reçue"
        verbose_name_plural = "pièces jointes reçues"
        ordering = ["message", "id"]

    def __str__(self) -> str:
        return f"Pièce reçue n°{self.pk}"

    @property
    def lisible_dans_la_page(self) -> bool:
        return self.genre in (GenrePiece.AUDIO, GenrePiece.IMAGE, GenrePiece.PDF)

    def delete(self, *args, **kwargs):
        raise ValidationError(MESSAGE_SANS_SUPPRESSION)


class DemandeRecue(models.Model):
    """Lien entre un message reçu et une demande de bilan créée (ou retrouvée) d'après lui.
    Rangé ici plutôt qu'un champ de ``actes.Demande`` : la demande reste inchangée.
    ``demande_pk`` : identifiant de la demande (pas de clé étrangère pour ne pas lier les
    migrations de l'assistant à celles des actes)."""

    message = models.ForeignKey(MessageRecu, on_delete=models.PROTECT,
                                related_name="demandes_recues")
    demande_pk = models.PositiveBigIntegerField(db_index=True)
    rang = models.PositiveSmallIntegerField(default=1)
    # Demande déjà ouverte pour ce patient : retrouvée, pas créée en double.
    existante = models.BooleanField(default=False)
    cree_le = models.DateTimeField(default=horloge.maintenant)

    objects = SansSuppressionQuerySet.as_manager()

    class Meta:
        verbose_name = "demande de bilan reçue"
        verbose_name_plural = "demandes de bilan reçues"
        ordering = ["message", "rang", "id"]
        constraints = [models.UniqueConstraint(fields=["message", "demande_pk"],
                                               name="assistant_demande_recue_unique")]

    def __str__(self) -> str:
        return f"Demande n°{self.demande_pk} (message n°{self.message_id})"

    def delete(self, *args, **kwargs):
        raise ValidationError(MESSAGE_SANS_SUPPRESSION)


def objet_depuis(objet_type: str, objet_id):
    """Objet métier désigné par son label (« app.modele ») et son identifiant, ou None."""
    from django.apps import apps

    if not objet_type or objet_id is None:
        return None
    try:
        modele = apps.get_model(objet_type)
    except (LookupError, ValueError):
        return None
    return modele._default_manager.filter(pk=objet_id).first()
