"""Décisions de l'utilisateur du 14/11/2026 sur les relances et les envois, avec une
horloge simulée et des données fictives (noms inventés, adresses en « .invalid ») :

1. montant minimal des petites sommes : 20,00 € (migration 25 → 20) ;
2. relance due pour un destinataire sans e-mail ni portable : tâche « Trouver le
   téléphone ou l'e-mail de Mme … », une par personne ; sous le seuil, courrier payant
   seulement coché exprès ;
3. après un décès : déclaration de créance à la succession, une par succession (depuis
   la décision D91 du 15/11/2026 : par e-mail seul d'abord, puis le calendrier propre
   au notaire ; voir aussi test_decisions_15_novembre) ;
4. rien ne part vers une famille ou un établissement le dimanche ; les courriers aux
   médecins et les comptes rendus, si.

J0 = lundi 2 mars 2026.
"""
import html
import importlib
import re
from datetime import date, datetime, timedelta, timezone as tz

import pytest
from django.apps import apps as registre_apps
from django.urls import reverse

from apps.actes.models import Nomenclature, NoteSeance
from apps.documents import envois as service_envois
from apps.documents.models import CanalEnvoi, Envoi, StatutEnvoi
from apps.facturation import services as facturation
from apps.facturation.messages import euros
from apps.facturation.models import Facture, StatutFacture
from apps.referentiels import coordonnees
from apps.referentiels.models import Contact, ContactPatient, RoleContact, TypeContact
from apps.relances import services
from apps.relances.models import (
    DeclarationCreance,
    ParametresRelances,
    Relance,
    StatutRelance,
)
from apps.socle.models import Tache

from .conftest import CODE_BILAN, IBAN_FICTIF, NOTE_CLINIQUE, D, releve_neutre

pytestmark = pytest.mark.django_db

CONFIRME = {"confirmation": "on"}
DIMANCHE = 6  # J+6 = dimanche 8 mars 2026


@pytest.fixture(autouse=True)
def sans_verrouillage(monkeypatch):
    monkeypatch.setattr("apps.socle.middleware.delai_verrouillage", lambda: timedelta(days=3650))


@pytest.fixture(autouse=True)
def generateur(settings, pdf_relances):
    settings.RELANCES_GENERATEUR_PDF = pdf_relances
    return pdf_relances


@pytest.fixture
def connecte(client, utilisateur):
    client.force_login(utilisateur)
    return client


def _tache_payeur(contact):
    return Tache.objects.filter(cle=coordonnees.cle_payeur(contact.pk))


# --- 1. Montant minimal : 20,00 € --------------------------------------------------------------


def test_seuil_par_defaut_20_euros():
    assert ParametresRelances.charger().seuil_mise_en_demeure == D("20.00")
    assert ParametresRelances.charger().vers_calendrier().seuil_mise_en_demeure == D("20.00")


@pytest.mark.parametrize("avant, apres", [
    (D("25.00"), D("20.00")),   # ancien défaut provisoire : remplacé
    (D("30.00"), D("30.00")),   # réglé autrement à la main : gardé
    (D("8.32"), D("8.32")),
])
def test_migration_seuil_25_vers_20(avant, apres):
    parametres = ParametresRelances.charger()
    ParametresRelances.objects.filter(pk=parametres.pk).update(seuil_mise_en_demeure=avant)
    migration = importlib.import_module("apps.relances.migrations.0004_decisions_14_novembre")
    migration.seuil_a_20_euros(registre_apps, None)
    assert ParametresRelances.charger().seuil_mise_en_demeure == apres


# --- 2. Destinataire sans e-mail ni portable -----------------------------------------------------


@pytest.fixture
def payeur_sans_email(creer_contact):
    return creer_contact(email=False, portable=False)  # adresse postale seulement


@pytest.fixture
def deux_factures_sans_email(ancre, creer_acte, creer_patient, emettre_et_envoyer,
                             payeur_sans_email):
    """Deux patients, le même payeur (sans e-mail ni portable), deux factures à J0."""
    return [emettre_et_envoyer(creer_acte(creer_patient(payeur=payeur_sans_email)))
            for _ in range(2)]


