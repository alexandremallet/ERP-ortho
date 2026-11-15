"""Fiche de saisie Soins 2000 (brief §6.10, §12 lot 8, annexe A) — données fictives."""
from datetime import date
from decimal import Decimal

import pytest
from django.apps import apps as registre
from django.urls import get_resolver

from apps.actes.models import Acte
from apps.ordonnances import services as services_ordonnances
from apps.ordonnances.models import Ordonnance
from apps.referentiels.models import ALD, Patient
from apps.soins2000 import fiche
from apps.soins2000.forms import FiltreForm, RejetForm
from apps.soins2000.models import SaisieSoins2000
from apps.socle.models import Journal

from .conftest import ADELI, DATE_ACTE, DATE_ORDONNANCE, RPPS, renseigner

pytestmark = pytest.mark.django_db


def _valeurs(etape) -> dict:
    return {v.libelle: v for v in etape.valeurs}


# --- Critère du lot 8 : acte ALD à domicile, chaque valeur de l'annexe A, dans l'ordre ---


def test_critere_lot8_chaque_valeur_de_l_annexe_a_dans_l_ordre(acte_ald_domicile):
    acte = acte_ald_domicile
    patient = acte.patient
    medecin = acte.prescripteur
    ordonnance = services_ordonnances.ordonnance_courante(acte)
    etapes = fiche.etapes(acte)

    assert [e.numero for e in etapes] == list(range(1, 15))
    assert [e.geste for e in etapes] == [fiche.GESTES[n] for n in range(1, 15)]
    e = {etape.numero: etape for etape in etapes}

    # 1. Brancher le lecteur : aucune valeur.
    assert e[1].valeurs == []
    # 2. Code porteur CPS : jamais stocké.
    assert [v.texte for v in e[2].valeurs] == ["Aucune : le code n'est jamais stocké"]
    assert not any(v.copiable for v in e[2].valeurs)
    # 3. Nom, prénom, date de naissance.
    v3 = _valeurs(e[3])
    assert v3["Nom"].texte == patient.nom and v3["Nom"].copiable
    assert v3["Prénom"].texte == patient.prenom
    assert v3["Date de naissance"].texte == patient.date_naissance.strftime("%d/%m/%Y")
    # 4. Nom du prescripteur.
    assert _valeurs(e[4])["Prescripteur"].texte == medecin.nom
    # 5. Nom, prénom, ADELI, RPPS.
    v5 = _valeurs(e[5])
    assert (v5["Nom"].texte, v5["Prénom"].texte) == (medecin.nom, medecin.prenom)
    assert v5["ADELI"].texte == ADELI and v5["RPPS"].texte == RPPS
    # 6. Date de l'ordonnance ; 7. date de l'acte.
    assert _valeurs(e[6])["Prescrite le"].texte == "20/02/2026" == f"{DATE_ORDONNANCE:%d/%m/%Y}"
    assert _valeurs(e[7])["Début des actes"].texte == f"{DATE_ACTE:%d/%m/%Y}"
    # 8. Chemin de l'image déjà orientée : l'export, pas le scan d'origine.
    v8 = _valeurs(e[8])
    assert v8["Image de l'ordonnance"].texte == str(ordonnance.document_export.chemin_absolu)
    assert v8["Image de l'ordonnance"].copiable
    assert "Attention" not in v8
    # 9. ALD : oui ; 10. déplacement à facturer : oui.
    assert _valeurs(e[9])["Soins conformes au protocole ALD"].texte == "oui"
    assert _valeurs(e[10])["Domicile et facturer déplacement"].texte == "oui"
    # 11. 30 km aller-retour, 26 km facturés (abattement lu dans la grille de l'acte).
    v11 = _valeurs(e[11])
    assert v11["Plaine total A/R (km)"].texte == "30"
    assert v11["Km facturés attendus"].texte == "26"
    assert acte.grille.abattement_km == Decimal("4")
    # 12. « AMO 33,99 » et le libellé de la nomenclature.
    v12 = _valeurs(e[12])
    assert v12["Cotation"].texte == "AMO 33,99"
    assert v12["Libellé"].texte == acte.nomenclature.libelle
    # 13. Date de l'acte.
    assert _valeurs(e[13])["Date de la séance"].texte == f"{DATE_ACTE:%d/%m/%Y}"
    # 14. Carte présente : oui ; montant attendu pour contrôle.
    v14 = _valeurs(e[14])
    assert v14["Carte Vitale présente"].texte == "oui"
    assert v14["Consigne"].texte == fiche.CONSIGNE_CARTE
    # 88,37 € à 100 % (ALD) + IFD 2,50 € + IK 26 × 0,38 = 9,88 € : 100,75 €.
    assert acte.part_cpam == Decimal("100.75")
    assert v14["Part CPAM attendue"].texte.startswith("100,75")
    assert v14["Total acte + déplacement"].texte.startswith("100,75")
    # Aucune valeur manquante et rien ne manque.
    assert not any(v.manquante for etape in etapes for v in etape.valeurs)
    assert fiche.ce_qui_manque(acte) == []


