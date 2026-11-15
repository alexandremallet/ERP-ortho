"""Décisions de l'utilisateur du 15/11/2026 sur le notaire (D91, D93), avec une horloge
simulée et des données fictives (noms inventés, adresses en « .invalid ») :

D91 — la déclaration de créance part d'abord par e-mail seul ; sans réponse du notaire
      notée au bout du délai réglé (7 jours), son courrier (une page) est proposé et ne
      part qu'après validation ; ensuite, les relances reprennent DE ZÉRO pour le
      notaire, selon son propre calendrier (J+10, J+20, J+30, mise en demeure à J+40),
      avec une nouvelle mise en demeure ;
D93 — l'objet de la déclaration porte la référence « NOM Prénom – n° de facture ».

J0 = lundi 2 mars 2026 (envoi des factures).
"""
import html
import importlib
import re
from datetime import date, timedelta

import pytest
from django.apps import apps as registre_apps
from django.urls import reverse

from apps.documents.models import CanalEnvoi, Envoi, StatutEnvoi
from apps.facturation.messages import euros
from apps.referentiels.models import Contact, ContactPatient, RoleContact, TypeContact
from apps.relances import messages as messages_relances
from apps.relances import services
from apps.relances.models import (
    OBJET_DECLARATION,
    OBJET_DECLARATION_14_NOVEMBRE,
    DeclarationCreance,
    ParametresRelances,
    Relance,
    StatutRelance,
    calendrier_notaire_defaut,
)

from .conftest import D, J0, releve_neutre

pytestmark = pytest.mark.django_db

CONFIRME = {"confirmation": "on"}
DECLARATION = 30   # J+30, mercredi 1er avril 2026 : la déclaration part par e-mail


@pytest.fixture(autouse=True)
def sans_verrouillage(monkeypatch):
    from datetime import timedelta as td

    monkeypatch.setattr("apps.socle.middleware.delai_verrouillage", lambda: td(days=3650))


@pytest.fixture(autouse=True)
def generateur(settings, pdf_relances):
    settings.RELANCES_GENERATEUR_PDF = pdf_relances
    return pdf_relances


@pytest.fixture
def connecte(client, utilisateur):
    client.force_login(utilisateur)
    return client


def _notaire(patient, *, email=True, adresse=True):
    valeurs = {"type": TypeContact.NOTAIRE, "civilite": "Me", "nom": "Notairefictif",
               "prenom": "Paule"}
    if email:
        valeurs["email"] = "etude.notariale@exemple.invalid"
    if adresse:
        valeurs.update(adresse_numero="5", adresse_rue="place de l'Essai", code_postal="00200",
                       ville="Ville-Notaire")
    contact = Contact.objects.create(**valeurs)
    ContactPatient.objects.create(patient=patient, contact=contact, role=RoleContact.NOTAIRE)
    return contact


@pytest.fixture
def succession(ancre, creer_acte, creer_patient, emettre_et_envoyer):
    """Un patient, deux factures dues (deux jours d'acte) envoyées à J0, décès le 20/03."""
    patient = creer_patient()
    factures = [emettre_et_envoyer(creer_acte(patient, date=jour))
                for jour in (date(2026, 2, 27), date(2026, 3, 1))]
    patient.date_deces = date(2026, 3, 20)
    patient.save()
    return patient, factures


def _declarer(patient, horloge, utilisateur, pdf_relances, jour=DECLARATION):
    horloge.jour(jour)
    declaration = services.preparer_declaration(patient, utilisateur=utilisateur,
                                                generer_pdf=pdf_relances)
    return services.valider_declaration(declaration, utilisateur, confirmation=True)


# --- D91 : d'abord par e-mail seul -------------------------------------------------------------


def test_declaration_par_email_seul_meme_avec_une_adresse(succession, horloge, utilisateur,
                                                         pdf_relances):
    patient, factures = succession
    _notaire(patient)
    horloge.jour(DECLARATION)
    (due,) = services.declarations_dues()
    assert not due.petite_somme and due.courrier_possible and not due.courrier_expres_possible
    declaration = services.preparer_declaration(patient, courrier=True,  # ignoré : e-mail
                                                generer_pdf=pdf_relances)
    assert [e.canal for e in declaration.envois.all()] == [CanalEnvoi.EMAIL]
    assert declaration.canaux == [CanalEnvoi.EMAIL.value]
    declaration = services.valider_declaration(declaration, utilisateur, confirmation=True)
    assert declaration.statut == StatutRelance.ENVOYEE
    assert declaration.reponse_recue_le is None and declaration.courrier_envoye_le is None