def test_tache_trouver_le_telephone_une_seule_par_payeur(deux_factures_sans_email, horloge,
                                                       payeur_sans_email):
    payeur = payeur_sans_email
    horloge.jour(20)
    services.ouvrir_taches_decision()
    assert not _tache_payeur(payeur).filter(statut=Tache.Statut.A_FAIRE).exists()  # rien de dû
    horloge.jour(30)
    services.ouvrir_taches_decision()  # entretien périodique
    services.ouvrir_taches_coordonnees()
    coordonnees.verifier_tout()
    (tache,) = _tache_payeur(payeur)
    assert tache.ouverte and tache.libelle == f"Trouver le téléphone ou l'e-mail de Mme {payeur.nom}"
    lien = reverse("referentiels:contact", args=[payeur.pk])
    assert tache.url_cible.startswith(f"{lien}?retour=") and "relances/revue" in tache.url_cible
    assert tache.type == Tache.Type.COORDONNEES_MANQUANTES


@pytest.mark.parametrize("fermeture", ["email", "portable", "paiement", "arret", "annulation"])
def test_tache_trouver_se_ferme_seule(fermeture, ancre, creer_acte, creer_patient,
                                      emettre_et_envoyer, payeur_sans_email, horloge, payer,
                                      utilisateur):
    payeur = payeur_sans_email
    facture = emettre_et_envoyer(creer_acte(creer_patient(payeur=payeur)))
    horloge.jour(30)
    services.ouvrir_taches_coordonnees()
    tache = _tache_payeur(payeur).get(statut=Tache.Statut.A_FAIRE)
    if fermeture == "email":
        payeur.email = "trouve@exemple.invalid"
        payeur.save()
    elif fermeture == "portable":
        payeur.telephone_portable = "06 00 00 00 99"
        payeur.save()
    elif fermeture == "paiement":
        payer(facture, facture.total)
    elif fermeture == "arret":
        services.arreter_relances(facture, "", utilisateur)
    else:
        facturation.annuler_facture(facture, "Erreur de payeur (fictif)", utilisateur)
    tache.refresh_from_db()
    assert not tache.ouverte
    services.ouvrir_taches_coordonnees()
    coordonnees.verifier_tout()
    assert not _tache_payeur(payeur).filter(statut=Tache.Statut.A_FAIRE).exists()


def test_pas_de_doublon_avec_la_tache_de_coordonnees(ancre, creer_acte, creer_patient,
                                                      emettre_et_envoyer, creer_contact,
                                                      horloge):
    """Payeur devenu sans e-mail ni adresse : la tâche de coordonnées existante devient la
    tâche « Trouver le téléphone ou l'e-mail », sans en créer une seconde."""
    payeur = creer_contact()
    facture = emettre_et_envoyer(creer_acte(creer_patient(payeur=payeur)))
    Contact.objects.filter(pk=payeur.pk).update(email="", adresse_numero="", adresse_rue="",
                                                code_postal="", ville="")
    payeur.refresh_from_db()
    coordonnees.verifier_contact(payeur)
    (tache,) = _tache_payeur(payeur)
    assert tache.libelle == "Obtenir l'e-mail ou l'adresse postale d'un payeur"
    horloge.jour(30)
    services.ouvrir_taches_coordonnees()
    (tache,) = _tache_payeur(payeur)
    assert tache.ouverte and tache.libelle.startswith("Trouver le téléphone ou l'e-mail de Mme")
    assert facture.pk  # la facture reste suivie


