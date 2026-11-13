"""Reprise du classeur de suivi des factures, sur un classeur FICTIF de même forme
(brief §6.6 « Reprise de l'existant », §12 lot 4, annexe F).

Aucun nom réel : le classeur est généré par ``apps.facturation.classeur_fictif``.
"""
import json
import logging
from datetime import date, datetime, timedelta, timezone as tz
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Color, PatternFill

from apps.facturation import reprise
from apps.facturation.classeur_fictif import REFERENCE, generer, lignes_fictives
from apps.facturation.models import (
    Compteur,
    Creance,
    Facture,
    OrigineFacture,
    SerieNumero,
    StatutCreance,
    StatutFacture,
    StatutFeuilleSoins,
    TypeFacture,
)
from apps.facturation.numerotation import apercu_suivant
from apps.facturation.services import emettre, preparer_brouillons
from apps.paiements import rapprochement, soldes
from apps.paiements.models import LigneReleve
from apps.paiements.releves import importer_releve
from apps.referentiels.models import Contact, Lieu, Patient, RoleContact
from apps.relances import services as relances
from apps.relances.models import ParametresRelances, Relance, StatutRelance, SuiviRecouvrement
from apps.socle.models import Journal, Tache
from regles.relances import Decision, prochain_jour_d_envoi

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture(autouse=True)
def novembre(horloge):
    """Horloge simulée au jour de référence du classeur fictif."""
    horloge.instant = datetime(2026, 11, 12, 9, 0, tzinfo=tz.utc)
    return horloge


@pytest.fixture
def classeur(tmp_path):
    chemin = tmp_path / "classeur-fictif.xlsx"
    generer(chemin)
    return chemin


@pytest.fixture
def specs():
    return {s.numero: s for s in lignes_fictives(1)}


@pytest.fixture
def repris(classeur, utilisateur):
    return reprise.reprendre(classeur, utilisateur=utilisateur, aujourd_hui=REFERENCE)


def _lues(classeur):
    return {l.numero: l for l in reprise.lire(classeur, aujourd_hui=REFERENCE)}


def _facture(classeur, numero) -> Facture | None:
    ligne = _lues(classeur)[numero]
    if ligne.montant is None or ligne.date is None:
        return None
    return Facture.objects.filter(cle_origine=reprise.cle_origine(ligne)).first()


def _avec(specs, etiquette):
    return [s for s in specs.values() if etiquette in s.etiquettes]


def _dues(aujourd_hui):
    return {d.facture.pk: d for d in relances.relances_dues(aujourd_hui)}


# --- Critère du lot : le classeur fictif est repris avec ses statuts --------------------


