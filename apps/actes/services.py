"""Orchestration des calculs d'une visite (brief §6.4, §7 « Déplacement », « Tarifs »).

Ce module ne contient aucune règle : il lit les faits en base, appelle ``regles/`` et
stocke les résultats. Point d'entrée des écrans : ``enregistrer_acte``.
"""
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max

from apps.referentiels.models import Lieu
from apps.socle.horloge import maintenant
from regles import circuits as regles_circuits
from regles import deplacement as regles_deplacement
from regles import tarifs as regles_tarifs
from regles.argent import ZERO

from .models import (
    CHAMPS_CALCULES,
    Acte,
    BasePriseEnCharge,
    EtatOrdonnance,
    GrilleTarifaire,
    Realisation,
    Visite,
)

# Signalements rendus par recalculer_visite (pas d'exception : le calcul continue).
SIGNAL_KM_INCONNU = "km_aller_retour_inconnu"

# Refus de modifier un acte figé (enregistrer_acte) ; ``code`` permet aux écrans de
# répondre 409 plutôt que 422.
MESSAGE_ACTE_FIGE = "Acte déjà facturé : la correction passe par un avoir."
CODE_ACTE_FIGE = "acte_fige"

_ETAT_BASE_ORDONNANCE = {
    EtatOrdonnance.ABSENTE: regles_circuits.EtatBase.ORDONNANCE_ABSENTE,
    EtatOrdonnance.NON_CONFORME: regles_circuits.EtatBase.ORDONNANCE_NON_CONFORME,
    EtatOrdonnance.CONFORME: regles_circuits.EtatBase.ORDONNANCE_CONFORME,
}


def visite_pour(date_visite: date, lieu: Lieu) -> Visite:
    """La visite de ce jour dans ce lieu, créée si besoin (§7 Déplacement, règle 1)."""
    visite, _ = Visite.objects.get_or_create(date=date_visite, lieu=lieu)
    return visite


def faits_de(acte: Acte) -> regles_circuits.FaitsActe:
    """Faits de l'acte qui décident de son circuit (§7)."""
    if acte.base_prise_en_charge == BasePriseEnCharge.ACCES_DIRECT:
        etat_base = regles_circuits.EtatBase.ACCES_DIRECT
    else:
        etat_base = _ETAT_BASE_ORDONNANCE[EtatOrdonnance(acte.etat_ordonnance)]
    zone = regles_circuits.ZoneALD(acte.zone_ald_ordonnance) if acte.zone_ald_ordonnance else None
    return regles_circuits.FaitsActe(
        mode_facturation_lieu=regles_circuits.ModeFacturationLieu(acte.visite.lieu.mode_facturation),
        vitale_ou_attestation=bool(acte.carte_vitale or acte.attestation_droits),
        etat_base=etat_base,
        zone_ald_ordonnance=zone,
        ald_patient=regles_circuits.ALDPatient(acte.patient.ald),
        ald_en_rapport_declare=acte.ald_en_rapport_declare,
        bascule_payeur_decidee=acte.bascule_payeur_decidee,
    )


def _valeurs_a_zero() -> dict:
    """Acte annulé ou manqué : rien n'est dû, pas de circuit, pas de déplacement.

    # DÉCISION PROVISOIRE : la grille et le coefficient sont aussi vidés.
    """
    return {
        "grille": None,
        "coefficient": None,
        "montant_acte": ZERO,
        "part_obligatoire": ZERO,
        "ticket_moderateur": ZERO,
        "porte_deplacement": False,
        "type_if": "",
        "indemnite_forfaitaire": ZERO,
        "indemnite_kilometrique": ZERO,
        "km_aller_retour": None,
        "circuit": "",
        "ald_en_rapport": None,
        "motifs_circuit": [],
        "part_cpam": ZERO,
        "part_payeur": ZERO,
        "part_etablissement": ZERO,
    }