def test_petite_somme_courrier_coche_expres(ancre, creer_acte, creer_patient,
                                             emettre_et_envoyer, payeur_sans_email, horloge,
                                             payer, pdf_relances, utilisateur):
    facture = emettre_et_envoyer(creer_acte(creer_patient(payeur=payeur_sans_email)))
    horloge.jour(20)
    payer(facture, D("20.00"))  # reste 15,35 € : petite somme
    horloge.jour(30)
    (due,) = services.relances_dues()
    assert due.petite_somme
    (propose,) = due.destinataires
    assert propose.sans_email and propose.courrier_possible  # la case est proposée
    with pytest.raises(services.AucunEnvoiPossible):  # non cochée : rien ne part
        services.preparer_relance(facture, "relance_1", [payeur_sans_email])
    assert not Relance.objects.exists()
    relance = services.preparer_relance(facture, "relance_1", [payeur_sans_email],
                                        canaux={payeur_sans_email.pk: ["courrier_simple"]},
                                        generer_pdf=pdf_relances)
    (envoi,) = relance.envois.all()
    assert envoi.canal == CanalEnvoi.COURRIER_SIMPLE and envoi.statut == StatutEnvoi.A_CONFIRMER
    services.valider_lot([relance], utilisateur)
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.simule


def test_petite_somme_courrier_coche_par_l_ecran(connecte, ancre, creer_acte, creer_patient,
                                                 emettre_et_envoyer, payeur_sans_email, horloge,
                                                 payer, utilisateur):
    facture = emettre_et_envoyer(creer_acte(creer_patient(payeur=payeur_sans_email)))
    horloge.jour(20)
    payer(facture, D("20.00"))
    horloge.jour(30)
    releve_neutre(utilisateur, horloge, "R30")
    page = html.unescape(connecte.get(f"{reverse('relances:revue')}?etape=4").content.decode())
    carte = re.search(rf'<article class="carte-relance" id="due-{facture.pk}">.*?</article>',
                      page, re.S).group(0)
    assert "Envoyer exceptionnellement par courrier (payant)" in carte
    base = {"relances_a_preparer": f"{facture.pk}:relance_1",
            f"dest_{facture.pk}": str(payeur_sans_email.pk)}
    connecte.post(reverse("relances:preparer"), base)
    assert not Relance.objects.exists()
    connecte.post(reverse("relances:preparer"),
                  {**base, f"canal_{facture.pk}_{payeur_sans_email.pk}": "courrier_simple"})
    relance = Relance.objects.get(facture=facture)
    assert [e.canal for e in relance.envois.all()] == [CanalEnvoi.COURRIER_SIMPLE]


def test_petite_somme_jamais_de_mise_en_demeure(facture, horloge, payer, traiter_jour):
    horloge.jour(20)
    payer(facture, D("20.00"))
    codes = []
    for n in range(21, 140):
        horloge.jour(n)
        codes += traiter_jour(facture)
    assert "mise_en_demeure" not in codes and codes[:3] == ["relance_1", "relance_2", "relance_3"]


# --- 3. Notaire : déclaration de créance à la succession -----------------------------------------


def _notaire(patient, *, email=True, adresse=True, portable=False):
    valeurs = {"type": TypeContact.NOTAIRE, "civilite": "Me", "nom": "Notairefictif",
               "prenom": "Paule"}
    if email:
        valeurs["email"] = "etude.notariale@exemple.invalid"
    if adresse:
        valeurs.update(adresse_numero="5", adresse_rue="place de l'Essai", code_postal="00200",
                       ville="Ville-Notaire")
    if portable:
        valeurs["telephone_portable"] = "06 00 00 00 77"
    contact = Contact.objects.create(**valeurs)
    ContactPatient.objects.create(patient=patient, contact=contact, role=RoleContact.NOTAIRE)
    return contact


@pytest.fixture
def succession(ancre, creer_acte, creer_patient, emettre_et_envoyer):
    """Un patient, deux factures dues (deux jours d'acte), décès le 20/03/2026."""
    patient = creer_patient()
    factures = []
    for jour in (date(2026, 2, 27), date(2026, 3, 1)):
        acte = creer_acte(patient, date=jour)
        NoteSeance.objects.create(acte=acte, texte=NOTE_CLINIQUE)
        factures.append(emettre_et_envoyer(acte))
    patient.date_deces = date(2026, 3, 20)
    patient.save()
    return patient, factures