def test_critere_lot4_classeur_repris_avec_ses_statuts(classeur, specs, repris):
    attendus = {a: [s for s in specs.values() if s.attendu == a]
                for a in ("terminee", "reprise", "payee", "ecartee")}
    # Totaux du rapport = contenu du classeur.
    assert repris.lues == len(specs) == 30
    assert repris.terminees == len(attendus["terminee"]) == 5
    assert repris.reprises == len(attendus["reprise"]) == 18
    assert repris.payees == len(attendus["payee"]) == 1
    assert repris.ecartees == len(attendus["ecartee"]) == 6
    assert repris.deja_reprises == 0
    assert repris.a_preciser == len([s for s in attendus["reprise"]
                                     if s.statut in ("sans_legende", "inconnu")]) == 6
    assert repris.total_repris == sum((s.total for s in attendus["reprise"]), D("0"))
    assert repris.par_statut == {
        statut: len([s for s in attendus["reprise"] if s.statut == statut])
        for statut in ("a_relancer", "relance_faite", "decede", "sans_legende", "inconnu")}
    assert Facture.objects.filter(origine=OrigineFacture.CLASSEUR).count() == 18
    assert sorted(f.numero for f in Facture.objects.filter(origine=OrigineFacture.CLASSEUR)) \
        == [f"REPRISE-{n:04d}" for n in range(1, 19)]

    for spec in specs.values():
        facture = _facture(classeur, spec.numero)
        if spec.attendu != "reprise":
            assert facture is None or spec.attendu == "ecartee" and "doublon" in spec.etiquettes, \
                spec.numero
            if spec.attendu == "ecartee":
                assert repris.filtrer(reprise.ECARTEE, spec.numero), spec.numero
            continue
        assert facture is not None, spec.numero
        assert facture.type == TypeFacture.REPRISE and facture.statut == StatutFacture.ENVOYEE
        assert facture.total == spec.total
        assert facture.date_emission == spec.date_facture
        assert timezone.localdate(facture.envoyee_le) == spec.date_facture
        assert not facture.lignes.exists() and facture.document is None
        (creance,) = facture.creances.all()
        assert creance.acte_id is None and creance.statut == StatutCreance.OUVERTE
        assert creance.montant == spec.total and creance.debiteur == "payeur"
        suivi = SuiviRecouvrement.objects.filter(facture=facture).first()
        relances_faites = Relance.objects.filter(facture=facture, statut=StatutRelance.ENVOYEE)
        if spec.statut == "a_relancer":
            assert not relances_faites.exists() and suivi is None
        elif spec.statut == "relance_faite":
            (relance,) = relances_faites
            assert relance.etape == "relance_1"
            assert timezone.localdate(relance.envoyee_le) == spec.date_relance
        else:
            assert suivi is not None and suivi.contestee, spec.numero
            assert relances.prochaine_action(facture, REFERENCE).decision \
                is Decision.SUSPENDUE_CONTESTATION
            cle = (relances.cle_deces(facture.pk) if spec.statut == "decede"
                   else reprise.cle_tache_preciser(facture.pk))
            assert Tache.objects.filter(cle=cle, statut=Tache.Statut.A_FAIRE).exists()
            # La tâche générique « contestée » est remplacée par la tâche explicite.
            assert not Tache.objects.filter(cle=relances.cle_contestation(facture.pk),
                                            statut=Tache.Statut.A_FAIRE).exists()
            if spec.statut in ("sans_legende", "inconnu"):
                assert any("à faire préciser" in l.motif
                           for l in repris.filtrer(reprise.AVERTISSEMENT, spec.numero))
            assert facture.patient.date_deces is None  # jamais inventée


def test_rouge_relance_1_proposee_a_la_bonne_date(classeur, specs, repris):
    for spec in specs.values():
        if spec.statut != "a_relancer" or spec.attendu != "reprise":
            continue
        facture = _facture(classeur, spec.numero)
        # Décision D41 : une relance due un dimanche est proposée le lundi.
        echeance_relance = prochain_jour_d_envoi(spec.date_facture + timedelta(days=30),
                                                 ParametresRelances.charger().vers_calendrier())
        if echeance_relance > spec.date_facture + timedelta(days=1):
            veille = echeance_relance - timedelta(days=1)
            assert facture.pk not in _dues(veille)
        due = _dues(echeance_relance)[facture.pk]
        assert due.code == "relance_1" and due.date_due == echeance_relance
        assert due.montant == spec.total


def test_orange_relance_2_proposee_ensuite(classeur, specs, repris):
    for spec in specs.values():
        if spec.statut != "relance_faite":
            continue
        facture = _facture(classeur, spec.numero)
        # Décisions D40 (dix jours au moins entre deux relances) et D41 (pas le dimanche).
        attendue = prochain_jour_d_envoi(
            max(spec.date_facture + timedelta(days=45), spec.date_relance + timedelta(days=10)),
            ParametresRelances.charger().vers_calendrier())
        assert facture.pk not in _dues(attendue - timedelta(days=1))
        due = _dues(attendue)[facture.pk]
        assert due.code == "relance_2" and due.date_due == attendue