def _valeurs_calculees(acte: Acte, grille: GrilleTarifaire, porte: bool, signalements: list) -> dict:
    """Montants, déplacement, circuit et répartition d'un acte réalisé, par ``regles/``."""
    grille_regles = grille.vers_regles()
    tarif_acte = acte.tarif_applicable(grille)
    if tarif_acte is None:
        raise LookupError(f"aucun tarif pour l'acte n°{acte.pk} dans la {grille}")
    parts_publiees = tarif_acte.parts_publiees()
    coefficient = Decimal(tarif_acte.coefficient)

    km = acte.visite.lieu.km_aller_retour
    deplacement_total = ZERO
    valeurs_deplacement = {
        "porte_deplacement": False,
        "type_if": "",
        "indemnite_forfaitaire": ZERO,
        "indemnite_kilometrique": ZERO,
        "km_aller_retour": None,
    }
    if porte:
        type_if = regles_deplacement.type_indemnite_forfaitaire(
            coefficient,
            acte.date,
            grille_regles,
            date_sortie_hospitalisation=acte.date_sortie_hospitalisation,
        )
        if km is None:
            # Km du lieu inconnu : IK à 0, signalé (champ à compléter, §6.11).
            signalements.append(SIGNAL_KM_INCONNU)
            deplacement = regles_deplacement.calculer_deplacement(Decimal(0), type_if, grille_regles)
        else:
            deplacement = regles_deplacement.calculer_deplacement(
                Decimal(km), type_if, grille_regles
            )
        deplacement_total = deplacement.total
        valeurs_deplacement = {
            "porte_deplacement": True,
            "type_if": deplacement.type_if.value,
            "indemnite_forfaitaire": deplacement.indemnite_forfaitaire,
            "indemnite_kilometrique": deplacement.indemnite_kilometrique,
            "km_aller_retour": km,
        }

    resultat = regles_circuits.determiner_circuit(faits_de(acte))
    # DÉCISION PROVISOIRE — parts stockées sur l'acte : 100 % part obligatoire si le soin est en rapport avec
    # l'ALD (circuit C), sinon parts publiées par la grille (§4, §7 Tarifs, règle 3).
    parts = regles_tarifs.parts_acte(
        parts_publiees.tarif,
        grille_regles,
        ald_en_rapport=resultat.ald_en_rapport is True,
        parts_publiees=parts_publiees,
    )
    # repartir attend les parts hors ALD (voir sa docstring) et répartit seul le déplacement.
    repartition = regles_circuits.repartir(
        resultat.circuit, parts_publiees, deplacement_total, grille_regles
    )
    return {
        "grille": grille,
        "coefficient": coefficient,
        "montant_acte": parts.tarif,
        "part_obligatoire": parts.part_obligatoire,
        "ticket_moderateur": parts.ticket_moderateur,
        **valeurs_deplacement,
        "circuit": resultat.circuit.value,
        "ald_en_rapport": resultat.ald_en_rapport,
        "motifs_circuit": list(resultat.motifs),
        "part_cpam": repartition.part_cpam,
        "part_payeur": repartition.part_payeur,
        "part_etablissement": repartition.part_etablissement,
    }


def _normaliser(champ: str, valeur):
    """Valeur comparable entre ce qui est calculé et ce qui est relu de la base."""
    if champ == "grille":
        return valeur.pk if valeur is not None else None
    if isinstance(valeur, Decimal):
        return valeur.normalize()
    return valeur


def _appliquer(acte: Acte, valeurs: dict) -> None:
    """Enregistre les valeurs calculées seulement si elles changent (idempotence)."""
    actuelles = {c: _normaliser(c, getattr(acte, c)) for c in CHAMPS_CALCULES}
    nouvelles = {c: _normaliser(c, valeurs[c]) for c in CHAMPS_CALCULES}
    if actuelles == nouvelles and acte.calcule_le is not None:
        return
    for champ, valeur in valeurs.items():
        setattr(acte, champ, valeur)
    acte.calcule_le = maintenant()
    acte.save(update_fields=[*CHAMPS_CALCULES, "calcule_le", "modifie_le"])


