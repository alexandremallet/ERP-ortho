"""Ordonnances et demandes aux médecins (brief §6.3, §6.11 « Tâche d'appel », §7
« Contrôle des ordonnances », §8 « Ordonnance » et « DemandeMedecin », annexe G).

Les modèles stockent des faits et des résultats ; toutes les règles vivent dans
``regles.ordonnances`` et ``regles.demandes_medecin``. L'orchestration est dans
``services.py`` (ordonnances) et ``demandes.py`` (courriers).

Règles sans exception (brief §1) :
- une ordonnance scannée ne se modifie jamais : ``document`` est le fichier d'origine,
  rangé tel quel avec son empreinte ; toute image redressée est un AUTRE document
  (``document_export``) ;
- aucun texte de courrier n'est construit ici : les formules sont des paramètres passés
  à ``regles.demandes_medecin.composer_courrier`` ;
- rien ne se supprime.
"""
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from apps.actes.models import SansSuppression
from regles import demandes_medecin as regles_demandes
from regles import ordonnances as regles_ordonnances
from regles.ordonnances import NonConformite

# --- Paramètres ------------------------------------------------------------------------

# Valeurs par défaut des formules : modèle d'exemple calqué sur l'annexe G du brief
# (repris de tests/regles/conftest.py). Ce sont des paramètres modifiables, pas des
# constantes ; les textes définitifs partiront des messages actuels (brief §14).
DEFAUTS_COURRIER = {
    "objet": "Bilans orthophoniques : demande d'ordonnances et de précisions",
    "objet_adeli_seul": "Demande de votre numéro ADELI",
    "appel": "Docteur,",
    "introduction_actes_realises": (
        "À la demande de {etablissement}, j'ai réalisé les bilans orthophoniques "
        "ci-dessous. Ces actes ont déjà été effectués, dans l'intérêt immédiat et "
        "unique de chaque patient."
    ),
    "phrase_regularisation": (
        "Pour qu'ils puissent être pris en charge, pourriez-vous établir pour chaque "
        "patient concerné une ordonnance de régularisation, datée du jour où vous la "
        "rédigez ?"
    ),
    "introduction_actes_a_venir": (
        "À la demande de {etablissement}, je vais réaliser dans les prochains jours les "
        "bilans orthophoniques ci-dessous."
    ),
    # Décision D114 (22/11/2026) : bilan pas encore fait, on demande aussi « une
    # ordonnance de régularisation » ; aucune date n'y est imposée (aucune variable).
    "phrase_nouvelle_ordonnance": (
        "Pour qu'ils puissent être pris en charge, pourriez-vous établir pour chaque "
        "patient concerné une ordonnance de régularisation ?"
    ),
    "gabarit_identite": "{patient}, né(e) le {date_naissance}",
    "gabarit_identite_sans_naissance": "{patient}",
    "gabarit_acte_realise": "bilan réalisé le {date_acte}",
    "gabarit_acte_a_venir": "bilan à réaliser",
    "gabarit_ordonnance_initiale": "ordonnance du {date_ordonnance}",
    "gabarit_sans_ordonnance": "sans ordonnance",
    "gabarit_defauts": "Constaté : {defauts}.",
    "gabarit_corrections": "À porter sur l'ordonnance : {corrections}.",
    "question_ald": "Question : ce soin est-il en rapport avec une ALD ?",
    "demande_adeli": "Pourriez-vous aussi me communiquer votre numéro ADELI ?",
    "demande_adeli_seule": "Pourriez-vous me communiquer votre numéro ADELI ?",
    "gabarit_reponse": "Vous pouvez me répondre par {canal}, en rappelant les noms des patients.",
    "remerciements": "Avec mes remerciements,",
    "gabarit_signature": "{signature}",
    "gabarit_les_deux": "{libelle_ngap} : {intitule}",
    "correction_signature": "votre signature",
    "correction_date": "la date de rédaction",
    "correction_prescripteur": "votre identification (nom, RPPS ou ADELI)",
    "correction_patient": "l'identité du patient",
    "correction_libelle": "l'intitulé {intitule}",
    "correction_a_domicile": "la mention « à domicile »",
}