def test_declaration_unique_par_email(succession, horloge, utilisateur, pdf_relances, cabinet):
    """Décision D91 (15/11/2026) : la déclaration part d'abord par e-mail seul ; le
    courrier vient ensuite, faute de réponse (voir test_decisions_15_novembre)."""
    patient, factures = succession
    notaire = _notaire(patient)
    horloge.jour(30)
    assert services.relances_dues() == []  # aucune relance avant la déclaration
    (due,) = services.declarations_dues()
    total = factures[0].total + factures[1].total
    assert set(due.factures) == set(factures) and due.total == total
    assert not due.petite_somme and due.courrier_possible
    declaration = services.preparer_declaration(patient, utilisateur=utilisateur,
                                                generer_pdf=pdf_relances)
    assert services.preparer_declaration(patient) == declaration  # une seule par succession
    assert DeclarationCreance.objects.count() == 1
    envois = {e.canal: e for e in declaration.envois.all()}
    assert set(envois) == {CanalEnvoi.EMAIL}
    assert all(e.statut == StatutEnvoi.A_CONFIRMER for e in envois.values())  # rien ne part
    email = envois[CanalEnvoi.EMAIL]
    # Décision D93 : la référence « NOM Prénom – n° de facture » dans l'objet.
    objet = (f"Déclaration de créance à la succession — {patient.reference} – "
             f"{factures[0].numero}, {factures[1].numero} — décès le 20/03/2026")
    assert email.objet == objet and email.adresse == notaire.email
    assert email.pieces.count() == 3  # la lettre et les deux factures

    lettre = html.unescape(pdf_relances.htmls[-1])
    for attendu in (objet, factures[0].numero, factures[1].numero, euros(total),
                    euros(factures[0].total),
                    "Camille Orthofictive", "Ville-Notaire".upper(), "Maître", "20/03/2026",
                    " ".join(IBAN_FICTIF[i:i + 4] for i in range(0, len(IBAN_FICTIF), 4)),
                    f"{patient.reference} – {factures[0].numero}, {factures[1].numero}"):
        assert attendu in lettre, attendu
    libelle_acte = Nomenclature.objects.get(code=CODE_BILAN).libelle
    for interdit in (NOTE_CLINIQUE, libelle_acte):
        assert interdit not in lettre and interdit not in email.corps

    declaration = services.valider_declaration(declaration, utilisateur, confirmation=True)
    assert declaration.statut == StatutRelance.ENVOYEE
    assert all(e.statut == StatutEnvoi.ENVOYE for e in declaration.envois.all())
    assert services.declarations_dues() == []
    assert services.faits_de(factures[0]).declaration_succession_le == date(2026, 4, 1)


def test_apres_la_declaration_le_calendrier_du_notaire(
        succession, horloge, utilisateur, pdf_relances, avancer_jusqua):
    """Décision D91 (15/11/2026) : après la déclaration, calendrier propre au notaire,
    plus rapide (valeurs par défaut : J+10, J+20, J+30, mise en demeure à J+40)."""
    patient, factures = succession
    notaire = _notaire(patient)
    horloge.jour(30)
    services.valider_declaration(services.preparer_declaration(patient, generer_pdf=pdf_relances),
                                 utilisateur, confirmation=True)
    horloge.jour(39)
    assert services.relances_dues() == []
    horloge.jour(40)  # déclaration (J+30) + 10 jours
    dues = services.relances_dues()
    assert {d.facture.pk for d in dues} == {f.pk for f in factures}
    for due in dues:
        assert due.code == "relance_1" and due.vers_succession
        assert [(d.contact, d.coche) for d in due.destinataires] == [(notaire, True)]
    n = avancer_jusqua(factures[0], "mise_en_demeure", depuis=40, jusqua=160)
    assert n == 70  # déclaration + 40 jours
    med = services.preparer_mise_en_demeure(factures[0], generer_pdf=pdf_relances)
    assert list(med.destinataires.all()) == [notaire]
    lettre = html.unescape(pdf_relances.htmls[-1])
    assert "<p>Maître,</p>" in lettre and "Madame, Monsieur" not in lettre
    copie = med.envois.get(canal=CanalEnvoi.EMAIL)
    assert copie.corps.startswith("Maître,")