def recalculer_visite(visite: Visite) -> tuple[str, ...]:
    """Recalcule tous les actes non figés d'une visite, dans une transaction.

    Idempotente : un second appel ne modifie rien. Rend les signalements rencontrés
    (``SIGNAL_KM_INCONNU``) au lieu de lever une exception.
    # DÉCISION PROVISOIRE : rend un tuple de signalements (vide si rien à signaler)
    # plutôt que None, pour que le km inconnu remonte sans exception.
    # DÉCISION PROVISOIRE : le porteur est choisi sans regarder le circuit des actes ;
    # il peut tomber sur un acte en attente (E), dont rien n'est dû tant qu'il n'est pas tranché.
    """
    signalements: list[str] = []
    with transaction.atomic():
        visite = Visite.objects.select_related("lieu").get(pk=visite.pk)
        actes = list(
            Acte.objects.filter(visite=visite)
            .select_related("patient", "visite__lieu", "nomenclature")
            .order_by("ordre_saisie", "pk")
        )

        # Porteur du déplacement (§7 Déplacement, règles 1 et 2) : un acte figé qui le
        # porte déjà le garde ; sinon le choix se fait parmi les actes réalisés non figés.
        # DÉCISION PROVISOIRE : avec un porteur figé, la mention « à domicile » n'est à
        # demander que si ce porteur ne l'a pas.
        figes_porteurs = [a for a in actes if a.est_fige and a.porte_deplacement]
        if figes_porteurs:
            candidats = figes_porteurs[:1]
            realise = {a.pk: True for a in candidats}
        else:
            candidats = actes
            realise = {a.pk: a.est_realise and not a.est_fige for a in actes}
        choix = regles_deplacement.choisir_acte_porteur(
            regles_deplacement.ActeDeVisite(
                identifiant=a.pk,
                realise=realise[a.pk],
                mention_a_domicile=a.mention_a_domicile,
                ordre=a.ordre_saisie if a.ordre_saisie is not None else 0,
            )
            for a in candidats
        )

        for acte in actes:
            if acte.est_fige:
                continue
            if not acte.est_realise:
                _appliquer(acte, _valeurs_a_zero())
                continue
            grille = GrilleTarifaire.objects.en_vigueur(acte.date)
            valeurs = _valeurs_calculees(acte, grille, acte.pk == choix.identifiant, signalements)
            _appliquer(acte, valeurs)

        porteur_id = choix.identifiant
        if (visite.acte_porteur_id, visite.mention_a_domicile_a_demander) != (
            porteur_id,
            choix.mention_a_demander,
        ):
            visite.acte_porteur_id = porteur_id
            visite.mention_a_domicile_a_demander = choix.mention_a_demander
            visite.save(update_fields=["acte_porteur", "mention_a_domicile_a_demander", "modifie_le"])
    return tuple(dict.fromkeys(signalements))


def _prochain_rang(visite: Visite) -> int:
    rang = Acte.objects.filter(visite=visite).aggregate(m=Max("ordre_saisie"))["m"]
    return (rang or 0) + 1


def enregistrer_acte(acte: Acte) -> Acte:
    """Valide, enregistre, rattache à la visite et recalcule (point d'entrée des écrans).

    Sans visite, l'acte est rattaché à la visite du jour au lieu de vie du patient.
    Si la date de l'acte a changé, il passe à la visite du même lieu à la nouvelle date
    et l'ancienne visite est recalculée aussi.

    Un acte figé en base (``fige_le`` posé) est refusé : ``ValidationError`` de code
    ``CODE_ACTE_FIGE``. Ses notes de séance restent modifiables (elles ne touchent pas
    la facture et ne passent pas par ici).
    """
    with transaction.atomic():
        # DÉCISION PROVISOIRE (question posée à l'utilisateur) : un acte figé par sa
        # facture ne se modifie plus ; la correction passe par un avoir (brief §7 Factures).
        if acte.pk is not None and Acte.objects.filter(
            pk=acte.pk, fige_le__isnull=False
        ).exists():
            raise ValidationError(MESSAGE_ACTE_FIGE, code=CODE_ACTE_FIGE)
        ancienne_visite = None
        if acte.visite_id is None:
            # DÉCISION PROVISOIRE : sans visite précisée, le lieu de l'acte est le lieu
            # de vie du patient (le brief ne dit pas où se fait un acte hors visite).
            acte.visite = visite_pour(acte.date, acte.patient.lieu_de_vie)
        elif acte.date is not None and acte.visite.date != acte.date:
            ancienne_visite = acte.visite
            acte.visite = visite_pour(acte.date, ancienne_visite.lieu)
            acte.ordre_saisie = None
        if acte.pk is not None and ancienne_visite is None:
            enregistre = Acte.objects.filter(pk=acte.pk).values_list("visite_id", flat=True).first()
            if enregistre is not None and enregistre != acte.visite_id:
                ancienne_visite = Visite.objects.get(pk=enregistre)
                acte.ordre_saisie = None
        if acte.ordre_saisie is None:
            acte.ordre_saisie = _prochain_rang(acte.visite)
        acte.full_clean()
        acte.save()
        recalculer_visite(acte.visite)
        if ancienne_visite is not None and ancienne_visite.pk != acte.visite_id:
            recalculer_visite(ancienne_visite)
    acte.refresh_from_db()
    return acte


def total_visite(visite: Visite) -> Decimal:
    """Somme des montants et du déplacement des actes réalisés de la visite."""
    total = ZERO
    for acte in Acte.objects.filter(visite=visite, realisation=Realisation.REALISE):
        total += acte.montant_acte + acte.indemnite_forfaitaire + acte.indemnite_kilometrique
    return total

