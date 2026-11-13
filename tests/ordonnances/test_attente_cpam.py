"""Ordonnance de régularisation reçue mais pas encore recevable : l'acte garde une issue.

Depuis la décision D20, une ordonnance corrigée datée après le bilan est acceptée par
défaut : ce cas n'apparaît plus. Ces tests figent l'ancien comportement, toujours en
place pour qui repasse le réglage à « non » (fixture ``reglage_non``, automatique).

(brief §6.3 « Date de la nouvelle ordonnance », « Point de vigilance sur la date »,
« Suivi », « Réception » ; §7 phrase sous le tableau des circuits, contrôle des
ordonnances règle 2 ; §14 première question). Données fictives, envois en simulation."""
from datetime import date

import pytest
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from apps.actes.models import Acte
from apps.documents import envois
from apps.documents.models import Envoi
from apps.facturation.models import Creance, Debiteur
from apps.ordonnances import demandes, services
from apps.ordonnances.models import (
    DemandeMedecin,
    Ordonnance,
    ParametresOrdonnances,
    StatutDemande,
    Verdict,
)
from apps.referentiels.models import ALD
from apps.socle.models import Journal, Tache
from regles.demandes_medecin import ActionDemande
from regles.ordonnances import NonConformite
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import IMAGE, renseigner

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}
DATE_REGULARISATION = date(2026, 3, 16)
CHAMP = "regularisation_posterieure_acceptee"


def _acte(acte) -> Acte:
    return Acte.objects.get(pk=acte.pk)


def _total(acte):
    return acte.montant_acte + acte.indemnite_forfaitaire + acte.indemnite_kilometrique


def _changer(champ, valeur):
    parametres = ParametresOrdonnances.charger()
    setattr(parametres, champ, valeur)
    parametres.full_clean()
    parametres.save()
    return parametres


@pytest.fixture(autouse=True)
def reglage_non(db):
    """Réglage « accepter une ordonnance datée après le bilan » remis à « non » avant
    toute ordonnance (mise à jour directe : rien à recontrôler)."""
    ParametresOrdonnances.charger()
    ParametresOrdonnances.objects.filter(pk=ParametresOrdonnances.PK_UNIQUE).update(
        regularisation_posterieure_acceptee=False)


@pytest.fixture
def regularisations(horloge, creer_lieu, creer_patient, creer_acte, ordonnance_controlee,
                    medecin, utilisateur):  # noqa: F811
    """N actes du même médecin (un lieu chacun), ordonnance sans signature ; un seul
    courrier, envoyé le 02/03 ; le 16/03, le médecin renvoie pour chacun une ordonnance de
    régularisation datée du jour où il la rédige, contrôlée avec le réglage par défaut."""

    def _faire(n=1):
        actes = []
        for _ in range(n):
            patient = creer_patient(creer_lieu())
            acte = creer_acte(patient, prescripteur=medecin)
            ordonnance_controlee(patient, actes=[acte], prescripteur=medecin,
                                 signature_presente=False)
            actes.append(acte)
        (demande,) = demandes.preparer_demandes(utilisateur)
        envoi = demandes.preparer_envoi(demande, utilisateur)
        envois.expedier(envois.confirmer(envoi, utilisateur))
        demandes.synchroniser_envois()
        horloge.avancer(days=14)
        nouvelles = []
        for point in demande.points.filter(actif=True).order_by("pk"):
            nouvelle = demandes.recevoir_ordonnance_corrigee(
                point, IMAGE + f" regularisation {point.pk}".encode(),
                nom=f"regularisation-{point.pk}.png", date_ordonnance=DATE_REGULARISATION,
                utilisateur=utilisateur)
            renseigner(nouvelle)
            services.controler(nouvelle, utilisateur)
            nouvelles.append(Ordonnance.objects.get(pk=nouvelle.pk))
        return ([_acte(a) for a in actes], nouvelles, DemandeMedecin.objects.get(pk=demande.pk))

    return _faire


# --- (a) Réglage remis à « non » : en attente de la CPAM, avec une issue ---------------------------