def test_sans_couleur_et_couleur_inattendue_signalees(classeur, specs, repris):
    sans, inattendue = _avec(specs, "sans_couleur")[0], _avec(specs, "couleur_inattendue")[0]
    assert "couleur aucune" in " ".join(
        l.motif for l in repris.filtrer(reprise.AVERTISSEMENT, sans.numero))
    assert "couleur C9DAF8" in " ".join(
        l.motif for l in repris.filtrer(reprise.AVERTISSEMENT, inattendue.numero))
    lues = _lues(classeur)
    assert lues[sans.numero].statut == lues[inattendue.numero].statut == "inconnu"


# --- Irrégularités de l'annexe F -----------------------------------------------------------


def test_irregularites_lues(classeur, specs):
    lues = _lues(classeur)
    for etiquette in ("montant_virgule", "montant_barre", "montant_point", "date_texte",
                      "date_aa", "jj_mm"):
        for spec in _avec(specs, etiquette):
            ligne = lues[spec.numero]
            assert ligne.montant == spec.total, (etiquette, spec.numero)
            assert ligne.date == spec.date_facture, (etiquette, spec.numero)
    (barre,) = _avec(specs, "montant_barre")
    assert lues[barre.numero].montant_en_deux and lues[barre.numero].montant == D("88.37")
    for spec in _avec(specs, "relance_faite"):
        assert lues[spec.numero].date_relance == spec.date_relance
    (paye_ss,) = _avec(specs, "paye_ss")
    assert lues[paye_ss.numero].payee == "paye_assurance_maladie"
    for etiquette, motif in (("montant_illisible", "montant illisible"),
                             ("montant_barre_illisible", "« / »"),
                             ("date_illisible", "date illisible")):
        (spec,) = _avec(specs, etiquette)
        assert motif in lues[spec.numero].erreurs.get("montant", "") + \
            lues[spec.numero].erreurs.get("date", "")


def test_paye_ss_non_reprise_et_signalee(classeur, specs, repris):
    (spec,) = _avec(specs, "paye_ss")
    assert _facture(classeur, spec.numero) is None
    assert any("PAYE SS" in l.motif for l in repris.filtrer(reprise.AVERTISSEMENT, spec.numero))


def test_suffixes_1_et_2_deux_factures_du_meme_patient(classeur, specs, repris):
    une, deux = sorted(_avec(specs, "suffixe"), key=lambda s: s.patient)
    lues = _lues(classeur)
    assert (lues[une.numero].rang, lues[deux.numero].rang) == (1, 2)
    assert lues[une.numero].patient == lues[deux.numero].patient  # suffixe retiré
    f1, f2 = _facture(classeur, une.numero), _facture(classeur, deux.numero)
    assert f1.pk != f2.pk and f1.patient_id == f2.patient_id
    assert Patient.objects.filter(pk=f1.patient_id, nom="FICTIF-ECHO").exists()
    # Un seul payeur créé pour les deux, payeur par défaut, rattaché aux deux factures.
    assert f1.destinataire_id == f2.destinataire_id is not None
    assert f1.patient.payeur_par_defaut().pk == f1.destinataire_id


def test_email_absent_tache_payeur_et_email_present_payeur_lie(classeur, specs, repris):
    for spec in _avec(specs, "sans_email"):
        if spec.attendu != "reprise":
            continue
        facture = _facture(classeur, spec.numero)
        assert facture.destinataire_id is None
        assert Tache.objects.filter(cle=reprise.cle_tache_payeur(facture.patient_id),
                                    type=Tache.Type.COORDONNEES_MANQUANTES).exists()
    for spec in _avec(specs, "email"):
        facture = _facture(classeur, spec.numero)
        payeur = facture.destinataire
        assert payeur is not None and payeur.email == spec.email
        assert payeur.liens_patients.filter(patient=facture.patient, role=RoleContact.PAYEUR,
                                            payeur_par_defaut=True).exists()


def test_relance_sans_date_et_mention_dans_une_autre_colonne(classeur, specs, repris):
    (sans_date,) = _avec(specs, "relance_sans_date")
    assert any("sans date" in l.motif for l in repris.filtrer(reprise.AVERTISSEMENT,
                                                               sans_date.numero))
    (autre,) = _avec(specs, "relance_autre_colonne")
    relance = Relance.objects.get(facture=_facture(classeur, autre.numero))
    assert timezone.localdate(relance.envoyee_le) == autre.date_relance