# Champ de paramètre → non-conformité dont il porte la correction demandée.
CHAMPS_CORRECTIONS = (
    ("correction_signature", NonConformite.SIGNATURE_ABSENTE),
    ("correction_date", NonConformite.DATE_ABSENTE),
    ("correction_prescripteur", NonConformite.PRESCRIPTEUR_NON_IDENTIFIE),
    ("correction_patient", NonConformite.PATIENT_NON_IDENTIFIE),
    ("correction_libelle", NonConformite.LIBELLE_ABSENT_OU_INEXACT),
    ("correction_a_domicile", NonConformite.MENTION_A_DOMICILE_ABSENTE),
)

# Formules du ModeleCourrier stockées telles quelles (même nom de champ).
CHAMPS_FORMULES = (
    "objet", "objet_adeli_seul", "appel", "introduction_actes_realises",
    "phrase_regularisation", "introduction_actes_a_venir", "phrase_nouvelle_ordonnance",
    "gabarit_identite", "gabarit_identite_sans_naissance", "gabarit_acte_realise",
    "gabarit_acte_a_venir", "gabarit_ordonnance_initiale", "gabarit_sans_ordonnance",
    "gabarit_defauts", "gabarit_corrections", "question_ald", "demande_adeli",
    "demande_adeli_seule", "gabarit_reponse", "remerciements", "gabarit_signature",
    "gabarit_les_deux",
)

# Introductions du courrier pour des bilans faits chez le patient (lieu « domicile ») :
# personne ne les a demandés « à la demande de » quelqu'un. Les règles pures exigent le
# champ {etablissement} dans l'introduction : il reçoit ``designation_domicile``.
# Décision D89 : bilan déjà fait, « J'ai réalisé à domicile les bilans orthophoniques
# ci-dessous… » (inchangé) ; bilan pas encore fait, « Je vais réaliser à domicile dans
# les prochains jours les bilans orthophoniques ci-dessous… ».
DEFAUTS_COURRIER_DOMICILE = {
    "introduction_domicile_realises": (
        "J'ai réalisé {etablissement} les bilans orthophoniques ci-dessous. Ces actes ont "
        "déjà été effectués, dans l'intérêt immédiat et unique de chaque patient."
    ),
    "introduction_domicile_a_venir": (
        "Je vais réaliser {etablissement} dans les prochains jours les bilans "
        "orthophoniques ci-dessous."
    ),
    "designation_domicile": "à domicile",
}
# Ancienne valeur par défaut (avant D89) : une base restée sur elle passe à la nouvelle
# (migration 0004) ; un texte modifié par l'utilisateur est gardé.
ANCIENNE_INTRODUCTION_DOMICILE_A_VENIR = (
    "Je dois réaliser {etablissement} les bilans orthophoniques ci-dessous."
)
# Ancienne demande par défaut pour un bilan pas encore fait (avant D114) : une base
# restée sur elle passe à la nouvelle (migration 0005) ; un texte modifié est gardé.
ANCIENNE_PHRASE_NOUVELLE_ORDONNANCE = (
    "Pour qu'ils puissent être pris en charge, pourriez-vous établir pour chaque "
    "patient concerné une nouvelle ordonnance ?"
)

# Moyens de contact d'un médecin (décision D22) : les quatre valeurs acceptées, dans
# l'ordre par défaut — e-mail, Apicrypt, MSSanté, puis courrier.
CANAUX_ORDRE_POSSIBLES = (
    regles_demandes.CanalMedecin.EMAIL.value,
    regles_demandes.CanalMedecin.APICRYPT.value,
    regles_demandes.CanalMedecin.MSSANTE.value,
    regles_demandes.CanalMedecin.COURRIER.value,
)
# Ancien ordre par défaut (avant D22) : une base restée sur lui passe au nouveau.
ANCIEN_ORDRE_CANAUX = ["apicrypt", "email"]

LIBELLES_CANAUX = {
    "email": "E-mail",
    "apicrypt": "Apicrypt",
    "mssante": "MSSanté",
    "courrier": "Courrier postal",
}


def _ordre_canaux_defaut():
    return list(CANAUX_ORDRE_POSSIBLES)