def test_declaration_petite_somme_email_seul(succession, horloge, pdf_relances, utilisateur):
    patient, _ = succession
    _notaire(patient)
    parametres = ParametresRelances.charger()
    parametres.seuil_mise_en_demeure = D("500.00")  # le total devient une petite somme
    parametres.save()
    horloge.jour(30)
    (due,) = services.declarations_dues()
    assert due.petite_somme and due.courrier_possible and not due.courrier_expres_possible
    declaration = services.preparer_declaration(patient, generer_pdf=pdf_relances)
    assert [e.canal for e in declaration.envois.all()] == [CanalEnvoi.EMAIL]
    services.annuler_declaration(declaration, utilisateur)
    # D91 : avec un e-mail, la déclaration part par e-mail seul, même courrier demandé.
    declaration = services.preparer_declaration(patient, courrier=True, generer_pdf=pdf_relances)
    assert [e.canal for e in declaration.envois.all()] == [CanalEnvoi.EMAIL]


def test_declaration_sans_coordonnees_tache_et_rien_ne_part(succession, horloge, pdf_relances):
    patient, _ = succession
    notaire = _notaire(patient, email=False, adresse=False)
    horloge.jour(30)
    with pytest.raises(services.AucunEnvoiPossible):
        services.preparer_declaration(patient, generer_pdf=pdf_relances)
    assert not DeclarationCreance.objects.exists() and not Envoi.objects.filter(
        objet_type="relances.declarationcreance").exists()
    services.ouvrir_taches_decision()
    (tache,) = _tache_payeur(notaire)
    assert tache.ouverte
    assert tache.libelle == "Trouver le téléphone ou l'e-mail de Maître Notairefictif"


def test_declaration_par_l_ecran(connecte, succession, horloge, utilisateur):
    patient, _ = succession
    _notaire(patient)
    horloge.jour(30)
    releve_neutre(utilisateur, horloge, "R30")
    page = html.unescape(connecte.get(f"{reverse('relances:revue')}?etape=4").content.decode())
    assert "Déclarations de créance à la succession (1)" in page
    assert "la déclaration part par e-mail seul" in page
    assert "Envoyer aussi par courrier (payant)" not in page  # D91 : plus de courrier d'office
    reponse = connecte.post(reverse("relances:preparer_declaration", args=[patient.pk]), {})
    declaration = DeclarationCreance.objects.get()
    assert reponse["Location"] == reverse("relances:declaration", args=[declaration.pk])
    page = html.unescape(connecte.get(reponse["Location"]).content.decode())
    assert "Ce qui partira" in page and "Envoyer la déclaration" in page
    url = reverse("relances:valider_declaration", args=[declaration.pk])
    assert connecte.post(url, {}).status_code == 422  # sans la case : rien ne part
    connecte.post(url, CONFIRME)
    declaration.refresh_from_db()
    assert declaration.statut == StatutRelance.ENVOYEE


# --- 4. Pas d'envoi le dimanche -------------------------------------------------------------------


def test_facture_patient_refusee_le_dimanche(ancre, creer_acte, creer_patient, horloge,
                                             utilisateur, faux_pdf, connecte):
    horloge.jour(DIMANCHE)
    assert horloge.instant.date().weekday() == 6
    patient = creer_patient()
    creer_acte(patient)
    (brouillon,) = facturation.preparer_brouillons(patient=patient)
    facture = facturation.emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    envoi = facturation.preparer_envoi(facture)  # préparer reste possible : rien ne part
    with pytest.raises(service_envois.JourSansEnvoi,
                       match="Pas d'envoi le dimanche : rien n'est parti. Vous pourrez "
                             "l'envoyer lundi."):
        facturation.envoyer(facture, envoi, utilisateur)
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.A_CONFIRMER
    url = reverse("facturation:envoi", args=[facture.pk, envoi.pk])
    assert "Pas d'envoi le dimanche" in html.unescape(connecte.get(url).content.decode())
    reponse = connecte.post(reverse("facturation:confirmer_envoi", args=[facture.pk, envoi.pk]),
                            follow=True)
    assert "Pas d'envoi le dimanche : rien n'est parti" in html.unescape(
        reponse.content.decode())
    assert Facture.objects.get(pk=facture.pk).statut == StatutFacture.EMISE
    horloge.jour(DIMANCHE + 1)  # lundi
    facture = facturation.envoyer(facture, envoi, utilisateur)
    assert facture.statut == StatutFacture.ENVOYEE