def test_feuille_de_soins_et_attestation(classeur, specs, repris):
    (a_faire,) = _avec(specs, "feuille_a_faire")
    facture = _facture(classeur, a_faire.numero)
    assert facture.statut_feuille_soins == StatutFeuilleSoins.A_FAIRE
    hotel = next(s for s in specs.values() if s.patient.startswith("FICTIF-HOTEL"))
    facture = _facture(classeur, hotel.numero)
    assert facture.statut_feuille_soins == StatutFeuilleSoins.PAS_BESOIN
    assert "Attestation de droits selon le classeur : obtenue." in facture.note_reprise


def test_lieux_rapproches_ou_crees(classeur, specs, utilisateur):
    existant = Lieu.objects.create(nom_affichage="EHPAD Imaginaire du Lac", nom_simple="Lac")
    rapport = reprise.reprendre(classeur, utilisateur=utilisateur, aujourd_hui=REFERENCE)
    golf = next(s for s in specs.values() if s.patient.startswith("FICTIF-GOLF")
                and s.attendu == "reprise")
    assert _facture(classeur, golf.numero).patient.lieu_de_vie_id == existant.pk
    assert rapport.lieux_crees == 3  # Tilleuls, Domicile, Nouvelle Résidence Inventée


def test_homonymes_ligne_ecartee(classeur, specs, utilisateur):
    lieu = Lieu.objects.create(nom_affichage="Autre lieu fictif")
    for _ in range(2):
        Patient.objects.create(nom="FICTIF-GOLF", prenom="Gérard", lieu_de_vie=lieu)
    rapport = reprise.reprendre(classeur, utilisateur=utilisateur, aujourd_hui=REFERENCE)
    golf = next(s for s in specs.values() if s.patient.startswith("FICTIF-GOLF")
                and s.attendu == "reprise")
    assert any("plusieurs patients" in l.motif
               for l in rapport.filtrer(reprise.ECARTEE, golf.numero))
    assert _facture(classeur, golf.numero) is None


# --- Idempotence, simulation, transaction ---------------------------------------------------


def test_seconde_reprise_ne_cree_rien(classeur, repris, utilisateur):
    comptes = (Facture.objects.count(), Creance.objects.count(), Patient.objects.count(),
               Contact.objects.count(), Lieu.objects.count(), Relance.objects.count(),
               Tache.objects.count())
    seconde = reprise.reprendre(classeur, utilisateur=utilisateur, aujourd_hui=REFERENCE)
    assert seconde.reprises == 0 and seconde.deja_reprises == 18
    assert seconde.a_preciser == 6 and seconde.ecartees == 6
    assert (Facture.objects.count(), Creance.objects.count(), Patient.objects.count(),
            Contact.objects.count(), Lieu.objects.count(), Relance.objects.count(),
            Tache.objects.count()) == comptes


def test_simulation_n_ecrit_rien(classeur):
    journal = Journal.objects.count()
    rapport = reprise.reprendre(classeur, simulation=True, aujourd_hui=REFERENCE)
    assert rapport.simulation and rapport.reprises == 18
    assert "SIMULATION" in rapport.en_texte()
    assert not Facture.objects.exists() and not Patient.objects.exists()
    assert not Compteur.objects.exists() and not Tache.objects.exists()
    assert Journal.objects.count() == journal


def test_exception_au_milieu_ne_laisse_rien(classeur, utilisateur, monkeypatch):
    origine = reprise._Repreneur._creer_facture
    appels = []

    def creer(self, *args, **kwargs):
        appels.append(1)
        if len(appels) == 3:
            raise RuntimeError("panne simulée")
        return origine(self, *args, **kwargs)

    monkeypatch.setattr(reprise._Repreneur, "_creer_facture", creer)
    with pytest.raises(RuntimeError):
        reprise.reprendre(classeur, utilisateur=utilisateur, aujourd_hui=REFERENCE)
    assert not Facture.objects.exists() and not Patient.objects.exists()
    assert not Creance.objects.exists() and not Compteur.objects.exists()