class ModeLibelle(models.TextChoices):
    """Mêmes valeurs que ``regles.demandes_medecin.ModeLibelle``."""

    INTITULE_ACTE = "intitule_acte", "Intitulé de l'acte"
    LIBELLE_NGAP = "libelle_ngap", "Libellé NGAP"
    LES_DEUX = "les_deux", "Les deux"


def _texte(nom, verbose, longueur=None):
    defaut = DEFAUTS_COURRIER[nom]
    if longueur is None:
        return models.TextField(verbose, default=defaut)
    return models.CharField(verbose, max_length=longueur, default=defaut)


class ParametresOrdonnances(SansSuppression):
    """Paramètres du contrôle des ordonnances et des demandes aux médecins (pk = 1)."""

    PK_UNIQUE = 1

    # --- Contrôle (brief §7 règle 2, §14) : DÉCISIONS PROVISOIRES, questions ouvertes.
    ordonnance_du_jour_acceptee = models.BooleanField(
        "une ordonnance datée du jour de l'acte le couvre", default=True,
    )  # DÉCISION PROVISOIRE : à confirmer avec la CPAM (§7 règle 2, §14)
    # Décision D20 : une ordonnance corrigée datée après le bilan est acceptée. Décoché, le
    # mécanisme « en attente de la décision de la CPAM » reprend (§6.3, §14).
    regularisation_posterieure_acceptee = models.BooleanField(
        "accepter une ordonnance datée après le bilan", default=True,
    )
    ald_inconnue_suit_ordonnance = models.BooleanField(
        "ALD inconnue sur la fiche : reprendre ce que dit l'ordonnance", default=False,
    )  # DÉCISION PROVISOIRE : la question est posée au médecin (§14)

    # --- Délais d'attente du médecin (§6.3 Suivi, §14) : DÉCISION PROVISOIRE.
    relance_jours = models.PositiveSmallIntegerField(
        "relance du médecin (jours après l'envoi)", default=10,
    )
    bascule_jours = models.PositiveSmallIntegerField(
        "proposition de facture totale (jours après l'envoi)", default=30,
    )

    # --- Canaux (§6.3 Envoi, décision D22).
    ordre_canaux = models.JSONField(
        "ordre des moyens de contact par défaut", default=_ordre_canaux_defaut,
        help_text="Liste parmi « email », « apicrypt », « mssante » et « courrier », dans "
                  "l'ordre d'essai. Chaque fiche médecin peut avoir son propre ordre.",
    )
    libelle_canal_apicrypt = models.CharField(
        "nom du canal Apicrypt dans le courrier", max_length=60, default="Apicrypt",
    )
    libelle_canal_email = models.CharField(
        "nom du canal e-mail dans le courrier", max_length=60, default="e-mail",
    )
    libelle_canal_mssante = models.CharField(
        "nom du canal MSSanté dans le courrier", max_length=60, default="messagerie MSSanté",
    )
    libelle_canal_courrier = models.CharField(
        "nom du canal courrier dans le courrier", max_length=60, default="courrier",
    )
    prefixe_objet_relance = models.CharField(
        "préfixe de l'objet d'une relance", max_length=60, default="Relance :",
    )

    # --- Libellé demandé (§6.3 « Libellé paramétrable », §14).
    mode_libelle = models.CharField(
        "libellé demandé au médecin", max_length=20, choices=ModeLibelle.choices,
        default=ModeLibelle.INTITULE_ACTE,
    )  # DÉCISION PROVISOIRE : libellé à valider avec la CPAM (§14)
    libelle_ngap = models.CharField(
        "libellé NGAP", max_length=200,
        default="Bilan orthophonique avec rééducation si nécessaire",
    )

    # --- Formules du courrier (annexe G).
    objet = _texte("objet", "objet du courrier", 200)
    objet_adeli_seul = _texte("objet_adeli_seul", "objet d'une demande d'ADELI seule", 200)
    appel = _texte("appel", "formule d'appel", 100)
    introduction_actes_realises = _texte(
        "introduction_actes_realises", "introduction, actes réalisés ({etablissement})")
    phrase_regularisation = _texte(
        "phrase_regularisation", "demande d'ordonnance de régularisation (aucune variable)")
    introduction_actes_a_venir = _texte(
        "introduction_actes_a_venir", "introduction, actes à venir ({etablissement})")
    phrase_nouvelle_ordonnance = _texte(
        "phrase_nouvelle_ordonnance", "demande d'ordonnance, bilans à venir (aucune variable)")
    gabarit_identite = _texte(
        "gabarit_identite", "identité ({patient}, {date_naissance})", 200)
    gabarit_identite_sans_naissance = _texte(
        "gabarit_identite_sans_naissance", "identité sans naissance ({patient})", 200)
    gabarit_acte_realise = _texte("gabarit_acte_realise", "acte réalisé ({date_acte})", 200)
    gabarit_acte_a_venir = _texte("gabarit_acte_a_venir", "acte à venir", 200)
    gabarit_ordonnance_initiale = _texte(
        "gabarit_ordonnance_initiale", "ordonnance initiale ({date_ordonnance})", 200)
    gabarit_sans_ordonnance = _texte("gabarit_sans_ordonnance", "sans ordonnance", 200)
    gabarit_defauts = _texte("gabarit_defauts", "défauts constatés ({defauts})", 200)
    gabarit_corrections = _texte(
        "gabarit_corrections", "corrections demandées ({corrections})", 200)
    question_ald = _texte("question_ald", "question ALD")
    demande_adeli = _texte("demande_adeli", "demande d'ADELI jointe")
    demande_adeli_seule = _texte("demande_adeli_seule", "demande d'ADELI seule")
    gabarit_reponse = _texte("gabarit_reponse", "moyen de réponse ({canal})")
    remerciements = _texte("remerciements", "remerciements", 200)
    gabarit_signature = _texte("gabarit_signature", "signature ({signature})", 200)
    gabarit_les_deux = _texte(
        "gabarit_les_deux", "les deux libellés ({libelle_ngap}, {intitule})", 200)
    correction_signature = _texte("correction_signature", "correction : signature", 200)
    correction_date = _texte("correction_date", "correction : date", 200)
    correction_prescripteur = _texte(
        "correction_prescripteur", "correction : identification du prescripteur", 200)
    correction_patient = _texte("correction_patient", "correction : identité du patient", 200)
    correction_libelle = _texte("correction_libelle", "correction : intitulé ({intitule})", 200)
    correction_a_domicile = _texte(
        "correction_a_domicile", "correction : mention « à domicile »", 200)
    introduction_domicile_realises = models.TextField(
        "introduction, bilans faits chez le patient ({etablissement})",
        default=DEFAUTS_COURRIER_DOMICILE["introduction_domicile_realises"],
    )
    introduction_domicile_a_venir = models.TextField(
        "introduction, bilans à faire chez le patient ({etablissement})",
        default=DEFAUTS_COURRIER_DOMICILE["introduction_domicile_a_venir"],
    )
    designation_domicile = models.CharField(
        "mot qui remplace {etablissement} pour un patient chez lui", max_length=100,
        default=DEFAUTS_COURRIER_DOMICILE["designation_domicile"],
    )
    # Changements de paramètres du contrôle faits par une migration de données : le
    # recontrôle des ordonnances se fait après la migration, avec le code à jour
    # (``signals._apres_migration``). Liste de [champ, ancienne, nouvelle].
    recontroles_a_faire = models.JSONField(default=list, blank=True, editable=False)
    format_date = models.CharField("format des dates citées", max_length=20, default="%d/%m/%Y")
    separateur_liste = models.CharField("séparateur de liste", max_length=10, default=", ")
    dernier_separateur = models.CharField("dernier séparateur", max_length=10, default=" et ")

    class Meta:
        verbose_name = "paramètres des ordonnances"
        verbose_name_plural = "paramètres des ordonnances"

    def __str__(self):
        return "Paramètres des ordonnances"

    @classmethod
    def charger(cls) -> "ParametresOrdonnances":
        objet, _ = cls.objects.get_or_create(pk=cls.PK_UNIQUE)
        return objet

    def save(self, *args, **kwargs):
        self.pk = self.PK_UNIQUE
        super().save(*args, **kwargs)

    # --- Vers les règles pures ---

    def vers_parametres_controle(self) -> regles_ordonnances.ParametresControle:
        return regles_ordonnances.ParametresControle(
            ordonnance_du_jour_acceptee=bool(self.ordonnance_du_jour_acceptee),
            regularisation_posterieure_acceptee=bool(self.regularisation_posterieure_acceptee),
            ald_inconnue_suit_ordonnance=bool(self.ald_inconnue_suit_ordonnance),
        )

    def vers_delais(self) -> regles_demandes.DelaisMedecin:
        return regles_demandes.DelaisMedecin(
            relance_jours=int(self.relance_jours), bascule_jours=int(self.bascule_jours)
        )

    def vers_ordre_canaux(self) -> tuple[regles_demandes.CanalMedecin, ...]:
        return tuple(regles_demandes.CanalMedecin(c) for c in self.ordre_canaux or ())

    def vers_modele_courrier(self) -> regles_demandes.ModeleCourrier:
        return regles_demandes.ModeleCourrier(
            **{nom: getattr(self, nom) for nom in CHAMPS_FORMULES},
            corrections=tuple((nc, getattr(self, champ)) for champ, nc in CHAMPS_CORRECTIONS),
            libelle_ngap=self.libelle_ngap,
            mode_libelle=regles_demandes.ModeLibelle(self.mode_libelle),
            format_date=self.format_date,
            separateur_liste=self.separateur_liste,
            dernier_separateur=self.dernier_separateur,
        )

    def vers_modele_courrier_domicile(self) -> regles_demandes.ModeleCourrier:
        """Même modèle, introductions sans « à la demande de » (patients chez eux,
        textes de la décision D89).

        Les règles pures exigent {etablissement} dans l'introduction et un nom non vide :
        ce nom est ``designation_domicile`` (« à domicile »).
        """
        import dataclasses

        return dataclasses.replace(
            self.vers_modele_courrier(),
            introduction_actes_realises=self.introduction_domicile_realises,
            introduction_actes_a_venir=self.introduction_domicile_a_venir,
        )

    def libelle_canal(self, canal: regles_demandes.CanalMedecin) -> str:
        return {
            regles_demandes.CanalMedecin.APICRYPT: self.libelle_canal_apicrypt,
            regles_demandes.CanalMedecin.EMAIL: self.libelle_canal_email,
            regles_demandes.CanalMedecin.MSSANTE: self.libelle_canal_mssante,
            regles_demandes.CanalMedecin.COURRIER: self.libelle_canal_courrier,
        }.get(canal, canal.value)

    def clean(self):
        super().clean()
        erreurs = {}
        ordre = self.ordre_canaux
        if (
            not isinstance(ordre, list)
            or not ordre
            or any(c not in CANAUX_ORDRE_POSSIBLES for c in ordre)
            or len(set(ordre)) != len(ordre)
        ):
            erreurs["ordre_canaux"] = (
                "Liste non vide, sans doublon, parmi : " + ", ".join(CANAUX_ORDRE_POSSIBLES) + "."
            )
        if not (self.designation_domicile or "").strip():
            erreurs["designation_domicile"] = "Ce texte ne peut pas être vide."
        try:
            self.vers_delais()
        except (TypeError, ValueError) as erreur:
            erreurs["bascule_jours"] = str(erreur)
        try:
            self.vers_modele_courrier()
        except (regles_demandes.ModeleInvalide, ValueError, TypeError) as erreur:
            erreurs.setdefault("__all__", []).append(f"Modèle de courrier invalide : {erreur}")
        else:
            try:
                self.vers_modele_courrier_domicile()
            except (regles_demandes.ModeleInvalide, ValueError, TypeError) as erreur:
                erreurs.setdefault("__all__", []).append(
                    f"Texte pour les patients chez eux invalide : {erreur}")
        if erreurs:
            raise ValidationError(erreurs)