def test_facture_d_etablissement_refusee_le_dimanche(creer_acte, utilisateur, faux_pdf,
                                                     cabinet, horloge):
    from apps.facturation import etablissements as etab
    from apps.referentiels.models import Patient

    from .test_etablissements import FEVRIER, _site

    lieu, entite = _site()
    resident = Patient.objects.create(nom="Residentdimanche", prenom="Fictif",
                                      date_naissance=date(1935, 1, 1), lieu_de_vie=lieu,
                                      entite_facturation=entite)
    creer_acte(resident, date=date(2026, 2, 24), carte_vitale=False)
    horloge.jour(DIMANCHE)
    (brouillon,) = etab.preparer_brouillons_etablissement(lieu, *FEVRIER)
    facture = facturation.emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    envoi = facturation.preparer_envoi(facture)
    with pytest.raises(service_envois.JourSansEnvoi, match="Pas d'envoi le dimanche"):
        facturation.envoyer(facture, envoi, utilisateur)
    assert Envoi.objects.get(pk=envoi.pk).statut == StatutEnvoi.A_CONFIRMER


def test_envoi_en_attente_attend_lundi(facture, horloge, utilisateur):
    """Une relance validée en semaine, restée en attente du réseau, ne part pas le
    dimanche : elle part le lundi (entretien périodique)."""
    horloge.jour(30)
    (due,) = services.relances_dues()
    relance = services.preparer_relance(facture, due.etape.code, due.destinataires_coches)
    (envoi,) = relance.envois.all()
    service_envois.confirmer(envoi, utilisateur)
    Envoi.objects.filter(pk=envoi.pk).update(statut=StatutEnvoi.EN_ATTENTE_RESEAU)
    horloge.jour(34)  # dimanche 5 avril
    assert horloge.instant.date().weekday() == 6
    assert service_envois.expedier_en_attente() == 0
    assert Envoi.objects.get(pk=envoi.pk).statut == StatutEnvoi.EN_ATTENTE_RESEAU
    with pytest.raises(service_envois.JourSansEnvoi,
                       match="Pas d'envoi le dimanche : cela partira lundi."):
        service_envois.expedier(envoi)
    horloge.jour(35)  # lundi
    assert service_envois.expedier_en_attente() == 1
    assert Envoi.objects.get(pk=envoi.pk).statut == StatutEnvoi.ENVOYE


@pytest.mark.parametrize("objet_type", ["ordonnances.demandemedecin", "bilans.bilan"])
def test_medecins_et_comptes_rendus_partent_le_dimanche(objet_type, horloge, utilisateur):
    medecin = Contact.objects.create(type=TypeContact.MEDECIN, nom="Medecinfictif",
                                     prenom="Jean", email="medecin@exemple.invalid")
    envoi = service_envois.preparer(canal=CanalEnvoi.EMAIL, destinataire=medecin,
                                    objet="Message fictif", corps="Texte fictif.")
    Envoi.objects.filter(pk=envoi.pk).update(objet_type=objet_type, objet_id=1)
    horloge.jour(DIMANCHE)
    envoi = service_envois.expedier(service_envois.confirmer(Envoi.objects.get(pk=envoi.pk),
                                                             utilisateur))
    assert envoi.statut == StatutEnvoi.ENVOYE