# --- Série légale des numéros -----------------------------------------------------------


def test_serie_legale_non_touchee(classeur, repris, acte_d, utilisateur, faux_pdf):
    assert not Compteur.objects.filter(serie=SerieNumero.FACTURE).exists()
    assert Compteur.objects.get(serie=SerieNumero.REPRISE).dernier_numero == 18
    attendu = apercu_suivant(SerieNumero.FACTURE)
    (brouillon,) = preparer_brouillons(patient=acte_d.patient)
    facture = emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    assert facture.numero == attendu == "2026-0001"
    assert Compteur.objects.get(serie=SerieNumero.FACTURE).dernier_numero == 1


# --- Paiement d'une facture reprise ---------------------------------------------------------


def _ofx(jour, montant, libelle):
    return (
        "OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nCHARSET:1252\n\n"
        "<OFX>\n<BANKMSGSRSV1>\n<STMTTRNRS>\n<STMTRS>\n<BANKTRANLIST>\n"
        f"<STMTTRN>\n<TRNTYPE>CREDIT\n<DTPOSTED>{jour:%Y%m%d}\n<TRNAMT>{montant}\n"
        f"<FITID>R1\n<NAME>{libelle}\n</STMTTRN>\n"
        "</BANKTRANLIST>\n</STMTRS>\n</STMTTRNRS>\n</BANKMSGSRSV1>\n</OFX>\n"
    )


def test_facture_reprise_payee_par_rapprochement(classeur, specs, repris, utilisateur):
    une = next(s for s in _avec(specs, "suffixe") if s.patient.endswith("1"))
    facture = _facture(classeur, une.numero)
    assert soldes.solde_facture(facture) == D("35.35")
    assert relances.faits_de(facture).solde == D("35.35")
    importer_releve(_ofx(date(2026, 11, 10), "35.35", "VIR FICTIF-ECHO EDOUARD"),
                    nom="releve-fictif.ofx")
    (ligne,) = LigneReleve.objects.all()
    directes = [p for p in rapprochement.propositions(ligne) if p.type == "directe"]
    assert [c.facture_id for c in directes[0].creances] == [facture.pk]
    rapprochement.valider(ligne, directes[0], utilisateur)
    facture.refresh_from_db()
    (creance,) = facture.creances.all()
    assert creance.statut == StatutCreance.SOLDEE
    assert facture.statut == StatutFacture.PAYEE
    assert soldes.solde_facture(facture) == 0
    assert relances.faits_de(facture).solde == 0
    assert relances.prochaine_action(facture, date(2026, 12, 31)).decision is Decision.ARRETEE_PAYEE
    assert facture.pk not in _dues(date(2026, 12, 31))


@pytest.mark.xfail(strict=False, reason="Point ouvert : preparer_relance exige le PDF de la "
                   "facture pour une relance par e-mail ; une facture reprise n'en a pas.")
def test_relance_email_d_une_facture_reprise(classeur, specs, repris, utilisateur, cabinet,
                                             novembre):
    une = next(s for s in _avec(specs, "suffixe") if s.patient.endswith("1"))
    facture = _facture(classeur, une.numero)
    due = facture.date_emission + timedelta(days=30)
    novembre.instant = datetime(due.year, due.month, due.day, 9, 0, tzinfo=tz.utc)
    relance = relances.preparer_relance(facture, "relance_1", [facture.destinataire],
                                        utilisateur=utilisateur)
    assert relance.envois.exists()


# --- Confidentialité ------------------------------------------------------------------------