def test_notaire_sans_email_courrier_seulement_coche_expres(succession, horloge, pdf_relances):
    patient, _ = succession
    _notaire(patient, email=False)
    horloge.jour(DECLARATION)
    (due,) = services.declarations_dues()
    assert due.courrier_expres_possible
    with pytest.raises(services.AucunEnvoiPossible):
        services.preparer_declaration(patient, generer_pdf=pdf_relances)
    assert not DeclarationCreance.objects.exists()
    declaration = services.preparer_declaration(patient, courrier=True, generer_pdf=pdf_relances)
    assert [e.canal for e in declaration.envois.all()] == [CanalEnvoi.COURRIER_SIMPLE]


# --- D91 : courrier faute de réponse -------------------------------------------------------------


def test_courrier_propose_apres_7_jours_sans_reponse(succession, horloge, utilisateur,
                                                     pdf_relances):
    patient, factures = succession
    notaire = _notaire(patient)
    declaration = _declarer(patient, horloge, utilisateur, pdf_relances)
    assert ParametresRelances.charger().delai_courrier_declaration_jours == 7
    assert services.date_courrier_declaration(declaration) == (J0 + timedelta(days=37)).date()
    horloge.jour(DECLARATION + 6)
    assert services.courriers_declaration_dus() == []
    horloge.jour(DECLARATION + 7)
    (du,) = services.courriers_declaration_dus()
    assert du.declaration == declaration and du.total == factures[0].total + factures[1].total
    assert not du.petite_somme and du.courrier_possible and du.en_cours is None
    assert services.examiner().courriers_declaration == (du,)
    assert Envoi.objects.filter(canal=CanalEnvoi.COURRIER_SIMPLE).count() == 0  # rien d'office

    envoi = services.preparer_courrier_declaration(declaration, utilisateur=utilisateur,
                                                   generer_pdf=pdf_relances)
    assert envoi.canal == CanalEnvoi.COURRIER_SIMPLE and envoi.statut == StatutEnvoi.A_CONFIRMER
    assert envoi.destinataire == notaire
    (piece,) = envoi.pieces.all()  # une page : la lettre seule, sans les factures
    declaration.refresh_from_db()
    assert declaration.courrier_document == piece
    lettre = html.unescape(pdf_relances.htmls[-1])
    for attendu in (factures[0].numero, factures[1].numero, "Maître", "08/04/2026"):
        assert attendu in lettre, attendu
    assert services.preparer_courrier_declaration(declaration) == envoi  # pas de doublon

    with pytest.raises(services.ConfirmationRequise):
        services.valider_courrier_declaration(declaration, utilisateur, confirmation=False)
    declaration = services.valider_courrier_declaration(declaration, utilisateur,
                                                        confirmation=True)
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.simule
    assert declaration.courrier_envoye_le is not None
    assert services.courriers_declaration_dus() == []
    horloge.jour(DECLARATION + 20)
    assert services.courriers_declaration_dus() == []  # une seule fois


def test_reponse_du_notaire_le_courrier_n_est_plus_propose(succession, horloge, utilisateur,
                                                            pdf_relances):
    patient, _ = succession
    _notaire(patient)
    declaration = _declarer(patient, horloge, utilisateur, pdf_relances)
    horloge.jour(DECLARATION + 3)
    declaration = services.noter_reponse_du_notaire(declaration)
    assert declaration.reponse_recue_le == (J0 + timedelta(days=33)).date()
    horloge.jour(DECLARATION + 10)
    assert services.courriers_declaration_dus() == []
    with pytest.raises(services.EtapeNonDue):
        services.preparer_courrier_declaration(declaration, generer_pdf=pdf_relances)
    # Date plus ancienne gardée ; jamais dans le futur.
    services.noter_reponse_du_notaire(declaration, date(2026, 4, 2))
    assert DeclarationCreance.objects.get().reponse_recue_le == date(2026, 4, 2)
    with pytest.raises(ValueError):
        services.noter_reponse_du_notaire(declaration, date(2026, 12, 31))


def test_reponse_apres_preparation_annule_le_courrier(succession, horloge, utilisateur,
                                                       pdf_relances):
    patient, _ = succession
    _notaire(patient)
    declaration = _declarer(patient, horloge, utilisateur, pdf_relances)
    horloge.jour(DECLARATION + 7)
    envoi = services.preparer_courrier_declaration(declaration, generer_pdf=pdf_relances)
    services.noter_reponse_du_notaire(declaration, utilisateur=utilisateur)
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.ANNULE  # rien n'est parti


