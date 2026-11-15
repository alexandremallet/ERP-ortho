"""Revue hebdomadaire des paiements et des relances (brief §6.6 « Revue hebdomadaire »,
§7 Règles de relance, règle 1).

Les cinq étapes, dans l'ordre :

    1. importer le relevé bancaire de la semaine ;
    2. valider les rapprochements proposés, traiter les autres à la main ;
    3. saisir les chèques reçus et les grouper par remise ;
    4. valider les relances dues — proposées seulement après l'étape 1 : un virement de
       la semaine annule la relance ;
    5. traiter les tâches d'appel.

``etat_revue`` ne modifie rien ; ``ouvrir_tache_revue`` tient la tâche de la semaine.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from django.utils import timezone

from apps.paiements import cheques, rapprochement
from apps.paiements.models import LigneReleve, ReleveBancaire, StatutLigne
from apps.socle import horloge, taches
from apps.socle.models import Tache

from . import services


@dataclass(frozen=True)
class EtapeRevue:
    numero: int
    code: str
    libelle: str
    faite: bool
    compteurs: dict = field(default_factory=dict)


@dataclass(frozen=True)
class EtatRevue:
    """État de la revue de la semaine de ``aujourd_hui``.

    ``relances_proposables`` et ``decisions`` sont vides tant que le relevé de la
    semaine n'est pas importé, sauf ``force`` (choix explicite de l'utilisatrice).
    """

    aujourd_hui: date
    debut_semaine: date
    cle: str
    etapes: tuple[EtapeRevue, ...]
    releve_importe: bool
    force: bool
    relances_proposables: tuple[services.RelanceDue, ...]
    decisions: tuple[services.DecisionDue, ...]
    # Déclarations de créance à la succession dues (décision du 14/11/2026).
    declarations: tuple[services.DeclarationDue, ...] = ()
    # Courriers de déclarations restées sans réponse du notaire (décision D91).
    courriers_declaration: tuple[services.CourrierDeclarationDu, ...] = ()

    @property
    def terminee(self) -> bool:
        """Étapes 1 à 4 traitées : la tâche de la semaine se clôt."""
        return all(e.faite for e in self.etapes if e.numero <= 4)

    def etape(self, numero: int) -> EtapeRevue:
        return self.etapes[numero - 1]


def debut_semaine(jour: date) -> date:
    return jour - timedelta(days=jour.weekday())


def cle_semaine(jour: date) -> str:
    annee, semaine, _ = jour.isocalendar()
    return f"revue:{annee}-S{semaine:02d}"


def _debut_jour(jour: date) -> datetime:
    return timezone.make_aware(datetime.combine(jour, time.min))


def releve_de_la_semaine(aujourd_hui: date) -> bool:
    """Vrai si un relevé a été importé depuis le lundi de la semaine."""
    lundi = debut_semaine(aujourd_hui)
    return ReleveBancaire.objects.filter(
        importe_le__gte=_debut_jour(lundi),
        importe_le__lt=_debut_jour(lundi + timedelta(days=7)),
    ).exists()


def etat_revue(aujourd_hui: date | None = None, *, forcer: bool = False) -> EtatRevue:
    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    releve = releve_de_la_semaine(aujourd_hui)

    en_attente = rapprochement.propositions_en_attente()
    avec_proposition = sum(1 for props in en_attente.values() if props)
    a_expliquer = LigneReleve.objects.filter(statut=StatutLigne.A_EXPLIQUER).count()

    hors_remise = cheques.cheques_hors_remise().count()
    remises = rapprochement.remises_ouvertes().count()

    examen = services.examiner(aujourd_hui)
    proposables = releve or forcer

    appels = Tache.objects.filter(type=Tache.Type.APPEL, statut=Tache.Statut.A_FAIRE).count()

    etapes = (
        EtapeRevue(1, "releve", "Importer le relevé bancaire", releve,
                   {"releve_importe": releve}),
        EtapeRevue(2, "rapprochements", "Valider les rapprochements", not en_attente,
                   {"lignes_a_rapprocher": len(en_attente),
                    "avec_proposition": avec_proposition,
                    "sans_proposition": len(en_attente) - avec_proposition,
                    "a_expliquer": a_expliquer}),
        EtapeRevue(3, "cheques", "Saisir et remettre les chèques", hors_remise == 0,
                   {"cheques_hors_remise": hors_remise, "remises_non_rapprochees": remises}),
        EtapeRevue(4, "relances", "Valider les relances dues",
                   releve and not examen.dues and not examen.declarations
                   and not examen.courriers_declaration,
                   {"relances_dues": len(examen.dues) + len(examen.declarations)
                    + len(examen.courriers_declaration),
                    "preparees": sum(1 for d in examen.dues if d.relance_en_cours),
                    "decisions": len(examen.decisions)}),
        EtapeRevue(5, "appels", "Traiter les tâches d'appel", appels == 0,
                   {"taches_appel": appels}),
    )
    return EtatRevue(
        aujourd_hui=aujourd_hui,
        debut_semaine=debut_semaine(aujourd_hui),
        cle=cle_semaine(aujourd_hui),
        etapes=etapes,
        releve_importe=releve,
        force=bool(forcer and not releve),
        relances_proposables=examen.dues if proposables else (),
        decisions=examen.decisions if proposables else (),
        declarations=examen.declarations if proposables else (),
        courriers_declaration=examen.courriers_declaration if proposables else (),
    )


def ouvrir_tache_revue(aujourd_hui: date | None = None, utilisateur=None) -> Tache:
    """Tâche « revue hebdomadaire » de la semaine (clé ``revue:AAAA-Sww``), une seule par
    semaine ; close dès que les étapes 1 à 4 sont traitées. Idempotent."""
    aujourd_hui = aujourd_hui or horloge.aujourdhui()
    annee, semaine, _ = aujourd_hui.isocalendar()
    cle = cle_semaine(aujourd_hui)
    tache = taches.ouvrir(
        Tache.Type.REVUE_HEBDOMADAIRE,
        f"Revue hebdomadaire des paiements et des relances (semaine {semaine} de {annee})",
        cle=cle,
        # DÉCISION PROVISOIRE : échéance au dimanche de la semaine.
        echeance=debut_semaine(aujourd_hui) + timedelta(days=6),
        utilisateur=utilisateur,
    )
    if tache.ouverte and etat_revue(aujourd_hui).terminee:
        tache = taches.clore(cle, utilisateur=utilisateur) or tache
    return Tache.objects.get(pk=tache.pk)