def test_image_non_redressee_signalee(lieu, creer_patient, creer_acte, ordonnance_controlee,
                                      medecin_complet):
    patient = creer_patient(lieu)
    acte = creer_acte(patient, prescripteur=medecin_complet)
    ordonnance, _ = ordonnance_controlee(patient, actes=[acte], prescripteur=medecin_complet)
    acte.refresh_from_db()
    assert acte.circuit == "D"
    v8 = _valeurs(fiche.etapes(acte)[7])
    assert v8["Image de l'ordonnance"].texte == str(ordonnance.document.chemin_absolu)
    assert v8["Attention"].texte == "image non redressée"
    assert "Image non redressée pour l'import SCOR" in fiche.ce_qui_manque(acte)


def test_l_image_n_est_jamais_modifiee(acte_ald_domicile):
    ordonnance = services_ordonnances.ordonnance_courante(acte_ald_domicile)
    avant = [(d.chemin_absolu.read_bytes(), d.empreinte)
             for d in (ordonnance.document, ordonnance.document_export)]
    fiche.etapes(acte_ald_domicile)
    fiche.ce_qui_manque(acte_ald_domicile)
    apres = [(d.chemin_absolu.read_bytes(), d.empreinte)
             for d in (ordonnance.document, ordonnance.document_export)]
    assert avant == apres


# --- Sans ordonnance, sans carte ---------------------------------------------------------


def test_sans_ordonnance_la_fiche_s_arrete_apres_l_etape_3(lieu, creer_patient, creer_acte):
    acte = creer_acte(creer_patient(lieu))
    assert acte.circuit == "E" and acte.carte_vitale
    etapes = fiche.etapes(acte)
    assert [e.numero for e in etapes] == [1, 2, 3]
    note = etapes[-1].note
    assert fiche.MENTION_BROUILLON in note
    assert "acte en brouillon dans soins 2000, lié à la carte vitale" in note.lower()
    assert "les étapes 4 à 14 se feront à réception de l'ordonnance" in note
    # Décision D90 : carte lue, la facture attend, rien n'est télétransmis.
    assert note.startswith(fiche.MENTION_NE_PAS_TELETRANSMETTRE)
    assert "ne la télétransmettez pas" in note


def test_ordonnance_non_conforme_s_arrete_aussi_apres_l_etape_3(lieu, creer_patient, creer_acte,
                                                                ordonnance_controlee):
    patient = creer_patient(lieu)
    acte = creer_acte(patient)
    ordonnance_controlee(patient, actes=[acte], signature_presente=False)
    acte.refresh_from_db()
    assert acte.circuit == "E"
    assert [e.numero for e in fiche.etapes(acte)] == [1, 2, 3]


def test_d90_domicile_sans_mention_carte_lue_ne_pas_teletransmettre(
        creer_lieu, creer_patient, creer_acte, importer, medecin_complet):
    """Décision D90, domicile : l'ordonnance n'a pas la mention « à domicile » ; elle est
    demandée au médecin, l'acte attend en portant le déplacement. Carte Vitale lue : la
    fiche dit de ne pas télétransmettre. Au retour de l'ordonnance, saisie complète avec
    le déplacement."""
    from apps.referentiels.models import TypeLieu
    from apps.soins2000 import services as services_soins2000

    domicile = creer_lieu(type=TypeLieu.DOMICILE)
    patient = creer_patient(domicile)
    acte = creer_acte(patient, prescripteur=medecin_complet)
    initiale = importer(patient, actes=[acte], prescripteur=medecin_complet)
    renseigner(initiale, mention_a_domicile=False)
    services_ordonnances.controler(initiale)
    acte = Acte.objects.get(pk=acte.pk)
    assert acte.circuit == "E" and acte.porte_deplacement
    assert acte.indemnite_forfaitaire + acte.indemnite_kilometrique == Decimal("12.38")

    saisie = services_soins2000.synchroniser(acte)
    assert saisie.statut == "carte_lue_sans_ordonnance"
    assert fiche.ce_qui_manque(acte)[:2] == ["Ordonnance non conforme",
                                             fiche.MANQUE_MENTION_A_DOMICILE]
    etapes = fiche.etapes(acte)
    assert [e.numero for e in etapes] == [1, 2, 3]
    note = etapes[-1].note
    assert fiche.MENTION_NE_PAS_TELETRANSMETTRE in note
    assert fiche.MENTION_DEPLACEMENT_EN_ATTENTE in note

    # L'ordonnance revient avec la mention : prêt à facturer, déplacement compris.
    corrigee = importer(patient, actes=[acte], prescripteur=medecin_complet,
                        remplace=initiale, date_ordonnance=date(2026, 3, 9))
    renseigner(corrigee)
    services_ordonnances.controler(corrigee)
    acte = Acte.objects.get(pk=acte.pk)
    assert acte.circuit == "D" and acte.porte_deplacement
    assert services_soins2000.synchroniser(acte).statut == "pret_a_facturer"
    etapes = {e.numero: e for e in fiche.etapes(acte)}
    assert len(etapes) == 14
    assert _valeurs(etapes[10])["Domicile et facturer déplacement"].texte == "oui"
    assert fiche.MANQUE_MENTION_A_DOMICILE not in fiche.ce_qui_manque(acte)