def test_reponse_avant_l_envoi_de_la_declaration_refusee(succession, horloge, pdf_relances):
    patient, _ = succession
    _notaire(patient)
    horloge.jour(DECLARATION)
    declaration = services.preparer_declaration(patient, generer_pdf=pdf_relances)
    with pytest.raises(services.ErreurRelance):
        services.noter_reponse_du_notaire(declaration)


def test_delai_du_courrier_parametre(succession, horloge, utilisateur, pdf_relances):
    patient, _ = succession
    _notaire(patient)
    parametres = ParametresRelances.charger()
    parametres.delai_courrier_declaration_jours = 3
    parametres.save()
    _declarer(patient, horloge, utilisateur, pdf_relances)
    horloge.jour(DECLARATION + 2)
    assert services.courriers_declaration_dus() == []
    horloge.jour(DECLARATION + 3)
    assert len(services.courriers_declaration_dus()) == 1


def test_courrier_jamais_propose_le_dimanche(succession, horloge, utilisateur, pdf_relances):
    """Délai de 3 jours, déclaration le jeudi J+31 : J+34 est un dimanche, le courrier
    est proposé le lundi."""
    patient, _ = succession
    _notaire(patient)
    parametres = ParametresRelances.charger()
    parametres.delai_courrier_declaration_jours = 3
    parametres.save()
    declaration = _declarer(patient, horloge, utilisateur, pdf_relances, jour=31)
    assert services.date_courrier_declaration(declaration) == (J0 + timedelta(days=35)).date()
    horloge.jour(34)
    assert horloge.instant.date().weekday() == 6
    assert services.courriers_declaration_dus() == []
    with pytest.raises(services.JourSansEnvoi):
        services.preparer_courrier_declaration(declaration, generer_pdf=pdf_relances)
    horloge.jour(35)
    assert len(services.courriers_declaration_dus()) == 1


def test_courrier_petite_somme_seulement_coche_expres(succession, horloge, utilisateur,
                                                      pdf_relances):
    patient, _ = succession
    _notaire(patient)
    declaration = _declarer(patient, horloge, utilisateur, pdf_relances)
    parametres = ParametresRelances.charger()
    parametres.seuil_mise_en_demeure = D("500.00")  # le total devient une petite somme
    parametres.save()
    horloge.jour(DECLARATION + 7)
    (du,) = services.courriers_declaration_dus()
    assert du.petite_somme
    with pytest.raises(services.AucunEnvoiPossible) as erreur:
        services.preparer_courrier_declaration(declaration, generer_pdf=pdf_relances)
    assert erreur.value.signalements[0]["motif"] == "payant_petite_somme"
    envoi = services.preparer_courrier_declaration(declaration, expres=True,
                                                   generer_pdf=pdf_relances)
    assert envoi.canal == CanalEnvoi.COURRIER_SIMPLE


def test_courrier_sans_adresse_impossible(succession, horloge, utilisateur, pdf_relances):
    patient, _ = succession
    _notaire(patient, adresse=False)
    declaration = _declarer(patient, horloge, utilisateur, pdf_relances)
    horloge.jour(DECLARATION + 7)
    (du,) = services.courriers_declaration_dus()
    assert not du.courrier_possible
    with pytest.raises(services.AucunEnvoiPossible):
        services.preparer_courrier_declaration(declaration, generer_pdf=pdf_relances)


def test_courrier_sans_objet_apres_paiement(succession, horloge, utilisateur, pdf_relances,
                                            payer):
    patient, factures = succession
    _notaire(patient)
    declaration = _declarer(patient, horloge, utilisateur, pdf_relances)
    horloge.jour(DECLARATION + 7)
    envoi = services.preparer_courrier_declaration(declaration, generer_pdf=pdf_relances)
    payer(factures[0], factures[0].total)
    assert len(services.courriers_declaration_dus()) == 1  # une facture reste due
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.A_CONFIRMER
    payer(factures[1], factures[1].total)
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.ANNULE
    assert services.courriers_declaration_dus() == []


def test_courrier_prepare_un_autre_jour_refait_a_la_date_du_jour(succession, horloge,
                                                                  utilisateur, pdf_relances):
    patient, _ = succession
    _notaire(patient)
    declaration = _declarer(patient, horloge, utilisateur, pdf_relances)
    horloge.jour(DECLARATION + 7)
    ancien = services.preparer_courrier_declaration(declaration, generer_pdf=pdf_relances)
    horloge.jour(DECLARATION + 8)
    declaration = services.valider_courrier_declaration(declaration, utilisateur,
                                                        confirmation=True,
                                                        generer_pdf=pdf_relances)
    ancien.refresh_from_db()
    assert ancien.statut == StatutEnvoi.ANNULE
    assert "09/04/2026" in html.unescape(pdf_relances.htmls[-1])
    assert declaration.courrier_envoye_le is not None


