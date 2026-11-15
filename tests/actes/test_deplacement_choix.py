"""Déplacement d'une visite : jamais sur un acte en attente (décision D10), sauf l'acte dont
on demande la mention « à domicile » quand aucune ordonnance ne l'a (décision D90), et case
« Facturer le déplacement (IK/IF) sur ce patient » (décision D11) — données fictives."""
import html as html_texte
import re
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.actes.models import Acte, EtatOrdonnance, Realisation, Visite, ZoneALDOrdonnance
from apps.actes.services import deplacement_a_venir, enregistrer_acte, recalculer_visite, total_visite
from apps.referentiels.models import ALD
from apps.socle.models import Journal
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

pytestmark = pytest.mark.django_db

D = Decimal
HX = {"HTTP_HX_REQUEST": "true"}
DEPLACEMENT_30_KM = D("2.50") + D("9.88")  # IFD + (30 − 4) × 0,38
EN_ATTENTE = {"etat_ordonnance": EtatOrdonnance.ABSENTE, "zone_ald_ordonnance": ZoneALDOrdonnance.VIDE}


def _relire(acte: Acte) -> Acte:
    return Acte.objects.get(pk=acte.pk)


def _cocher(acte: Acte, valeur: bool = True) -> Acte:
    acte = _relire(acte)
    acte.deplacement_choisi = valeur
    return enregistrer_acte(acte)


# --- D10 : jamais sur un acte en attente -----------------------------------------------


def test_acte_en_attente_jamais_porteur_meme_seul_avec_a_domicile(creer_acte, creer_patient, lieu):
    sans_mention = creer_acte(creer_patient(lieu))
    attente = creer_acte(creer_patient(lieu), mention_a_domicile=True, **EN_ATTENTE)
    assert attente.circuit == "E"
    visite = Visite.objects.get()
    assert visite.acte_porteur_id == sans_mention.pk
    assert _relire(sans_mention).porte_deplacement
    assert not attente.porte_deplacement
    assert attente.indemnite_forfaitaire == D("0") and attente.indemnite_kilometrique == D("0")
    # La mention « à domicile » existe dans la visite : elle n'est pas à demander.
    assert visite.mention_a_domicile_a_demander is False
    assert visite.deplacement_en_attente is False


def test_tous_en_attente_pas_de_porteur_puis_porteur_des_qu_une_ordonnance_est_conforme(
        creer_acte, creer_patient, lieu):
    # Une ordonnance porte « à domicile » : rien à demander, D10 s'applique (D90 non).
    premier = creer_acte(creer_patient(lieu), **EN_ATTENTE)
    second = creer_acte(creer_patient(lieu), mention_a_domicile=True, **EN_ATTENTE)
    visite = Visite.objects.get()
    assert visite.acte_porteur_id is None
    assert visite.deplacement_en_attente is True
    assert not any(_relire(a).porte_deplacement for a in (premier, second))
    # Le déplacement n'est pas compté, mais il est annoncé « à venir ».
    assert total_visite(visite) == D("176.74")
    assert deplacement_a_venir(visite) == DEPLACEMENT_30_KM

    # L'ordonnance du second devient conforme : il sort de l'attente et porte le déplacement.
    second = _relire(second)
    second.etat_ordonnance = EtatOrdonnance.CONFORME
    second.zone_ald_ordonnance = ZoneALDOrdonnance.HORS_ALD
    second = enregistrer_acte(second)
    assert second.circuit == "D"
    assert second.porte_deplacement
    assert second.indemnite_forfaitaire == D("2.50")
    visite.refresh_from_db()
    assert visite.acte_porteur_id == second.pk
    assert visite.deplacement_en_attente is False
    assert deplacement_a_venir(visite) is None
    assert total_visite(visite) == D("176.74") + DEPLACEMENT_30_KM


def test_l_ald_precisee_sur_la_fiche_patient_libere_le_deplacement(creer_acte, creer_patient, lieu):
    # ALD inconnue sur la fiche et ordonnance hors ALD : « ALD à préciser », circuit E.
    # Ordonnance avec « à domicile » : l'attente vient de l'ALD seule (D10, pas D90).
    patient = creer_patient(lieu, ald=ALD.INCONNUE)
    acte = creer_acte(patient, mention_a_domicile=True)
    assert acte.circuit == "E"
    assert Visite.objects.get().deplacement_en_attente
    # La fiche patient est complétée (édition en ligne ou réponse du médecin) : la visite
    # est recalculée, l'acte sort de l'attente et prend le déplacement.
    patient.ald = ALD.NON
    patient.save()
    acte = _relire(acte)
    assert acte.circuit == "D" and acte.porte_deplacement
    assert Visite.objects.get().acte_porteur_id == acte.pk