def test_regularisation_en_attente_de_la_cpam_proposition_jamais_automatique(
        regularisations, utilisateur, horloge):  # noqa: F811
    assert ParametresOrdonnances.charger().regularisation_posterieure_acceptee is False
    (acte,), (nouvelle,), demande = regularisations()
    assert nouvelle.verdict == Verdict.NON_CONFORME
    assert nouvelle.non_conformites == [NonConformite.DATE_POSTERIEURE_A_L_ACTE.value]
    assert acte.circuit == "E"
    assert services.motifs_attente_cpam(acte) == (NonConformite.DATE_POSTERIEURE_A_L_ACTE,)
    # La demande au médecin reste close : il a répondu.
    assert demande.statut == StatutDemande.ORDONNANCE_RECUE
    assert not demande.points.filter(actif=True).exists()

    cle = services.cle_tache_regularisation(acte.pk)
    tache = Tache.objects.get(cle=cle)
    assert tache.ouverte and tache.type == Tache.Type.ORDONNANCE
    assert tache.libelle.startswith(
        "Ordonnance de régularisation reçue : en attente de la décision de la CPAM")
    assert acte.patient.nom.lower() not in tache.libelle.lower()
    assert tache.url_cible == reverse("ordonnances:fiche", args=[nouvelle.pk])
    # Une seule tâche d'ordonnance ouverte pour l'acte.
    assert not Tache.objects.get(cle=services.cle_tache_ordonnance(acte.pk)).ouverte

    envois_avant = Envoi.objects.count()
    # Proposée dès la réception… et toujours là au second délai (02/03 + 30 jours).
    for jour in (date(2026, 3, 16), date(2026, 3, 20), date(2026, 4, 1), date(2026, 4, 15)):
        (due,) = demandes.actions_dues(jour)
        assert due.attente_cpam and due.acte.pk == acte.pk
        assert due.action is ActionDemande.PROPOSER_FACTURE_TOTALE
        assert due.demande.pk == demande.pk and due.tache.pk == tache.pk
        assert due.date_due == DATE_REGULARISATION and due.envoi is None
    # Aucune relance au médecin, rien à lui redemander, aucune bascule automatique.
    assert Envoi.objects.count() == envois_avant
    demande.refresh_from_db()
    assert demande.envoi_relance_id is None and demande.statut == StatutDemande.ORDONNANCE_RECUE
    assert demandes.preparer_demandes(utilisateur) == []
    assert Tache.objects.filter(cle=cle).count() == 1
    acte = _acte(acte)
    assert acte.circuit == "E" and not acte.bascule_payeur_decidee
    assert not Creance.objects.filter(acte=acte).exists()

    # Sur confirmation de l'utilisatrice : circuit F, créance du montant total au payeur.
    with pytest.raises(ValueError):
        demandes.basculer_vers_payeur(acte, None)
    acte = demandes.basculer_vers_payeur(acte, utilisateur)
    assert acte.circuit == "F" and acte.part_payeur == _total(acte)
    assert {c.debiteur: c.montant for c in Creance.objects.filter(acte=acte)} == {
        Debiteur.PAYEUR: _total(acte)}
    assert not Tache.objects.get(cle=cle).ouverte
    assert demandes.actions_dues(date(2026, 4, 16)) == []
    with pytest.raises(demandes.DemandeInvalide):
        demandes.basculer_vers_payeur(acte, utilisateur)


def test_ecrans_attente_cpam_et_bascule_sur_confirmation(connecte, monkeypatch,  # noqa: F811
                                                         regularisations):
    monkeypatch.setattr("apps.socle.middleware.maintenant", timezone.now)
    (acte,), (nouvelle,), demande = regularisations()
    url_bascule = reverse("ordonnances:basculer_acte", args=[acte.pk])

    fiche = connecte.get(reverse("ordonnances:fiche", args=[nouvelle.pk])).content.decode()
    assert "En attente de la décision de la CPAM" in fiche
    assert escape("datée après l'acte : recevable seulement si la CPAM accepte les "
                  "régularisations") in fiche
    assert reverse("ordonnances:parametres") in fiche and url_bascule in fiche
    assert "ne correspond plus aux paramètres" not in fiche

    liste = connecte.get(reverse("ordonnances:demandes")).content.decode()
    assert "En attente de la CPAM" in liste and url_bascule in liste
    detail = connecte.get(reverse("ordonnances:demande", args=[demande.pk])).content.decode()
    assert url_bascule in detail

    confirmation = connecte.get(url_bascule)
    assert confirmation.status_code == 200 and "Je confirme" in confirmation.content.decode()
    assert _acte(acte).circuit == "E"
    assert connecte.post(url_bascule).status_code == 422
    assert _acte(acte).circuit == "E"
    reponse = connecte.post(url_bascule, {"confirmation": "oui"})
    assert reponse.status_code == 302
    assert reponse["Location"] == reverse("ordonnances:fiche", args=[nouvelle.pk])
    assert _acte(acte).circuit == "F" and _acte(acte).bascule_payeur_decidee
    # Plus en attente : la proposition disparaît, l'URL refuse.
    connecte.post(url_bascule, {"confirmation": "oui"})
    assert "Proposer la facture totale" not in connecte.get(
        reverse("ordonnances:demandes")).content.decode()


