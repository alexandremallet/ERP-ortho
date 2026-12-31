"""Orchestration des calculs d'une visite (brief §6.4, §7 « Déplacement », « Tarifs »).

Ce module ne contient aucune règle : il lit les faits en base, appelle ``regles/`` et
stocke les résultats. Point d'entrée des écrans : ``enregistrer_acte``.
"""
import dataclasses
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max

from apps.referentiels.forms import entites_a_choisir
from apps.referentiels.models import Lieu, TypeLieu
from apps.socle.horloge import maintenant
from regles import circuits as regles_circuits
from regles import deplacement as regles_deplacement
from regles import tarifs as regles_tarifs
from regles.argent import ZERO

from . import reglages
from .models import (
    CHAMPS_CALCULES,
    Acte,
    BasePriseEnCharge,
    CircuitFacturation,
    EtatOrdonnance,
    GrilleTarifaire,
    Realisation,
    Visite,
)

# Signalements rendus par recalculer_visite (pas d'exception : le calcul continue).
SIGNAL_KM_INCONNU = "km_aller_retour_inconnu"

# Refus de modifier un acte figé (enregistrer_acte) ; ``code`` permet aux écrans de
# répondre 409 plutôt que 422.
MESSAGE_ACTE_FIGE = ("Acte déjà facturé : pour le corriger, annulez d'abord la facture, "
                     "puis refaites-la.")
CODE_ACTE_FIGE = "acte_fige"

# Décision D12 : un site qui facture séparément plusieurs entités (EHPAD, SMR) exige de
# savoir à laquelle le patient appartient avant tout nouvel acte. ``code`` permet aux
# écrans d'ouvrir la fenêtre de choix au lieu d'afficher l'erreur.
CODE_ENTITE_A_CHOISIR = "entite_a_choisir"


def message_entite_a_choisir(patient, lieu: Lieu, entites) -> str:
    noms = ", ".join(e.nom for e in entites)
    return (f"{lieu} facture séparément : {noms}. Choisissez à laquelle rattacher "
            f"{patient.reference} avant d'ajouter l'acte.")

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


def _valeurs_calculees(acte: Acte, grille: GrilleTarifaire, porte: bool, signalements: list,
                       resultat: regles_circuits.ResultatCircuit | None = None) -> dict:
    """Montants, déplacement, circuit et répartition d'un acte réalisé, par ``regles/``.

    ``resultat`` : circuit déjà déterminé (``recalculer_visite`` le calcule d'abord, il ne
    dépend pas du déplacement).
    """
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

    if resultat is None:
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