def test_aucun_nom_ni_email_dans_rapport_et_journaux(classeur, specs, utilisateur, caplog):
    caplog.set_level(logging.DEBUG)
    rapport = reprise.reprendre(classeur, utilisateur=utilisateur, aujourd_hui=REFERENCE)
    texte = rapport.en_texte()
    journal = json.dumps([[j.action, j.detail] for j in Journal.objects.all()],
                         ensure_ascii=False, default=str)
    libelles = " ".join(Tache.objects.values_list("libelle", flat=True))
    traces = caplog.text
    sensibles = set()
    for spec in specs.values():
        if spec.patient:
            sensibles.add(spec.patient.split()[0])  # NOM de famille fictif
        if spec.email:
            sensibles.add(spec.email)
    assert sensibles
    for valeur in sensibles:
        for lieu, contenu in (("rapport", texte), ("journal", journal), ("tâches", libelles),
                              ("journaux techniques", traces)):
            assert valeur.casefold() not in contenu.casefold(), (valeur, lieu)
    assert Journal.objects.filter(action="reprise_classeur").get().detail["factures"] == 18


# --- Couleurs, onglets ----------------------------------------------------------------------


def _cellule(fill):
    return SimpleNamespace(fill=fill)


@pytest.mark.parametrize("ecriture", ["FFD9EAD3", "00D9EAD3", "d9ead3", "D9EAD3", "ffd9ead3"])
def test_variantes_d_ecriture_d_une_couleur(ecriture):
    assert reprise.couleur_de(_cellule(PatternFill("solid", fgColor=ecriture))) \
        == ("termine", "D9EAD3")


def test_couleurs_de_theme_indexees_ou_absentes_inconnues():
    assert reprise.couleur_de(_cellule(PatternFill("solid", fgColor=Color(theme=4))))[0] == "inconnu"
    assert reprise.couleur_de(_cellule(PatternFill("solid", fgColor=Color(indexed=10))))[0] \
        == "inconnu"
    assert reprise.couleur_de(_cellule(PatternFill())) == ("inconnu", "aucune")
    for hexa, statut in (("FFFF0000", "a_relancer"), ("FFFF9900", "relance_faite"),
                         ("FFD9D2E9", "decede"), ("FFF4CCCC", "sans_legende"),
                         ("FFF3F4F6", "sans_legende"), ("FF00FF00", "inconnu")):
        assert reprise.couleur_de(_cellule(PatternFill("solid", fgColor=hexa)))[0] == statut


def test_couleur_lue_sur_la_premiere_cellule_non_vide(tmp_path):
    classeur = Workbook()
    feuille = classeur.active
    feuille.title = "Suivi factures"  # casse différente : reconnu
    feuille.append(["Patient", "Montant", "Date"])
    feuille.append([None, None, None])
    feuille.append(["FICTIF-TEST Paul", "35,35", "01/10/2026"])
    feuille["A3"].fill = PatternFill("solid", fgColor="FFFF0000")
    feuille["B3"].fill = PatternFill("solid", fgColor="FFD9EAD3")
    feuille.append([None, "61,85", "02/10/2026"])
    feuille["B4"].fill = PatternFill("solid", fgColor="FFFF9900")
    chemin = tmp_path / "mini.xlsx"
    classeur.save(chemin)
    lignes = reprise.lire(chemin, aujourd_hui=REFERENCE)
    assert [(l.numero, l.statut) for l in lignes] == [(3, "a_relancer"), (4, "relance_faite")]


def test_onglet_comptes_ignore_et_dit(repris):
    assert repris.onglets_ignores == ["COMPTES"]
    assert "Onglet « COMPTES » : non repris (remplacé par la vue des encaissements)" \
        in repris.en_texte()


def test_onglet_suivi_absent_erreur_claire(tmp_path):
    classeur = Workbook()
    classeur.active.title = "COMPTES"
    chemin = tmp_path / "sans-suivi.xlsx"
    classeur.save(chemin)
    with pytest.raises(reprise.ClasseurIllisible, match="SUIVI FACTURES.*absent"):
        reprise.reprendre(chemin)
    with pytest.raises(reprise.ClasseurIllisible, match="illisible"):
        (tmp_path / "pas-un-classeur.xlsx").write_text("texte", encoding="utf-8")
        reprise.lire(tmp_path / "pas-un-classeur.xlsx")