def test_porteur_prevu_ne_depend_pas_de_l_attente(creer_acte, creer_patient, lieu):
    """``Visite.acte_porteur_prevu`` : celui qui porte ou portera le déplacement, choisi sans
    regarder l'attente (règle « à domicile » du contrôle des ordonnances)."""
    premier = creer_acte(creer_patient(lieu), mention_a_domicile=True, **EN_ATTENTE)
    visite = Visite.objects.get()
    assert visite.acte_porteur_id is None and visite.acte_porteur_prevu_id == premier.pk
    second = creer_acte(creer_patient(lieu))
    visite.refresh_from_db()
    assert visite.acte_porteur_id == second.pk
    assert visite.acte_porteur_prevu_id == premier.pk  # mention préférée, attente ignorée
    second = _cocher(second)
    visite.refresh_from_db()
    assert visite.acte_porteur_id == visite.acte_porteur_prevu_id == second.pk


def test_criteres_du_lot_2_inchanges(creer_acte, creer_patient, creer_lieu):
    lieu = creer_lieu(km=D("30"))
    actes = [creer_acte(creer_patient(lieu)) for _ in range(3)]
    visite = Visite.objects.get()
    assert total_visite(visite) == D("277.49")
    porteurs = [a for a in map(_relire, actes) if a.porte_deplacement]
    assert len(porteurs) == 1
    assert porteurs[0].type_if == "IFD" and porteurs[0].indemnite_kilometrique == D("9.88")


# --- D90 : aucune ordonnance de la visite ne porte « à domicile » ------------------------


def _conforme(acte: Acte, **autres) -> Acte:
    acte = _relire(acte)
    acte.etat_ordonnance = EtatOrdonnance.CONFORME
    acte.zone_ald_ordonnance = ZoneALDOrdonnance.HORS_ALD
    for champ, valeur in autres.items():
        setattr(acte, champ, valeur)
    return enregistrer_acte(acte)


def test_d90_ehpad_hors_dotation_trois_bilans(creer_acte, creer_patient, lieu):
    """Trois bilans, 30 km, aucune mention : l'acte dont on demande la mention attend et
    porte le déplacement ; les deux autres sont facturables tout de suite, sans lui."""
    attend = creer_acte(creer_patient(lieu), **EN_ATTENTE)  # premier saisi
    autres = [creer_acte(creer_patient(lieu)) for _ in range(2)]
    visite = Visite.objects.get()
    assert visite.mention_a_domicile_a_demander
    assert visite.acte_porteur_id == visite.acte_porteur_prevu_id == attend.pk
    assert visite.deplacement_en_attente is False and deplacement_a_venir(visite) is None

    attend = _relire(attend)
    assert attend.circuit == "E" and attend.porte_deplacement
    assert attend.indemnite_forfaitaire + attend.indemnite_kilometrique == DEPLACEMENT_30_KM
    assert attend.part_cpam == attend.part_payeur == D("0")  # rien de dû pour l'instant
    for autre in map(_relire, autres):
        assert autre.circuit == "D" and not autre.porte_deplacement
        assert autre.part_cpam + autre.part_payeur == D("88.37")
    assert total_visite(visite) == D("277.49")

    # L'ordonnance corrigée revient avec la mention : l'acte part avec le déplacement.
    attend = _conforme(attend, mention_a_domicile=True)
    assert attend.circuit == "D" and attend.porte_deplacement
    assert attend.part_cpam + attend.part_payeur == D("88.37") + DEPLACEMENT_30_KM
    visite.refresh_from_db()
    assert not visite.mention_a_domicile_a_demander and visite.acte_porteur_id == attend.pk
    assert sum((a.part_cpam + a.part_payeur for a in Acte.objects.filter(visite=visite)),
               D("0")) == D("277.49")


def test_d90_bascule_vers_le_payeur_le_deplacement_suit(creer_acte, creer_patient, lieu):
    attend = creer_acte(creer_patient(lieu), **EN_ATTENTE)
    creer_acte(creer_patient(lieu))
    attend = _relire(attend)
    attend.bascule_payeur_decidee = True
    attend = enregistrer_acte(attend)
    assert attend.circuit == "F" and attend.porte_deplacement
    assert attend.part_payeur == D("88.37") + DEPLACEMENT_30_KM


def test_d90_dotation_globale_mention_jamais_demandee(creer_acte, creer_patient, creer_lieu):
    from apps.referentiels.models import ModeFacturation

    for mode in (ModeFacturation.ETABLISSEMENT_PAR_PATIENT, ModeFacturation.ETABLISSEMENT_MENSUEL):
        lieu = creer_lieu(mode=mode)
        actes = [creer_acte(creer_patient(lieu)) for _ in range(3)]
        visite = Visite.objects.get(lieu=lieu)
        assert visite.mention_a_domicile_a_demander is False
        assert all(_relire(a).circuit in ("A", "B") for a in actes)
        assert visite.acte_porteur_id == actes[0].pk
        assert total_visite(visite) == D("277.49")