def test_bascule_refusee_pour_un_acte_qui_n_attend_pas_la_cpam(connecte, lieu,  # noqa: F811
                                                               creer_patient, creer_acte,
                                                               ordonnance_controlee):
    acte = creer_acte(creer_patient(lieu))
    ordonnance_controlee(acte.patient, actes=[acte], signature_presente=False)
    assert _acte(acte).circuit == "E" and not services.en_attente_cpam(_acte(acte))
    connecte.post(reverse("ordonnances:basculer_acte", args=[acte.pk]), {"confirmation": "oui"})
    assert _acte(acte).circuit == "E"


# --- (b) Le paramètre change : recontrôle sans nouvelle saisie --------------------------------


def test_parametre_change_par_l_edition_en_ligne_recontrole_et_debloque(
        connecte, monkeypatch, regularisations):  # noqa: F811
    monkeypatch.setattr("apps.socle.middleware.maintenant", timezone.now)
    (acte,), (nouvelle,), _ = regularisations()
    cases_avant = {c: getattr(nouvelle, c) for c in ("signature_presente", "zone_ald",
                                                      "libelle_conforme", "mention_a_domicile")}
    assert services.prevoir_recontrole(CHAMP, True) == 1
    page = connecte.get(reverse("ordonnances:parametres")).content.decode()
    assert "1 ordonnance(s) seront recontrôlées" in page

    url = reverse("ordonnances:parametre", args=[CHAMP])
    reponse = connecte.post(url, {CHAMP: "on"}, **HX)
    assert reponse.status_code == 200
    assert "1 ordonnance(s) recontrôlée(s), 1 acte(s) débloqué(s)" in reponse.content.decode()

    nouvelle.refresh_from_db()
    assert nouvelle.verdict == Verdict.CONFORME
    assert {c: getattr(nouvelle, c) for c in cases_avant} == cases_avant  # aucune saisie
    acte = _acte(acte)
    assert acte.circuit == "D"
    assert acte.part_cpam > 0 and acte.part_payeur > 0
    assert acte.part_cpam + acte.part_payeur == _total(acte)
    assert {c.debiteur: c.montant for c in Creance.objects.filter(acte=acte)} == {
        Debiteur.CPAM: acte.part_cpam, Debiteur.PAYEUR: acte.part_payeur}
    assert not Tache.objects.get(cle=services.cle_tache_regularisation(acte.pk)).ouverte
    assert not Tache.objects.filter(cle=services.cle_tache_ordonnance(acte.pk),
                                    statut=Tache.Statut.A_FAIRE).exists()
    assert demandes.actions_dues() == []

    entree = Journal.objects.get(action="parametre_controle_modifie")
    assert entree.detail == {
        "champ": CHAMP, "ancienne": False, "nouvelle": True, "ordonnances_recontrolees": 1,
        "actes_debloques": 1, "actes_remis_en_attente": 0, "echecs": 0,
    }
    assert entree.utilisateur is not None
    patient = acte.patient
    for ligne in Journal.objects.all():
        texte = f"{ligne.action} {ligne.detail}".lower()
        assert patient.nom.lower() not in texte and patient.prenom.lower() not in texte

    # Second enregistrement identique : rien de plus.
    journal_avant = Journal.objects.count()
    assert connecte.post(url, {CHAMP: "on"}, **HX).status_code == 200
    assert Journal.objects.count() == journal_avant
    _changer(CHAMP, True)
    assert Journal.objects.count() == journal_avant
    # Le service lui-même ne recontrôle plus rien.
    assert services.ordonnances_dependantes(CHAMP, False, True) == []
    assert services.recontroler_apres_changement_de_parametre(
        CHAMP, False, True).ordonnances == ()
    assert services.prevoir_recontrole(CHAMP, False) == 1  # le retour, lui, recontrôlerait