def _choisir_porteur(visite: Visite, actes: list[Acte], en_attente
                     ) -> regles_deplacement.ChoixPorteur:
    """Faits de la visite pour ``regles.deplacement.choisir_acte_porteur`` et choix.

    ``en_attente`` : fonction acte → bool (circuit E), ou None pour le choix « prévu »,
    sans tenir compte de l'attente. Un acte figé qui porte déjà le déplacement le garde.
    # DÉCISION PROVISOIRE : avec un porteur figé, la mention « à domicile » n'est à
    # demander que si ce porteur ne l'a pas.
    Décision D90 : en dotation globale, la mention n'est jamais demandée. Décisions D115 et
    D126 : dans un lieu de type domicile, elle est demandée pour chaque acte réalisé non
    figé dont l'ordonnance ne la porte pas, même quand un acte figé porte déjà le
    déplacement.
    """
    lieu = visite.lieu
    dotation = regles_circuits.est_dotation_globale(
        regles_circuits.ModeFacturationLieu(lieu.mode_facturation))
    domicile = lieu.type == TypeLieu.DOMICILE
    figes_porteurs = [a for a in actes if a.est_fige and a.porte_deplacement]
    if figes_porteurs:
        candidats = figes_porteurs[:1]
        realise = {a.pk: True for a in candidats}
        attente = {a.pk: False for a in candidats}
        choisi = {a.pk: False for a in candidats}
    else:
        candidats = actes
        realise = {a.pk: a.est_realise and not a.est_fige for a in actes}
        attente = {a.pk: bool(en_attente and en_attente(a)) for a in actes}
        choisi = {a.pk: bool(a.deplacement_choisi) for a in actes}
    faits = [
        regles_deplacement.ActeDeVisite(
            identifiant=a.pk,
            realise=realise[a.pk],
            mention_a_domicile=a.mention_a_domicile,
            ordre=a.ordre_saisie if a.ordre_saisie is not None else 0,
            en_attente=attente[a.pk],
            choisi=choisi[a.pk],
        )
        for a in candidats
    ]
    choix = regles_deplacement.choisir_acte_porteur(
        faits, dotation_globale=dotation, domicile=domicile)
    if figes_porteurs and domicile and not dotation:
        # D126 : le porteur figé garde le déplacement ; les autres actes réalisés non
        # figés sans la mention l'attendent quand même.
        autres = regles_deplacement.mentions_exigees_a_domicile(
            regles_deplacement.ActeDeVisite(
                identifiant=a.pk, realise=True, mention_a_domicile=a.mention_a_domicile,
                ordre=a.ordre_saisie if a.ordre_saisie is not None else 0)
            for a in actes if a.est_realise and not a.est_fige)
        if autres:
            choix = dataclasses.replace(
                choix, mention_a_demander=True,
                autres_mentions_a_demander=tuple(dict.fromkeys(
                    (*choix.autres_mentions_a_demander, *autres))),
                porteur_a_la_mention=(choix.porteur_a_la_mention
                                      or not choix.mention_a_demander))
    return choix


def actes_mention_a_demander(visite: Visite) -> frozenset[int]:
    """Actes de la visite pour lesquels la mention « à domicile » est demandée au médecin
    (§7 contrôle des ordonnances, règle 4) : le porteur prévu du déplacement (D90) et, à
    domicile, chaque acte réalisé dont l'ordonnance ne porte pas la mention, même si une
    autre ordonnance de la visite l'a (D115, D126). Même choix que ``recalculer_visite``
    (porteur « prévu », sans tenir compte de l'attente). Calcul seul : rien n'est écrit."""
    visite = Visite.objects.select_related("lieu").get(pk=visite.pk)
    actes = list(Acte.objects.filter(visite=visite).order_by("ordre_saisie", "pk"))
    return frozenset(_choisir_porteur(visite, actes, None).mention_demandee_pour)


