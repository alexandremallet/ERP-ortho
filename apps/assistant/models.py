"""Modèles de l'assistant : réglages, file des demandes, propositions.

L'assistant PROPOSE, l'utilisateur VÉRIFIE : rien ici ne modifie une donnée métier.
Une proposition n'est appliquée que par l'acceptation de l'utilisateur (voir
`apps.assistant.services.accepter`). On archive, on ne supprime jamais.
"""
import re
from datetime import date

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from apps.socle import horloge
from connecteurs.ia import AdresseIARefusee, verifier_adresse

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


class SansSuppressionQuerySet(models.QuerySet):
    def delete(self):
        raise ValidationError(MESSAGE_SANS_SUPPRESSION)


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
    conservation_jours = models.PositiveIntegerField(
        "Durée de conservation des textes lus par l'assistant (jours)", default=30,
        validators=[MinValueValidator(1), MaxValueValidator(3650)],
        help_text="Passé ce délai, le logiciel efface les textes collés et les réponses "
                  "brutes de l'assistant ; vos décisions (accepté, corrigé, ignoré) restent.",
    )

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