def test_retour_a_false_actes_factures_intacts_les_autres_retournent_en_attente(
        regularisations, horloge):
    (facture, libre), (o_facture, o_libre), _ = regularisations(2)
    parametres = _changer(CHAMP, True)
    (recontrole,) = parametres._recontroles
    assert set(recontrole.ordonnances) == {o_facture.pk, o_libre.pk}
    assert set(recontrole.actes_debloques) == {facture.pk, libre.pk}
    assert _acte(facture).circuit == "D" and _acte(libre).circuit == "D"

    Acte.objects.filter(pk=facture.pk).update(fige_le=horloge())  # déjà facturé
    champs = ("circuit", "montant_acte", "part_cpam", "part_payeur", "etat_ordonnance",
              "fige_le", "bascule_payeur_decidee")
    acte_avant = Acte.objects.filter(pk=facture.pk).values(*champs).get()
    ordonnance_avant = Ordonnance.objects.filter(pk=o_facture.pk).values(
        "verdict", "non_conformites", "controles", "controlee_le").get()

    parametres = _changer(CHAMP, False)
    (recontrole,) = parametres._recontroles
    assert recontrole.ordonnances == (o_libre.pk,)
    assert recontrole.actes_remis_en_attente == (libre.pk,)
    assert recontrole.actes_debloques == ()
    assert Acte.objects.filter(pk=facture.pk).values(*champs).get() == acte_avant
    assert Ordonnance.objects.filter(pk=o_facture.pk).values(
        "verdict", "non_conformites", "controles", "controlee_le").get() == ordonnance_avant
    libre = _acte(libre)
    assert libre.circuit == "E" and services.en_attente_cpam(libre)
    assert Tache.objects.filter(cle=services.cle_tache_regularisation(libre.pk),
                                statut=Tache.Statut.A_FAIRE).count() == 1
    assert not services.en_attente_cpam(_acte(facture))


def test_acte_deja_bascule_vers_le_payeur_n_est_pas_debloque(regularisations, utilisateur):  # noqa: F811
    (acte,), (nouvelle,), _ = regularisations()
    acte = demandes.basculer_vers_payeur(acte, utilisateur)
    assert acte.circuit == "F"
    assert services.prevoir_recontrole(CHAMP, True) == 0

    parametres = _changer(CHAMP, True)
    (recontrole,) = parametres._recontroles
    assert recontrole.ordonnances == () and recontrole.actes_debloques == ()
    acte = _acte(acte)
    assert acte.circuit == "F" and acte.bascule_payeur_decidee
    nouvelle.refresh_from_db()
    assert nouvelle.verdict == Verdict.NON_CONFORME
    assert not services.verdict_perime(nouvelle)  # on n'invite pas à défaire la bascule


def test_ordonnance_du_jour_refusee_puis_acceptee(lieu, creer_patient, creer_acte,
                                                  ordonnance_controlee):
    _changer("ordonnance_du_jour_acceptee", False)
    acte = creer_acte(creer_patient(lieu))
    ordonnance, _ = ordonnance_controlee(acte.patient, actes=[acte],
                                         date_ordonnance=acte.date)
    acte = _acte(acte)
    assert services.motifs_attente_cpam(acte) == (NonConformite.DATE_DU_JOUR_DE_L_ACTE,)
    (due,) = demandes.actions_dues()
    assert due.attente_cpam and due.demande is None  # aucune demande au médecin

    parametres = _changer("ordonnance_du_jour_acceptee", True)
    (recontrole,) = parametres._recontroles
    assert recontrole.ordonnances == (ordonnance.pk,) and recontrole.actes_debloques == (acte.pk,)
    assert _acte(acte).circuit == "D"


# --- (3) Fiche : « à recontrôler » quand le verdict ne suit plus les paramètres --------------


def test_fiche_a_recontroler_quand_le_verdict_ne_suit_plus_les_parametres(
        connecte, lieu, creer_patient, ordonnance_controlee):  # noqa: F811
    # Ordonnance reçue avant la visite (sans acte) : non recontrôlée d'office.
    patient = creer_patient(lieu, ald=ALD.INCONNUE)
    ordonnance, resultat = ordonnance_controlee(patient, zone_ald="ald")
    assert resultat.question_ald
    url = reverse("ordonnances:fiche", args=[ordonnance.pk])
    assert "ne correspond plus aux paramètres" not in connecte.get(url).content.decode()

    _changer("ald_inconnue_suit_ordonnance", True)
    assert services.verdict_perime(ordonnance)
    page = connecte.get(url).content.decode()
    assert "ne correspond plus aux paramètres en vigueur" in page

    connecte.post(reverse("ordonnances:controler", args=[ordonnance.pk]))
    ordonnance.refresh_from_db()
    assert not ordonnance.question_ald
    assert "ne correspond plus aux paramètres" not in connecte.get(url).content.decode()