def recalculer_visite(visite: Visite) -> tuple[str, ...]:
    """Recalcule tous les actes non figés d'une visite, dans une transaction.

    Idempotente : un second appel ne modifie rien. Rend les signalements rencontrés
    (``SIGNAL_KM_INCONNU``) au lieu de lever une exception.
    # DÉCISION PROVISOIRE : rend un tuple de signalements (vide si rien à signaler)
    # plutôt que None, pour que le km inconnu remonte sans exception.

    Ordre (décisions D10, D11 et D90) : le circuit de chaque acte est calculé d'abord (il
    ne dépend pas du déplacement) ; le porteur est ensuite choisi par
    ``regles.deplacement.choisir_acte_porteur`` ; les montants viennent en dernier.
    En général (D10), le porteur est choisi parmi les actes réalisés qui ne sont pas en
    attente (circuit E), la case « Facturer le déplacement sur ce patient » l'emportant
    (D11) ; si tous les actes réalisés sont en attente, aucun ne porte le déplacement
    (``Visite.deplacement_en_attente``) ; il revient dès qu'un acte sort de l'attente.
    Décision D90 (remplace D10 dans ce cas) : si aucune ordonnance de la visite ne porte
    « à domicile » hors dotation globale, l'acte dont on demande la mention porte le
    déplacement même en attente ; il le facturera au retour de son ordonnance.
    Décision D126 : à domicile, chaque acte dont l'ordonnance n'a pas la mention attend,
    même si une autre ordonnance de la visite l'a ; le déplacement va alors à un acte qui
    n'attend pas (D10), de préférence avec la mention.
    """
    signalements: list[str] = []
    with transaction.atomic():
        visite = Visite.objects.select_related("lieu").get(pk=visite.pk)
        actes = list(
            Acte.objects.filter(visite=visite)
            .select_related("patient", "visite__lieu", "nomenclature")
            .order_by("ordre_saisie", "pk")
        )

        # 1. Circuit de chaque acte réalisé non figé ; un acte figé garde le sien.
        resultats: dict[int, regles_circuits.ResultatCircuit] = {}
        for acte in actes:
            if not acte.est_fige and acte.est_realise:
                resultats[acte.pk] = regles_circuits.determiner_circuit(faits_de(acte))

        def en_attente(acte: Acte) -> bool:
            if acte.pk in resultats:
                return resultats[acte.pk].circuit is regles_circuits.Circuit.E
            return acte.circuit == CircuitFacturation.E

        # 2. Porteur du déplacement (§7 Déplacement, règles 1 et 2) : un acte figé qui le
        # porte déjà le garde ; sinon le choix se fait parmi les actes réalisés non figés.
        choix = _choisir_porteur(visite, actes, en_attente)
        # Porteur « prévu » : le même choix sans tenir compte de l'attente (règle 4 des
        # ordonnances, voir ``Visite.acte_porteur_prevu``). Avec D90, il est le porteur
        # lui-même quand aucune ordonnance de la visite n'a la mention.
        prevu = _choisir_porteur(visite, actes, None)

        # 3. Montants.
        for acte in actes:
            if acte.est_fige:
                continue
            if not acte.est_realise:
                _appliquer(acte, _valeurs_a_zero())
                continue
            grille = GrilleTarifaire.objects.en_vigueur(acte.date)
            valeurs = _valeurs_calculees(acte, grille, acte.pk == choix.identifiant, signalements,
                                         resultats[acte.pk])
            _appliquer(acte, valeurs)

        nouveau = (choix.identifiant, choix.mention_a_demander, choix.tous_en_attente,
                   prevu.identifiant)
        if (visite.acte_porteur_id, visite.mention_a_domicile_a_demander,
                visite.deplacement_en_attente, visite.acte_porteur_prevu_id) != nouveau:
            (visite.acte_porteur_id, visite.mention_a_domicile_a_demander,
             visite.deplacement_en_attente, visite.acte_porteur_prevu_id) = nouveau
            visite.save(update_fields=["acte_porteur", "mention_a_domicile_a_demander",
                                       "deplacement_en_attente", "acte_porteur_prevu",
                                       "modifie_le"])
    return tuple(dict.fromkeys(signalements))


def deplacement_a_venir(visite: Visite) -> Decimal | None:
    """Montant du déplacement pas encore porté parce que tous les actes attendent leur
    ordonnance (D10), ou None s'il n'y a rien « à venir ».

    Estimation : indemnité forfaitaire et kilomètres de l'acte qui le portera
    (``Visite.acte_porteur_prevu``), règles de ``regles.deplacement``, grille en vigueur.
    """
    visite = Visite.objects.select_related("lieu", "acte_porteur_prevu").get(pk=visite.pk)
    acte = visite.acte_porteur_prevu
    if not visite.deplacement_en_attente or acte is None:
        return None
    try:
        grille = GrilleTarifaire.objects.en_vigueur(acte.date)
    except regles_tarifs.AucuneGrilleEnVigueur:
        return None
    tarif = acte.tarif_applicable(grille)
    if tarif is None:
        return None
    grille_regles = grille.vers_regles()
    type_if = regles_deplacement.type_indemnite_forfaitaire(
        Decimal(tarif.coefficient), acte.date, grille_regles,
        date_sortie_hospitalisation=acte.date_sortie_hospitalisation,
    )
    km = visite.lieu.km_aller_retour
    deplacement = regles_deplacement.calculer_deplacement(
        Decimal(km) if km is not None else Decimal(0), type_if, grille_regles)
    return deplacement.total


def _exiger_entite(acte: Acte) -> None:
    """Garde-fou de la décision D12, pour tous les chemins de création d'un acte."""
    lieu = acte.visite.lieu
    entites = entites_a_choisir(acte.patient, lieu)
    if entites:
        raise ValidationError(message_entite_a_choisir(acte.patient, lieu, entites),
                              code=CODE_ENTITE_A_CHOISIR)