def test_d90_case_cochee_garde_la_priorite(creer_acte, creer_patient, lieu):
    premier = creer_acte(creer_patient(lieu))
    coche = creer_acte(creer_patient(lieu), deplacement_choisi=True, **EN_ATTENTE)
    visite = Visite.objects.get()
    # C'est au médecin du patient coché qu'on demande la mention : il porte en attendant.
    assert visite.acte_porteur_id == visite.acte_porteur_prevu_id == coche.pk
    assert _relire(coche).porte_deplacement and not _relire(premier).porte_deplacement


# --- D11 : la case choisit le porteur ----------------------------------------------------


def test_case_cochee_prioritaire_sur_la_mention_a_domicile(creer_acte, creer_patient, lieu):
    avec_mention = creer_acte(creer_patient(lieu), mention_a_domicile=True)
    coche = creer_acte(creer_patient(lieu), deplacement_choisi=True)
    visite = Visite.objects.get()
    assert visite.acte_porteur_id == coche.pk
    assert _relire(coche).porte_deplacement
    assert not _relire(avec_mention).porte_deplacement
    # Décocher rend la main au choix automatique.
    _cocher(coche, False)
    assert Visite.objects.get().acte_porteur_id == avec_mention.pk


def test_cocher_un_acte_decoche_les_autres_de_la_visite(creer_acte, creer_patient, lieu):
    premier = creer_acte(creer_patient(lieu), deplacement_choisi=True)
    second = creer_acte(creer_patient(lieu))
    assert Visite.objects.get().acte_porteur_id == premier.pk
    _cocher(second)
    assert not _relire(premier).deplacement_choisi
    assert _relire(second).deplacement_choisi
    assert Acte.objects.filter(visite=Visite.objects.get(), deplacement_choisi=True).count() == 1
    assert Visite.objects.get().acte_porteur_id == second.pk


def test_case_cochee_sur_un_acte_en_attente_refusee(creer_acte, creer_patient, lieu):
    # Une ordonnance de la visite porte « à domicile » : D10 (sans elle, D90 s'applique).
    porteur = creer_acte(creer_patient(lieu), mention_a_domicile=True)
    attente = creer_acte(creer_patient(lieu), deplacement_choisi=True, **EN_ATTENTE)
    assert attente.deplacement_choisi and not attente.porte_deplacement
    assert Visite.objects.get().acte_porteur_id == porteur.pk
    # L'ordonnance arrive : la case cochée reprend la main.
    attente = _relire(attente)
    attente.etat_ordonnance = EtatOrdonnance.CONFORME
    attente.zone_ald_ordonnance = ZoneALDOrdonnance.HORS_ALD
    attente = enregistrer_acte(attente)
    assert attente.porte_deplacement
    assert not _relire(porteur).porte_deplacement


def test_acte_fige_porteur_garde_le_deplacement_malgre_la_case(creer_acte, creer_patient, lieu):
    fige = creer_acte(creer_patient(lieu))
    Acte.objects.filter(pk=fige.pk).update(fige_le=timezone.now())
    coche = creer_acte(creer_patient(lieu), deplacement_choisi=True)
    assert _relire(fige).porte_deplacement
    assert not coche.porte_deplacement
    assert Visite.objects.get().acte_porteur_id == fige.pk


def test_acte_annule_ne_porte_pas_le_deplacement_meme_coche(creer_acte, creer_patient, lieu):
    autre = creer_acte(creer_patient(lieu))
    annule = creer_acte(creer_patient(lieu), deplacement_choisi=True,
                        realisation=Realisation.ANNULE)
    assert not annule.porte_deplacement
    assert Visite.objects.get().acte_porteur_id == autre.pk


def test_recalcul_idempotent_avec_la_case(creer_acte, creer_patient, lieu):
    creer_acte(creer_patient(lieu))
    coche = creer_acte(creer_patient(lieu), deplacement_choisi=True)
    avant = list(Acte.objects.order_by("pk").values())
    recalculer_visite(coche.visite)
    assert list(Acte.objects.order_by("pk").values()) == avant


def test_changer_de_visite_retire_la_case(creer_acte, creer_patient, lieu):
    from datetime import date

    acte = creer_acte(creer_patient(lieu), deplacement_choisi=True)
    acte = _relire(acte)
    acte.date = date(2026, 3, 2)
    acte = enregistrer_acte(acte)
    assert not acte.deplacement_choisi


# --- Écran de la visite ---------------------------------------------------------------------


def _champ(client, acte, champ, valeur=None):
    donnees = {} if valeur is None else {f"acte-{acte.pk}-{champ}": valeur}
    return client.post(reverse("actes:champ_acte", args=[acte.pk, champ]), donnees, **HX)