def test_carte_absente_consigne_scor_a_l_etape_14(lieu, creer_patient, creer_acte,
                                                  ordonnance_controlee, medecin_complet):
    patient = creer_patient(lieu)
    acte = creer_acte(patient, carte_vitale=False, attestation_droits=True,
                      prescripteur=medecin_complet)
    ordonnance_controlee(patient, actes=[acte], prescripteur=medecin_complet)
    acte.refresh_from_db()
    assert acte.circuit == "D"
    v14 = _valeurs(fiche.etapes(acte)[13])
    assert v14["Carte Vitale présente"].texte == "non"
    assert v14["Consigne"].texte == "Cocher « SCOR -> le patient ne peut pas signer »"


def test_acte_non_porteur_du_deplacement(lieu, creer_patient, creer_acte, ordonnance_controlee,
                                         medecin_complet):
    actes = []
    for _ in range(2):
        patient = creer_patient(lieu)
        acte = creer_acte(patient, prescripteur=medecin_complet)
        ordonnance_controlee(patient, actes=[acte], prescripteur=medecin_complet)
        actes.append(Acte.objects.get(pk=acte.pk))
    porteur, autre = sorted(actes, key=lambda a: not a.porte_deplacement)
    assert porteur.porte_deplacement and not autre.porte_deplacement
    etapes = {e.numero: e for e in fiche.etapes(autre)}
    assert _valeurs(etapes[10])["Domicile et facturer déplacement"].texte == "non"
    assert _valeurs(etapes[11])["Indemnités kilométriques"].texte == fiche.MENTION_SANS_DEPLACEMENT


def test_km_factures_jamais_negatifs(creer_lieu, creer_patient, creer_acte, ordonnance_controlee,
                                     medecin_complet):
    lieu = creer_lieu(km=Decimal("3"))
    patient = creer_patient(lieu)
    acte = creer_acte(patient, prescripteur=medecin_complet)
    ordonnance_controlee(patient, actes=[acte], prescripteur=medecin_complet)
    acte.refresh_from_db()
    v11 = _valeurs(fiche.etapes(acte)[10])
    assert v11["Plaine total A/R (km)"].texte == "3"
    assert v11["Km facturés attendus"].texte == "0"


def test_valeur_manquante_signalee_a_renseigner(lieu, creer_patient, creer_acte,
                                                ordonnance_controlee, creer_medecin):
    medecin = creer_medecin(rpps=RPPS)  # sans ADELI
    patient = creer_patient(lieu)
    acte = creer_acte(patient, prescripteur=medecin)
    ordonnance_controlee(patient, actes=[acte], prescripteur=medecin)
    v5 = _valeurs(fiche.etapes(acte)[4])
    assert v5["ADELI"].texte == "à renseigner" and v5["ADELI"].manquante
    assert not v5["ADELI"].copiable
    assert v5["RPPS"].texte == RPPS
    # L'un des deux identifiants suffit.
    assert "ADELI ou RPPS du prescripteur" not in fiche.ce_qui_manque(acte)


# --- ce_qui_manque : table de cas -------------------------------------------------------