# --- D91 : les relances reprennent de zéro pour le notaire --------------------------------------


def test_relances_reprises_de_zero_avec_nouvelle_mise_en_demeure(facture, horloge, utilisateur,
                                                                  pdf_relances, traiter_jour):
    """La famille a reçu relances 1 à 3 et la mise en demeure ; après le décès et la
    déclaration (J+79, un mercredi), le notaire reçoit relance 1 (J+89), 2 (J+99),
    3 (J+109) puis une NOUVELLE mise en demeure (J+119), puis un rappel 30 jours après."""
    famille = []
    for n in range(0, 78):
        horloge.jour(n)
        famille += [(n, c) for c in traiter_jour(facture)]
    assert famille == [(30, "relance_1"), (45, "relance_2"), (60, "relance_3"),
                       (75, "mise_en_demeure")]
    patient = facture.patient
    patient.date_deces = (J0 + timedelta(days=76)).date()
    patient.save()
    notaire = _notaire(patient)
    horloge.jour(79)
    assert services.relances_dues() == []  # la déclaration d'abord
    _declarer(patient, horloge, utilisateur, pdf_relances, jour=79)
    vers_notaire = []
    for n in range(80, 151):
        horloge.jour(n)
        vers_notaire += [(n, c) for c in traiter_jour(facture)]
    assert vers_notaire == [(89, "relance_1"), (99, "relance_2"), (109, "relance_3"),
                            (119, "mise_en_demeure"), (149, "rappel")]
    notaire_relances = Relance.objects.filter(facture=facture, succession=True,
                                              statut=StatutRelance.ENVOYEE)
    assert notaire_relances.count() == 5
    assert all(list(r.destinataires.all()) == [notaire] for r in notaire_relances)
    meds = Relance.objects.filter(facture=facture, etape="mise_en_demeure",
                                  statut=StatutRelance.ENVOYEE).order_by("pk")
    assert [m.succession for m in meds] == [False, True]  # deux mises en demeure
    assert "<p>Maître,</p>" in html.unescape(pdf_relances.htmls[-1])  # la nouvelle lettre


def test_calendrier_du_notaire_par_defaut():
    parametres = ParametresRelances.charger()
    assert parametres.calendrier_notaire == calendrier_notaire_defaut()
    assert [(e["code"], e["jour"]) for e in parametres.calendrier_notaire] == [
        ("relance_1", 10), ("relance_2", 20), ("relance_3", 30), ("mise_en_demeure", 40)]
    calendrier = parametres.vers_calendrier()
    assert [e.jour for e in calendrier.succession.etapes] == [10, 20, 30, 40]
    assert calendrier.succession.rappel_periode_jours == 30
    assert calendrier.succession.ecart_minimal_jours == 10


def test_calendrier_du_notaire_modifiable_a_l_ecran(connecte):
    donnees = {}
    for code, jour in (("relance_1", 5), ("relance_2", 15), ("relance_3", 25),
                       ("mise_en_demeure", 35)):
        donnees.update({f"actif_{code}": "on", f"jour_{code}": str(jour),
                        f"canaux_{code}": ["email"]})
    reponse = connecte.post(reverse("relances:calendrier_notaire"), donnees)
    assert reponse.status_code == 302
    calendrier = ParametresRelances.charger().calendrier_notaire
    assert [e["jour"] for e in calendrier] == [5, 15, 25, 35]
    assert ParametresRelances.charger().calendrier[0]["jour"] == 30  # l'autre ne change pas
    donnees["jour_relance_2"] = "3"  # jours non croissants : refusé
    assert connecte.post(reverse("relances:calendrier_notaire"), donnees).status_code == 422
    page = html.unescape(connecte.get(reverse("relances:parametres")).content.decode())
    assert "Après un décès : relances au notaire" in page
    assert "Enregistrer le calendrier du notaire" in page
    assert "delai_courrier_declaration_jours" in page


# --- D93 : la référence dans l'objet --------------------------------------------------------------


def test_objet_de_la_declaration_porte_la_reference(succession, horloge, pdf_relances):
    patient, factures = succession
    _notaire(patient)
    horloge.jour(DECLARATION)
    declaration = services.preparer_declaration(patient, generer_pdf=pdf_relances)
    (email,) = declaration.envois.all()
    reference = f"{patient.reference} – {factures[0].numero}, {factures[1].numero}"
    assert email.objet == (f"Déclaration de créance à la succession — {reference} — décès "
                           "le 20/03/2026")
    assert reference in email.corps