def _entete(html: str) -> str:
    entete = re.search(r'<header class="visite-entete".*?</header>', html, re.S).group(0)
    return html_texte.unescape(entete).replace(" ", " ")


def test_ecran_interrupteur_et_en_tete(connecte, creer_acte, creer_patient, lieu):  # noqa: F811
    premier = creer_acte(creer_patient(lieu))
    second = creer_acte(creer_patient(lieu))
    page = connecte.get(reverse("actes:visite", args=[premier.visite_id])).content.decode()
    assert page.count("Facturer le déplacement (IK/IF) sur ce patient") >= 2
    assert f'id="ed-actes-acte-{second.pk}-deplacement_choisi"' in page
    assert "choisi automatiquement" in _entete(page)

    reponse = _champ(connecte, second, "deplacement_choisi", "on")
    assert reponse.status_code == 200
    html = reponse.content.decode()
    assert "Enregistré ✓" in html
    entete = _entete(html)
    assert f'data-porteur="{second.pk}"' in entete and "choisi par vous" in entete
    # L'interrupteur de l'autre acte est rafraîchi hors bande, décoché.
    autre = re.search(rf'<div hx-swap-oob="true" class="champ[^"]*" '
                      rf'id="champ-actes-acte-{premier.pk}-deplacement_choisi">.*?</div>', html, re.S)
    assert autre and "checked" not in autre.group(0)
    assert Journal.objects.filter(action="deplacement_porteur", objet_id=second.visite_id).exists()
    assert Journal.objects.filter(action="modification", objet_id=second.pk,
                                  detail__champ="deplacement_choisi").exists()


def test_ecran_message_de_refus_sur_un_acte_en_attente(connecte, creer_acte, creer_patient,  # noqa: F811
                                                       lieu):
    porteur = creer_acte(creer_patient(lieu), mention_a_domicile=True)
    attente = creer_acte(creer_patient(lieu), **EN_ATTENTE)
    reponse = _champ(connecte, attente, "deplacement_choisi", "on")
    assert reponse.status_code == 200
    html = reponse.content.decode()
    assert ("Cet acte attend son ordonnance : le déplacement ne peut pas être facturé dessus "
            "pour l'instant.") in html_texte.unescape(html)
    assert f'data-porteur="{porteur.pk}"' in _entete(html)
    assert _relire(attente).deplacement_choisi


def test_ecran_tous_en_attente_deplacement_a_venir(connecte, creer_acte, creer_patient,  # noqa: F811
                                                   lieu):
    acte = creer_acte(creer_patient(lieu), mention_a_domicile=True, **EN_ATTENTE)
    page = connecte.get(reverse("actes:visite", args=[acte.visite_id])).content.decode()
    entete = _entete(page)
    assert "en attente : tous les actes attendent leur ordonnance" in entete
    assert "déplacement à venir : 12,38 €" in entete
    assert 'data-deplacement-en-attente="oui"' in entete
    # Le total n'inclut pas le déplacement à venir.
    assert "88,37 €" in re.search(r'class="fait-total".*?</div>', entete, re.S).group(0)


def test_acte_fige_case_non_modifiable(connecte, creer_acte, creer_patient, lieu):  # noqa: F811
    acte = creer_acte(creer_patient(lieu))
    Acte.objects.filter(pk=acte.pk).update(fige_le=timezone.now())
    assert _champ(connecte, acte, "deplacement_choisi", "on").status_code == 409
    with pytest.raises(ValidationError):
        _cocher(acte)


def test_ecran_d90_deplacement_facture_au_retour_de_l_ordonnance(connecte, creer_acte,  # noqa: F811
                                                                 creer_patient, lieu):
    """D90 à l'écran : l'en-tête ne propose plus de cocher un autre patient ; le
    déplacement sera facturé avec l'acte qui attend son ordonnance."""
    attend = creer_acte(creer_patient(lieu), **EN_ATTENTE)
    creer_acte(creer_patient(lieu))
    page = connecte.get(reverse("actes:visite", args=[attend.visite_id])).content.decode()
    entete = _entete(page)
    assert "facturé avec cet acte au retour de l'ordonnance" in entete
    assert "choisi automatiquement" not in entete and "cochez" not in entete
    assert attend.patient.reference in entete
    alertes = html_texte.unescape(re.search(r'<div class="visite-alertes".*?</div>', page,
                                            re.S).group(0))
    assert "le déplacement sera facturé avec cet acte au retour de l'ordonnance" in alertes
    # Retour de l'ordonnance avec la mention : plus de message d'attente.
    _conforme(attend, mention_a_domicile=True)
    entete = _entete(connecte.get(reverse("actes:visite", args=[attend.visite_id]))
                     .content.decode())
    assert "au retour de l'ordonnance" not in entete