@pytest.fixture
def monter(creer_lieu, creer_patient, creer_acte, creer_medecin, ordonnance_controlee):
    """Monte un acte selon les options ; par défaut complet (rien ne manque)."""

    def _monter(*, km=Decimal("30"), naissance=True, prescripteur="complet",
                ordonnance="conforme", export=True):
        lieu = creer_lieu(km=km)
        patient = creer_patient(lieu)
        if not naissance:
            Patient.objects.filter(pk=patient.pk).update(date_naissance=None)
            patient.refresh_from_db()
        medecin = {
            "complet": lambda: creer_medecin(adeli=ADELI, rpps=RPPS),
            "rpps_seul": lambda: creer_medecin(rpps=RPPS),
            "adeli_seul": lambda: creer_medecin(adeli=ADELI),
            "sans_identifiant": lambda: creer_medecin(),
            "aucun": lambda: None,
        }[prescripteur]()
        acte = creer_acte(patient, prescripteur=medecin)
        if ordonnance != "absente":
            cases = {"signature_presente": False} if ordonnance == "non_conforme" else {}
            ordo, _ = ordonnance_controlee(patient, actes=[acte], prescripteur=medecin, **cases)
            if export:
                services_ordonnances.enregistrer_export(ordo, b"redressee fictive", nom="r.png")
        return Acte.objects.get(pk=acte.pk)

    return _monter


@pytest.mark.parametrize("options, attendu", [
    ({}, []),
    ({"ordonnance": "absente"}, ["Ordonnance absente"]),
    ({"ordonnance": "non_conforme"}, ["Ordonnance non conforme"]),
    ({"export": False}, ["Image non redressée pour l'import SCOR"]),
    ({"prescripteur": "sans_identifiant"}, ["ADELI ou RPPS du prescripteur"]),
    ({"prescripteur": "rpps_seul"}, []),
    ({"prescripteur": "adeli_seul"}, []),
    ({"prescripteur": "aucun"}, ["Prescripteur absent"]),
    ({"km": None}, ["Km aller-retour du lieu inconnus"]),
    ({"naissance": False}, ["Date de naissance du patient"]),
    ({"naissance": False, "prescripteur": "aucun", "ordonnance": "absente"},
     ["Date de naissance du patient", "Prescripteur absent", "Ordonnance absente"]),
])
def test_ce_qui_manque(monter, options, attendu):
    assert fiche.ce_qui_manque(monter(**options)) == attendu


def test_ald_a_preciser_signalee(lieu, creer_patient, creer_acte, ordonnance_controlee,
                                 medecin_complet):
    patient = creer_patient(lieu, ald=ALD.INCONNUE)
    acte = creer_acte(patient, prescripteur=medecin_complet)
    ordonnance_controlee(patient, actes=[acte], prescripteur=medecin_complet)
    acte.refresh_from_db()
    assert acte.circuit == "E"
    assert "ALD à préciser" in fiche.ce_qui_manque(acte)


def test_fichier_altere_signale(acte_ald_domicile):
    ordonnance = Ordonnance.objects.get(actes=acte_ald_domicile)
    ordonnance.document_export.chemin_absolu.write_bytes(b"autre contenu")
    assert "Image de l'ordonnance introuvable ou modifiée" in fiche.ce_qui_manque(acte_ald_domicile)
    v8 = _valeurs(fiche.etapes(acte_ald_domicile)[7])
    assert v8["Attention"].texte == fiche.MENTION_IMAGE_INVALIDE


# --- Code porteur CPS : jamais demandé, stocké ni journalisé ------------------------------


def _interdit(nom: str) -> bool:
    nom = nom.lower()
    morceaux = nom.replace("-", "_").split("_")
    return "cps" in nom or "code_porteur" in nom or "pin" in morceaux


def test_aucun_champ_de_modele_ne_porte_le_code_cps():
    for modele in registre.get_models():
        if not modele.__module__.startswith("apps."):
            continue
        for champ in modele._meta.get_fields():
            assert not _interdit(champ.name), f"{modele._meta.label}.{champ.name}"
    for champ in SaisieSoins2000._meta.get_fields():
        assert not _interdit(champ.name)


def test_aucun_champ_de_formulaire_ne_porte_le_code_cps():
    for form in (RejetForm(), FiltreForm(choix=[("x", "x")])):
        for nom in form.fields:
            assert not _interdit(nom)


def test_aucune_url_ne_porte_le_code_cps_ni_ne_supprime():
    from apps.soins2000 import urls

    for motif in urls.urlpatterns:
        assert not _interdit(motif.name)
        assert "supprim" not in str(motif.pattern) and "delete" not in str(motif.pattern)
    assert get_resolver()  # le routage se charge


def test_le_journal_ne_contient_rien_sur_le_code(acte_ald_domicile):
    fiche.etapes(acte_ald_domicile)
    for entree in Journal.objects.all():
        texte = f"{entree.action} {entree.detail}".lower()
        assert "cps" not in texte and "code_porteur" not in texte and "porteur" not in texte


def test_dates_au_format_francais(acte_ald_domicile):
    acte = Acte.objects.get(pk=acte_ald_domicile.pk)
    assert acte.date == date(2026, 3, 2)
    textes = [v.texte for e in fiche.etapes(acte) for v in e.valeurs]
    assert "02/03/2026" in textes and "2026-03-02" not in " ".join(textes)