class _Facture:
    def __init__(self, numero, reference=""):
        self.numero, self.reference_paiement = numero, reference


class _Patient:
    reference = "FICTIF Jeanne"


@pytest.mark.parametrize("numeros, attendu", [
    (["2026-0001"], "FICTIF Jeanne – 2026-0001"),
    (["2026-0001", "2026-0002"], "FICTIF Jeanne – 2026-0001, 2026-0002"),
    (["A", "B", "C"], "FICTIF Jeanne – A, B, C"),
    (["A", "B", "C", "D"], "FICTIF Jeanne – A, B, C et 1 autre"),
    (["A", "B", "C", "D", "E"], "FICTIF Jeanne – A, B, C et 2 autres"),
])
def test_reference_succession_lisible(numeros, attendu):
    factures = [_Facture(n, f"FICTIF Jeanne – {n}" if len(numeros) == 1 else "")
                for n in numeros]
    assert messages_relances.reference_succession(_Patient(), factures) == attendu


def test_objet_sans_reference_refuse():
    parametres = ParametresRelances.charger()
    parametres.objet_declaration = OBJET_DECLARATION_14_NOVEMBRE
    with pytest.raises(Exception, match="reference"):
        parametres.save()


@pytest.mark.parametrize("avant, apres", [
    (OBJET_DECLARATION_14_NOVEMBRE, OBJET_DECLARATION),
    ("Succession {defunt}", "Succession {defunt} — {reference}"),
    ("Créance {reference}", "Créance {reference}"),
])
def test_migration_objet_avec_reference(avant, apres):
    parametres = ParametresRelances.charger()
    ParametresRelances.objects.filter(pk=parametres.pk).update(objet_declaration=avant)
    migration = importlib.import_module("apps.relances.migrations.0005_decisions_15_novembre")
    migration.objet_avec_reference(registre_apps, None)
    assert ParametresRelances.charger().objet_declaration == apres


# --- Écrans ------------------------------------------------------------------------------------------


def test_revue_propose_le_courrier_puis_l_envoie(connecte, succession, horloge, utilisateur,
                                                 pdf_relances):
    patient, factures = succession
    _notaire(patient)
    declaration = _declarer(patient, horloge, utilisateur, pdf_relances)
    page = html.unescape(connecte.get(reverse("relances:declaration",
                                              args=[declaration.pk])).content.decode())
    assert "Le notaire a répondu" in page
    assert "le courrier vous sera proposé à partir du 08/04/2026" in page
    horloge.jour(DECLARATION + 7)
    releve_neutre(utilisateur, horloge, "R37")
    page = html.unescape(connecte.get(f"{reverse('relances:revue')}?etape=4").content.decode())
    assert "Notaires sans réponse : courrier à envoyer (1)" in page
    carte = re.search(rf'id="courrier-notaire-{declaration.pk}".*?</article>', page, re.S).group(0)
    assert "Préparer le courrier" in carte and euros(factures[0].total + factures[1].total) in carte
    reponse = connecte.post(reverse("relances:preparer_courrier_declaration",
                                    args=[declaration.pk]))
    assert reponse["Location"].startswith(reverse("relances:declaration", args=[declaration.pk]))
    envoi = services.courrier_en_cours(declaration)
    assert envoi is not None and envoi.statut == StatutEnvoi.A_CONFIRMER
    page = html.unescape(connecte.get(reverse("relances:declaration",
                                              args=[declaration.pk])).content.decode())
    assert "Envoyer le courrier" in page
    url = reverse("relances:valider_courrier_declaration", args=[declaration.pk])
    assert connecte.post(url, {}).status_code == 422  # sans la case : rien ne part
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.A_CONFIRMER
    connecte.post(url, CONFIRME)
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.ENVOYE
    assert DeclarationCreance.objects.get().courrier_envoye_le is not None


def test_bouton_le_notaire_a_repondu(connecte, succession, horloge, utilisateur, pdf_relances):
    patient, _ = succession
    _notaire(patient)
    declaration = _declarer(patient, horloge, utilisateur, pdf_relances)
    horloge.jour(DECLARATION + 2)
    reponse = connecte.post(reverse("relances:noter_reponse_notaire", args=[declaration.pk]))
    assert reponse.status_code == 302
    declaration.refresh_from_db()
    assert declaration.reponse_recue_le == (J0 + timedelta(days=32)).date()
    page = html.unescape(connecte.get(reverse("relances:declaration",
                                              args=[declaration.pk])).content.decode())
    assert "Réponse reçue" in page
    horloge.jour(DECLARATION + 7)
    assert services.courriers_declaration_dus() == []