def test_colonne_indispensable_absente(tmp_path):
    classeur = Workbook()
    classeur.active.title = "SUIVI FACTURES"
    classeur.active.append(["Patient", "Résidence", "Date"])
    chemin = tmp_path / "sans-montant.xlsx"
    classeur.save(chemin)
    with pytest.raises(reprise.ClasseurIllisible, match="montant"):
        reprise.lire(chemin)


@pytest.mark.parametrize("valeur, attendu", [
    (35.35, D("35.35")), ("35,35", D("35.35")), ("35.35", D("35.35")),
    ("35,35 €", D("35.35")), ("1 234,50", D("1234.50")), ("35,35 / 53,02", D("88.37")),
    ("35,35/53,02", D("88.37")),
])
def test_lire_montant(valeur, attendu):
    assert reprise.lire_montant(valeur)[0] == attendu


@pytest.mark.parametrize("valeur", ["à voir", "35,35 / ?", "/", "", None, "35,355"])
def test_montant_illisible_jamais_devine(valeur):
    montant, _, motif = reprise.lire_montant(valeur)
    assert montant is None and motif


@pytest.mark.parametrize("valeur, attendu", [
    ("01/09/2026", date(2026, 9, 1)), ("01/09/26", date(2026, 9, 1)),
    ("18/09", date(2026, 9, 18)), ("15/12", date(2025, 12, 15)),
    (datetime(2026, 5, 4), date(2026, 5, 4)), ("2026-05-04", date(2026, 5, 4)),
])
def test_lire_date(valeur, attendu):
    assert reprise.lire_date(valeur, REFERENCE) == (attendu, "")


@pytest.mark.parametrize("valeur", ["début juin", "31/02/2026", "01/12/2026", "", None])
def test_date_illisible_ou_future_jamais_devinee(valeur):
    jour, motif = reprise.lire_date(valeur, REFERENCE)
    assert jour is None and motif


def test_relance_faite_et_separer_nom():
    assert reprise.lire_relance_faite("Relance faite (10/08)", REFERENCE) == (date(2026, 8, 10), True)
    assert reprise.lire_relance_faite("relance FAITE 3/1", REFERENCE) == (date(2026, 1, 3), True)
    assert reprise.lire_relance_faite("Relance faite", REFERENCE) == (None, True)
    assert reprise.lire_relance_faite("oui", REFERENCE) == (None, False)
    assert reprise.separer_nom("FICTIF-ECHO Édouard 2") == (
        "FICTIF-ECHO Édouard", "FICTIF-ECHO", "Édouard", 2)
    assert reprise.separer_nom("DE FICTIF Marie Claire") == (
        "DE FICTIF Marie Claire", "DE FICTIF", "Marie Claire", 0)


# --- Commandes ------------------------------------------------------------------------------


def test_commande_classeur_fictif_refuse_le_depot_hors_sorties(settings, tmp_path):
    with pytest.raises(CommandError, match="sorties"):
        call_command("classeur_fictif", str(settings.BASE_DIR / "classeur.xlsx"),
                     stdout=StringIO())
    sortie = StringIO()
    call_command("classeur_fictif", str(tmp_path / "c.xlsx"), stdout=sortie)
    assert (tmp_path / "c.xlsx").is_file() and "30 lignes" in sortie.getvalue()


def test_commande_reprendre_classeur_dry_run(classeur, tmp_path):
    sortie = StringIO()
    call_command("reprendre_classeur", str(classeur), "--dry-run",
                 "--rapport", str(tmp_path / "rapport.txt"), stdout=sortie)
    assert "SIMULATION" in sortie.getvalue()
    assert (tmp_path / "rapport.txt").read_text(encoding="utf-8").startswith(
        "Reprise du classeur de suivi des factures — SIMULATION")
    assert not Facture.objects.exists()
    with pytest.raises(CommandError, match="illisible"):
        call_command("reprendre_classeur", str(tmp_path / "absent.xlsx"), stdout=StringIO())


def test_migrations_facturation_a_jour():
    call_command("makemigrations", "facturation", "--check", "--dry-run", stdout=StringIO())