# --- Ordonnance -------------------------------------------------------------------------


class ZoneALD(models.TextChoices):
    """Mêmes valeurs que ``regles.circuits.ZoneALD`` ; vide = non relevée."""

    VIDE = "", "Non relevée"
    ALD = "ald", "Partie ALD"
    HORS_ALD = "hors_ald", "Hors ALD"


class Verdict(models.TextChoices):
    A_CONTROLER = "a_controler", "À contrôler"
    CONFORME = "conforme", "Conforme"
    NON_CONFORME = "non_conforme", "Non conforme"


class Ordonnance(SansSuppression):
    """Ordonnance reçue (photo sur place ou pièce jointe reçue avant la visite)."""

    patient = models.ForeignKey(
        "referentiels.Patient", on_delete=models.PROTECT, related_name="ordonnances"
    )
    prescripteur = models.ForeignKey(
        "referentiels.Contact", on_delete=models.PROTECT, related_name="ordonnances",
        null=True, blank=True,
    )
    date_ordonnance = models.DateField("date de l'ordonnance", null=True, blank=True)
    document = models.ForeignKey(
        "documents.Document", on_delete=models.PROTECT, related_name="ordonnances",
        editable=False, verbose_name="scan d'origine",
    )
    document_export = models.ForeignKey(
        "documents.Document", on_delete=models.PROTECT, related_name="ordonnances_export",
        null=True, blank=True, editable=False,
        verbose_name="image orientée pour l'import SCOR",
    )
    indication = models.TextField("texte de la prescription, tel que lu", blank=True)
    # Cases du contrôle : None = pas encore contrôlée (brief §6.3 « Contrôle »).
    signature_presente = models.BooleanField("signature présente", null=True, blank=True)
    prescripteur_identifie = models.BooleanField("prescripteur identifié", null=True, blank=True)
    patient_identifie = models.BooleanField("patient identifié", null=True, blank=True)
    libelle_conforme = models.BooleanField("libellé conforme", null=True, blank=True)
    zone_ald = models.CharField(
        "zone ALD", max_length=10, choices=ZoneALD.choices, blank=True, default=ZoneALD.VIDE
    )
    # Décisions D80 et D135 : l'ordonnance ne porte ni partie ni mention ALD ; la zone a été
    # choisie dans la fenêtre « ALD / Hors ALD / Inconnu » ou reprise de la fiche du patient.
    # Elle n'est pas imposée par le papier : quand l'ALD de la fiche change ensuite (réponse
    # du médecin, fiche modifiée), la zone suit la fiche (``ald_fiche.zones_suivent_fiche``).
    # Faux pour une zone cochée à la main ou lue sur le papier par l'assistant.
    zone_ald_suit_fiche = models.BooleanField(
        "zone ALD reprise de la fiche du patient", default=False, editable=False
    )
    mention_a_domicile = models.BooleanField("mention « à domicile »", default=False)
    numero_prescription_numerique = models.CharField(
        "numéro de prescription numérique", max_length=64, blank=True
    )
    # Prévu pour une ordonnance reçue avant la visite : la cotation n'est pas encore
    # saisie sur un bilan, l'intitulé à demander vient d'ici. # DÉCISION PROVISOIRE
    nomenclature_prevue = models.ForeignKey(
        "actes.Nomenclature", on_delete=models.PROTECT, related_name="+",
        null=True, blank=True, verbose_name="acte prévu (avant la visite)",
    )
    # --- Résultat du contrôle (regles.ordonnances), jamais saisi ---
    verdict = models.CharField(
        max_length=15, choices=Verdict.choices, default=Verdict.A_CONTROLER, editable=False
    )
    non_conformites = models.JSONField(default=list, blank=True, editable=False)
    question_ald = models.BooleanField("ALD à préciser", default=False, editable=False)
    controles = models.JSONField(
        "résultat par acte", default=dict, blank=True, editable=False,
        help_text="{id de l'acte : {non_conformites, question_ald}} ; « - » : sans acte.",
    )
    actes = models.ManyToManyField("actes.Acte", related_name="ordonnances", blank=True)
    remplace = models.ForeignKey(
        "self", on_delete=models.PROTECT, related_name="remplacee_par", null=True, blank=True,
        verbose_name="ordonnance corrigée",
    )
    recue_le = models.DateTimeField("reçue le", null=True, blank=True)
    controlee_le = models.DateTimeField("contrôlée le", null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "ordonnance"
        ordering = ["-recue_le", "-id"]

    def __str__(self):
        # Aucun nom de patient : peut apparaître dans un journal.
        return f"Ordonnance n°{self.pk}"

    @property
    def zone_ald_exigee(self) -> bool:
        """Décision D102 : la zone ALD n'est exigée que si l'un des actes de l'ordonnance
        est dans un lieu où l'Assurance Maladie paie ; sans acte, si le lieu de vie du
        patient n'est pas un établissement qui paie lui-même ses soins."""
        if self.pk is not None:
            actes = list(self.actes.select_related("visite__lieu"))
            if actes:
                return any(acte.ald_et_prescripteur_exiges for acte in actes)
        if self.patient_id is None:
            return True
        return self.patient.ald_et_prescripteur_exiges

    @property
    def cases_renseignees(self) -> bool:
        return None not in (
            self.signature_presente, self.prescripteur_identifie,
            self.patient_identifie, self.libelle_conforme,
        ) and (bool(self.zone_ald) or not self.zone_ald_exigee)

    def non_conformites_enum(self) -> tuple[NonConformite, ...]:
        return tuple(NonConformite(v) for v in self.non_conformites or ())

    def clean(self):
        super().clean()
        if self.remplace_id is not None:
            if self.remplace_id == self.pk:
                raise ValidationError({"remplace": "Une ordonnance ne se remplace pas elle-même."})
            if self.remplace.patient_id != self.patient_id:
                raise ValidationError({"remplace": "L'ordonnance remplacée est d'un autre patient."})
        if self.document_id is not None and self.document_export_id == self.document_id:
            raise ValidationError(
                {"document_export": "L'image exportée est un document distinct du scan d'origine."}
            )


# --- Demande au médecin ------------------------------------------------------------------


class StatutDemande(models.TextChoices):
    """Statuts du §6.3 Suivi (``regles.demandes_medecin.StatutDemande``), plus « annulée »."""

    A_ENVOYER = "a_envoyer", "À envoyer"
    ENVOYEE = "envoyee", "Envoyée"
    RELANCEE = "relancee", "Relancée"
    ORDONNANCE_RECUE = "ordonnance_recue", "Ordonnance reçue"
    SANS_REPONSE = "sans_reponse", "Sans réponse"
    ANNULEE = "annulee", "Annulée"


STATUTS_OUVERTS = (
    StatutDemande.A_ENVOYER,
    StatutDemande.ENVOYEE,
    StatutDemande.RELANCEE,
    StatutDemande.SANS_REPONSE,
)
STATUTS_PARTIS = (StatutDemande.ENVOYEE, StatutDemande.RELANCEE, StatutDemande.SANS_REPONSE)


class CanalDemande(models.TextChoices):
    """Mêmes valeurs que ``regles.demandes_medecin.CanalMedecin`` ; vide = aucun canal."""

    AUCUN = "", "Aucun"
    APICRYPT = "apicrypt", "Apicrypt"
    EMAIL = "email", "E-mail"
    MSSANTE = "mssante", "MSSanté"
    COURRIER = "courrier", "Courrier"


class DemandeMedecin(SansSuppression):
    """Courrier unique à un médecin : tous ses patients en attente, tous leurs points
    (brief §6.3 « Un seul courrier par médecin », §7 règle 5)."""

    medecin = models.ForeignKey(
        "referentiels.Contact", on_delete=models.PROTECT, related_name="demandes_medecin"
    )
    statut = models.CharField(
        max_length=20, choices=StatutDemande.choices, default=StatutDemande.A_ENVOYER,
        db_index=True,
    )
    canal = models.CharField(max_length=20, choices=CanalDemande.choices, blank=True,
                             default=CanalDemande.AUCUN)
    demande_adeli = models.BooleanField("demande du numéro ADELI", default=False)
    objet = models.CharField(max_length=300, blank=True)
    corps = models.TextField(blank=True, help_text="Figé à la préparation de l'envoi.")
    envoi = models.ForeignKey(
        "documents.Envoi", on_delete=models.PROTECT, related_name="+", null=True, blank=True
    )
    envoi_relance = models.ForeignKey(
        "documents.Envoi", on_delete=models.PROTECT, related_name="+", null=True, blank=True
    )
    tache_appel = models.ForeignKey(
        "socle.Tache", on_delete=models.PROTECT, related_name="+", null=True, blank=True
    )
    envoyee_le = models.DateTimeField("envoyée le", null=True, blank=True)
    relancee_le = models.DateTimeField("relancée le", null=True, blank=True)
    reponse_le = models.DateTimeField("réponse reçue le", null=True, blank=True)

    class Meta:
        verbose_name = "demande au médecin"
        verbose_name_plural = "demandes aux médecins"
        ordering = ["-cree_le", "-id"]
        constraints = [
            # Une seule demande en préparation par médecin : elle se complète.
            models.UniqueConstraint(
                fields=["medecin"], condition=Q(statut="a_envoyer"),
                name="ordonnances_une_demande_a_envoyer_par_medecin",
            ),
        ]

    def __str__(self):
        return f"Demande au médecin n°{self.pk}"

    @property
    def ouverte(self) -> bool:
        return self.statut in STATUTS_OUVERTS


class Resolution(models.TextChoices):
    VIDE = "", "En cours"
    REPONDU = "repondu", "Réponse reçue"
    DEBLOQUE = "debloque", "Acte débloqué"
    BASCULE_PAYEUR = "bascule_payeur", "Facture totale au payeur"
    ANNULE = "annule", "Annulé"


class PointDemande(SansSuppression):
    """Ce qui est demandé au médecin pour un acte (ou une ordonnance reçue avant la visite)."""

    demande = models.ForeignKey(DemandeMedecin, on_delete=models.PROTECT, related_name="points")
    patient = models.ForeignKey("referentiels.Patient", on_delete=models.PROTECT, related_name="+")
    acte = models.ForeignKey(
        "actes.Acte", on_delete=models.PROTECT, related_name="points_demande",
        null=True, blank=True,
    )
    ordonnance = models.ForeignKey(
        Ordonnance, on_delete=models.PROTECT, related_name="points_demande",
        null=True, blank=True, help_text="Vide : ordonnance absente.",
    )
    non_conformites = models.JSONField(default=list, blank=True)
    question_ald = models.BooleanField(default=False)
    demande_ordonnance = models.BooleanField(
        "une nouvelle ordonnance est demandée", default=False,
    )
    # Décision D151 : ordonnance demandée depuis le bilan pour un acte dont la facture ne
    # l'attend pas (établissement payeur, montant total). Seule l'ordonnance reçue clôt ce
    # point : le circuit de l'acte, lui, ne dit rien de l'ordonnance.
    hors_attente = models.BooleanField(
        "demandée alors que la facture ne l'attend pas", default=False, editable=False)
    actif = models.BooleanField(default=True, editable=False)
    ordonnance_recue = models.ForeignKey(
        Ordonnance, on_delete=models.PROTECT, related_name="+", null=True, blank=True,
        editable=False,
    )
    ald_repondue_le = models.DateTimeField(null=True, blank=True, editable=False)
    resolu_le = models.DateTimeField("résolu le", null=True, blank=True, editable=False)
    resolution = models.CharField(
        max_length=20, choices=Resolution.choices, blank=True, default=Resolution.VIDE,
        editable=False,
    )

    class Meta:
        verbose_name = "point d'une demande au médecin"
        verbose_name_plural = "points des demandes aux médecins"
        ordering = ["demande_id", "pk"]
        constraints = [
            # Un acte en attente n'appartient qu'à une demande ouverte.
            models.UniqueConstraint(
                fields=["acte"], condition=Q(actif=True) & Q(acte__isnull=False),
                name="ordonnances_un_point_actif_par_acte",
            ),
            models.UniqueConstraint(
                fields=["ordonnance"], condition=Q(actif=True) & Q(acte__isnull=True),
                name="ordonnances_un_point_actif_par_ordonnance_sans_acte",
            ),
        ]

    def __str__(self):
        return f"Point n°{self.pk} de la demande n°{self.demande_id}"

    def non_conformites_enum(self) -> tuple[NonConformite, ...]:
        return tuple(NonConformite(v) for v in self.non_conformites or ())