def _exiger_acces_direct_ouvert(acte: Acte) -> None:
    """Décision du 14/11/2026 (« pas d'accès direct ») : réglage désactivé, un acte ne peut
    ni être créé en accès direct ni y passer. Un acte DÉJÀ enregistré en accès direct
    reste modifiable tel quel (pièces, réalisation…) : on ne réécrit pas l'historique."""
    if acte.base_prise_en_charge != BasePriseEnCharge.ACCES_DIRECT:
        return
    if reglages.acces_direct_ouvert():
        return
    if acte.pk is not None and Acte.objects.filter(
            pk=acte.pk, base_prise_en_charge=BasePriseEnCharge.ACCES_DIRECT).exists():
        return
    raise ValidationError(reglages.MESSAGE_ACCES_DIRECT_FERME,
                          code=reglages.CODE_ACCES_DIRECT_FERME)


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

    Décision D12 : un nouvel acte (ou un acte qui change de patient) dans un lieu qui
    porte plusieurs entités de facturation est refusé tant que le patient n'est rattaché
    à aucune : ``ValidationError`` de code ``CODE_ENTITE_A_CHOISIR``.

    Décision du 14/11/2026 (« pas d'accès direct ») : réglage « Proposer l'accès direct »
    désactivé, un nouvel acte en accès direct (ou un acte qui y passe) est refusé :
    ``ValidationError`` de code ``reglages.CODE_ACCES_DIRECT_FERME``.

    Décision D11 : un acte coché « Facturer le déplacement sur ce patient » décoche les
    autres actes non figés de sa visite. Un acte qui change de visite perd sa case.
    """
    with transaction.atomic():
        # DÉCISION PROVISOIRE (question posée à l'utilisateur) : un acte figé par sa
        # facture ne se modifie plus ; on annule la facture puis on la refait (décision D30).
        if acte.pk is not None and Acte.objects.filter(
            pk=acte.pk, fige_le__isnull=False
        ).exists():
            raise ValidationError(MESSAGE_ACTE_FIGE, code=CODE_ACTE_FIGE)
        _exiger_acces_direct_ouvert(acte)
        ancienne_visite = None
        if acte.visite_id is None:
            # DÉCISION PROVISOIRE : sans visite précisée, le lieu de l'acte est le lieu
            # de vie du patient (le brief ne dit pas où se fait un acte hors visite).
            acte.visite = visite_pour(acte.date, acte.patient.lieu_de_vie)
        elif acte.date is not None and acte.visite.date != acte.date:
            ancienne_visite = acte.visite
            acte.visite = visite_pour(acte.date, ancienne_visite.lieu)
            acte.ordre_saisie = None
        enregistre = None
        if acte.pk is not None:
            enregistre = (Acte.objects.filter(pk=acte.pk)
                          .values("visite_id", "patient_id").first())
        if enregistre is not None and ancienne_visite is None \
                and enregistre["visite_id"] != acte.visite_id:
            ancienne_visite = Visite.objects.get(pk=enregistre["visite_id"])
            acte.ordre_saisie = None
        if ancienne_visite is not None and ancienne_visite.pk != acte.visite_id:
            # DÉCISION PROVISOIRE : le choix du porteur valait pour l'ancienne visite.
            acte.deplacement_choisi = False
        if enregistre is None or enregistre["patient_id"] != acte.patient_id:
            _exiger_entite(acte)
        if acte.ordre_saisie is None:
            acte.ordre_saisie = _prochain_rang(acte.visite)
        acte.full_clean()
        acte.save()
        if acte.deplacement_choisi:
            # Une seule case cochée par visite ; un acte figé garde la sienne (il ne se
            # modifie plus, et s'il porte déjà le déplacement il le garde de toute façon).
            Acte.objects.filter(visite_id=acte.visite_id, deplacement_choisi=True,
                                fige_le__isnull=True).exclude(pk=acte.pk) \
                .update(deplacement_choisi=False)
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

