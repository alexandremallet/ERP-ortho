"""Décisions de l'utilisateur sur les relances (``docs/DECISIONS.md``, D40 à D46), avec
une horloge simulée et des données fictives :

- D42 : sous le montant minimal (20,00 € par défaut depuis le 14/11/2026), seulement l'e-mail et l'appel ;
- D43 : rappels sans fin ; c'est l'utilisatrice qui arrête (et peut reprendre) ;
- D44 : payeur sans e-mail → saisir ses coordonnées ou cocher exprès un courrier payant ;
- D45 : après un décès, relances suspendues jusqu'au notaire, puis adressées à lui ;
- D41 et D46 : écrans du dimanche, mise en demeure refaite à la date de l'envoi.

J0 = lundi 2 mars 2026.
"""
import html
import re
from datetime import date, timedelta

import pytest
from django.urls import reverse

from apps.documents.models import CanalEnvoi, Envoi, StatutEnvoi
from apps.facturation.models import StatutCreance
from apps.referentiels.models import Contact, ContactPatient, RoleContact, TypeContact
from apps.relances import services
from apps.relances.models import (
    DecisionFinale,
    ParametresRelances,
    Relance,
    StatutRelance,
    SuiviRecouvrement,
)
from apps.socle.models import Journal, Tache

from .conftest import D, creance_payeur, releve_neutre

pytestmark = pytest.mark.django_db

CONFIRME = {"confirmation": "on"}


@pytest.fixture(autouse=True)
def sans_verrouillage(monkeypatch):
    """L'horloge saute des semaines : la session ne se verrouille pas pour autant."""
    monkeypatch.setattr("apps.socle.middleware.delai_verrouillage", lambda: timedelta(days=3650))


@pytest.fixture(autouse=True)
def generateur(settings, pdf_relances):
    settings.RELANCES_GENERATEUR_PDF = pdf_relances
    return pdf_relances


@pytest.fixture
def connecte(client, utilisateur):
    client.force_login(utilisateur)
    return client


def _page(client, url, status=200) -> str:
    reponse = client.get(url)
    assert reponse.status_code == status, (url, reponse.status_code)
    return html.unescape(reponse.content.decode())


def _revue(client) -> str:
    return _page(client, f"{reverse('relances:revue')}?etape=4")


def _canaux_partis(facture) -> set[str]:
    return set(Envoi.objects.filter(objet_type="relances.relance",
                                    relances__facture=facture)
               .values_list("canal", flat=True))


# --- D42 et D43 : petite somme, rappels sans fin, arrêt par l'utilisatrice ----------------------


def test_petite_somme_relancee_gratuitement_sans_fin_jusqu_a_l_arret(
        facture, horloge, traiter_jour, payer, utilisateur):
    horloge.jour(20)
    payer(facture, D("20.00"))  # reste 15,35 € : sous le montant minimal de 20,00 €
    traitees = []
    for n in range(21, 200):
        horloge.jour(n)
        traitees += [(n, code) for code in traiter_jour(facture)]
    # Relance 3 sans courrier ; jamais de mise en demeure ; un rappel tous les 30 jours
    # (J+90 et J+181 sont des dimanches : lundi).
    assert traitees == [(30, "relance_1"), (45, "relance_2"), (60, "relance_3"),
                        (91, "rappel"), (121, "rappel"), (151, "rappel"), (182, "rappel")]
    assert _canaux_partis(facture) == {CanalEnvoi.EMAIL}  # ni courrier ni recommandé
    r3 = Relance.objects.get(facture=facture, etape="relance_3")
    assert not r3.envois.exists() and r3.tache_appel.type == Tache.Type.APPEL
    for relance in Relance.objects.filter(facture=facture, statut=StatutRelance.ENVOYEE):
        assert relance.montant == D("15.35")
    # Jamais d'abandon proposé, jamais de tâche de décision.
    assert services.decisions_dues() == []
    assert not Tache.objects.filter(cle__in=[services.cle_abandon(facture.pk),
                                             services.cle_decision(facture.pk)]).exists()

    # L'utilisatrice arrête les relances (motif facultatif) : plus rien, ensuite.
    horloge.jour(200)
    suivi = services.arreter_relances(facture, "", utilisateur)
    assert suivi.decision_finale == DecisionFinale.ABANDON
    assert suivi.motif_abandon == services.MOTIF_ARRET_PAR_DEFAUT
    assert creance_payeur(facture).statut == StatutCreance.ABANDONNEE
    for n in range(200, 400, 7):
        horloge.jour(n)
        assert traiter_jour(facture) == []


def test_petite_somme_aucun_moyen_payant_meme_choisi_a_la_main(facture, horloge, payer,
                                                               utilisateur, avancer_jusqua,
                                                               creer_contact):
    horloge.jour(20)
    payer(facture, D("20.00"))
    horloge.jour(30)
    (due,) = services.relances_dues()
    assert due.petite_somme and due.code == "relance_1"
    (propose,) = due.destinataires
    assert propose.canaux_possibles == ("email",) and propose.autres_canaux == ()
    relance = services.preparer_relance(facture, "relance_1", [facture.destinataire],
                                        canaux=["email", "courrier_simple"])
    assert [e.canal for e in relance.envois.all()] == ["email"]
    assert {"contact": facture.destinataire_id, "canal": "courrier_simple",
            "motif": "payant_petite_somme"} in relance.signalements
    services.valider_lot([relance], utilisateur)
    # Relance 3 : pas de courrier, ni proposé ni accepté.
    avancer_jusqua(facture, "relance_3", depuis=31)
    (due,) = services.relances_dues()
    assert [c.value for c in due.etape.canaux] == ["tache_appel"] and not due.envoi_prevu
    # Le payeur a un e-mail : aucune case « courrier exceptionnel » n'est proposée.
    assert not due.destinataires[0].sans_email
    assert "courrier_simple" not in due.destinataires[0].autres_canaux


def test_arreter_puis_reprendre_les_relances(facture, horloge, utilisateur, traiter_jour):
    horloge.jour(30)
    traiter_jour(facture)
    services.arreter_relances(facture, "Famille en difficulté (fictif)", utilisateur)
    with pytest.raises(services.DecisionInvalide):
        services.arreter_relances(facture, "", utilisateur)  # déjà arrêtées
    horloge.jour(45)
    assert services.relances_dues() == []
    suivi = services.reprendre_relances(facture, utilisateur)
    assert not suivi.decision_finale and not suivi.abandonnee_le
    assert creance_payeur(facture).statut == StatutCreance.OUVERTE
    (due,) = services.relances_dues()
    assert due.code == "relance_2"
    assert Journal.objects.filter(action="relances_reprises", objet_id=facture.pk).exists()
    with pytest.raises(services.DecisionInvalide):
        services.reprendre_relances(facture, utilisateur)  # pas arrêtées
    services.decider(facture, DecisionFinale.ACTION_EN_JUSTICE, "", utilisateur)
    with pytest.raises(services.DecisionInvalide):
        services.reprendre_relances(facture, utilisateur)  # une action en justice ne se reprend pas


def test_arreter_et_reprendre_par_les_ecrans(connecte, facture, horloge, utilisateur):
    url_fiche = reverse("facturation:facture", args=[facture.pk])
    fiche = _page(connecte, url_fiche)
    assert "Arrêter les relances de cette facture…" in fiche
    assert "Prochaine relance : Relance 1, à partir du 01/04/2026" in re.sub(r"<[^>]+>", "",
                                                                             fiche)

    url = reverse("relances:arreter", args=[facture.pk])
    page = _page(connecte, url)
    assert 'name="motif"' in page and 'name="confirmation"' in page
    assert connecte.post(url, {"motif": ""}).status_code == 422  # case non cochée
    assert not SuiviRecouvrement.objects.filter(facture=facture, decision_finale__gt="").exists()
    reponse = connecte.post(url, CONFIRME)  # motif facultatif
    assert reponse.status_code == 302 and reponse["Location"] == url_fiche + "#relances"
    fiche = _page(connecte, url_fiche)
    assert "Relances arrêtées." in fiche and "Reprendre les relances" in fiche
    assert "Arrêter les relances de cette facture…" not in fiche

    reponse = connecte.post(reverse("relances:reprendre", args=[facture.pk]))
    assert reponse.status_code == 302
    fiche = _page(connecte, url_fiche)
    assert "Arrêter les relances de cette facture…" in fiche
    assert creance_payeur(facture).statut == StatutCreance.OUVERTE

    # Depuis la revue, le lien ramène à la revue.
    horloge.jour(30)
    releve_neutre(utilisateur, horloge, "R30")
    revue = _revue(connecte)
    assert f'{url}?retour=revue' in revue
    reponse = connecte.post(url, {**CONFIRME, "retour": "revue"})
    assert reponse["Location"].startswith(reverse("relances:revue"))
    assert services.relances_dues() == []


# --- D44 : payeur sans e-mail --------------------------------------------------------------------


@pytest.fixture
def facture_sans_email(ancre, creer_acte, creer_patient, creer_contact, emettre_et_envoyer):
    return emettre_et_envoyer(creer_acte(creer_patient(payeur=creer_contact(email=False))))


def test_payeur_sans_email_deux_choix_et_jamais_de_courrier_d_office(
        connecte, facture_sans_email, horloge, utilisateur):
    facture = facture_sans_email
    payeur = facture.destinataire
    horloge.jour(30)
    releve_neutre(utilisateur, horloge, "R30")
    page = _revue(connecte)
    carte = re.search(rf'<article class="carte-relance" id="due-{facture.pk}">.*?</article>',
                      page, re.S).group(0)
    assert "Pas d'adresse e-mail pour" in carte
    lien = reverse("referentiels:contact", args=[payeur.pk])
    assert f'href="{lien}?retour=' in carte
    assert "Saisir son e-mail ou son numéro de portable" in carte
    case = re.search(r'<input type="checkbox" name="canal_[^"]*" value="courrier_simple"[^>]*>',
                     carte).group(0)
    assert "checked" not in case  # à cocher exprès
    assert "Envoyer exceptionnellement par courrier (payant)" in carte

    jeton = f"{facture.pk}:relance_1"
    base = {"relances_a_preparer": jeton, f"dest_{facture.pk}": str(payeur.pk)}
    reponse = connecte.post(reverse("relances:preparer"), base, follow=True)
    assert "n'a pas d'adresse e-mail" in html.unescape(reponse.content.decode())
    assert not Relance.objects.exists()  # rien d'office

    reponse = connecte.post(reverse("relances:preparer"),
                            {**base, f"canal_{facture.pk}_{payeur.pk}": "courrier_simple"})
    assert reponse.status_code == 302
    relance = Relance.objects.get(facture=facture)
    assert [e.canal for e in relance.envois.all()] == [CanalEnvoi.COURRIER_SIMPLE]


def test_payeur_sans_email_ni_adresse_seul_le_premier_choix(ancre, creer_acte, creer_patient,
                                                            creer_contact, emettre_et_envoyer,
                                                            horloge):
    payeur = creer_contact()
    facture = emettre_et_envoyer(creer_acte(creer_patient(payeur=payeur)))
    # Coordonnées perdues depuis l'envoi de la facture (adresse e-mail en erreur, déménagement).
    Contact.objects.filter(pk=payeur.pk).update(email="", adresse_numero="", adresse_rue="",
                                                code_postal="", ville="")
    payeur.refresh_from_db()
    horloge.jour(30)
    (propose,) = services.relances_dues()[0].destinataires
    assert propose.sans_email and not propose.courrier_possible
    with pytest.raises(services.AucunEnvoiPossible):
        services.preparer_relance(facture, "relance_1", [payeur])


# --- D45 : décès, notaire chargé de la succession ----------------------------------------------


def _notaire(patient, *, email=True):
    valeurs = {"type": TypeContact.NOTAIRE, "civilite": "Me", "nom": "Notairefictif",
               "prenom": "Paule", "adresse_numero": "5", "adresse_rue": "place de l'Essai",
               "code_postal": "00200", "ville": "Ville-Notaire"}
    if email:
        valeurs["email"] = "etude.notariale@exemple.invalid"
    contact = Contact.objects.create(**valeurs)
    ContactPatient.objects.create(patient=patient, contact=contact, role=RoleContact.NOTAIRE)
    return contact


def test_deces_suspend_puis_relances_au_notaire(facture, horloge, utilisateur, creer_contact):
    patient = facture.patient
    aidant = creer_contact()
    ContactPatient.objects.create(patient=patient, contact=aidant, role=RoleContact.AIDANT)
    horloge.jour(20)
    patient.date_deces = date(2026, 3, 20)
    patient.save()
    tache = Tache.objects.get(cle=services.cle_notaire(patient.pk), statut=Tache.Statut.A_FAIRE)
    assert tache.libelle.startswith("Renseigner le notaire chargé de la succession")
    assert patient.nom not in tache.libelle and patient.prenom not in tache.libelle
    horloge.jour(30)
    assert services.relances_dues() == []
    assert [d.motif for d in services.decisions_dues()] == ["suspendue_deces"]

    notaire = _notaire(patient)
    tache.refresh_from_db()
    assert not tache.ouverte  # close dès que le notaire est renseigné
    assert services.faits_de(facture).destinataire_succession_connu
    # Décision du 14/11/2026 : d'abord la déclaration de créance à la succession.
    assert services.relances_dues() == []
    (declaration,) = services.declarations_dues()
    assert declaration.notaire == notaire and list(declaration.factures) == [facture]
    services.valider_declaration(services.preparer_declaration(patient),
                                 utilisateur, confirmation=True)
    horloge.jour(60)  # ensuite, le calendrier ordinaire repart de la déclaration
    (due,) = services.relances_dues()
    assert due.code == "relance_1" and due.vers_succession
    assert [(d.contact, d.coche) for d in due.destinataires] == [(notaire, True)]
    with pytest.raises(services.DestinataireInvalide):  # plus vers la famille
        services.preparer_relance(facture, "relance_1", [facture.destinataire])
    relance = services.preparer_relance(facture, "relance_1", due.destinataires_coches,
                                        utilisateur=utilisateur)
    (envoi,) = relance.envois.all()
    assert envoi.destinataire == notaire and envoi.adresse == notaire.email
    assert envoi.objet == f"Succession : facture {facture.reference_paiement} restant due"
    assert envoi.corps.startswith("Maître,") and facture.reference_paiement in envoi.corps
    # Un nouvel enregistrement du patient n'annule pas la relance adressée au notaire.
    patient.save()
    relance.refresh_from_db()
    assert relance.statut == StatutRelance.A_CONFIRMER
    assert services.valider_lot([relance], utilisateur).envoyees == [relance.pk]


def test_notaire_sans_email_courrier_a_cocher_expres(facture, horloge, pdf_relances,
                                                     utilisateur):
    patient = facture.patient
    patient.date_deces = date(2026, 3, 20)
    patient.save()
    notaire = _notaire(patient, email=False)
    horloge.jour(30)
    # Déclaration de créance (D91, 15/11/2026) : notaire sans e-mail, le courrier ne part
    # que coché exprès, même au-dessus du montant minimal.
    with pytest.raises(services.AucunEnvoiPossible):
        services.preparer_declaration(patient, generer_pdf=pdf_relances)
    declaration = services.preparer_declaration(patient, courrier=True,
                                                generer_pdf=pdf_relances)
    assert [e.canal for e in declaration.envois.all()] == [CanalEnvoi.COURRIER_SIMPLE]
    services.valider_declaration(declaration, utilisateur, confirmation=True)
    horloge.jour(60)
    (due,) = services.relances_dues()
    (propose,) = due.destinataires
    assert propose.contact == notaire and propose.sans_email and propose.courrier_possible
    with pytest.raises(services.AucunEnvoiPossible):
        services.preparer_relance(facture, "relance_1", [notaire])
    relance = services.preparer_relance(facture, "relance_1", [notaire],
                                        canaux=["courrier_simple"], generer_pdf=pdf_relances)
    (envoi,) = relance.envois.all()
    assert envoi.canal == CanalEnvoi.COURRIER_SIMPLE
    lettre = html.unescape(pdf_relances.htmls[-1])
    assert "Maître" in lettre and "Ville-Notaire".upper() in lettre.upper()


def test_revue_lien_vers_la_fiche_pour_renseigner_le_notaire(connecte, facture, horloge,
                                                             utilisateur):
    patient = facture.patient
    patient.date_deces = date(2026, 3, 20)
    patient.save()
    horloge.jour(30)
    releve_neutre(utilisateur, horloge, "R30")
    zone = re.search(r'<section id="decisions".*?</section>', _revue(connecte), re.S).group(0)
    assert "Renseignez le notaire chargé de la succession" in zone
    assert reverse("referentiels:patient", args=[patient.pk]) + "#contacts" in zone


# --- D41 et D46 par les écrans -------------------------------------------------------------------


def test_revue_du_dimanche_affiche_la_prochaine_date_et_refuse_le_lot(connecte, facture,
                                                                      horloge, utilisateur):
    horloge.jour(30)
    (due,) = services.relances_dues()
    relance = services.preparer_relance(facture, due.etape.code, due.destinataires_coches,
                                        utilisateur=utilisateur)
    horloge.jour(41)  # dimanche 12 avril
    releve_neutre(utilisateur, horloge, "R41")
    page = _revue(connecte)
    assert "Pas d'envoi le dimanche : revenez lundi." in page and "13/04/2026" in page
    reponse = connecte.post(reverse("relances:valider_lot"),
                            {"relances": [relance.pk], **CONFIRME}, follow=True)
    assert "Pas d'envoi le dimanche : revenez lundi." in html.unescape(
        reponse.content.decode())
    relance.refresh_from_db()
    assert relance.statut == StatutRelance.A_CONFIRMER and relance.validee_le is None
    assert all(e.statut == StatutEnvoi.A_CONFIRMER for e in relance.envois.all())


def test_ecran_de_mise_en_demeure_refait_la_lettre_a_la_date_du_jour(
        connecte, facture, avancer_jusqua, horloge, utilisateur, pdf_relances):
    avancer_jusqua(facture, "mise_en_demeure")  # samedi 16 mai
    med = services.preparer_mise_en_demeure(facture, utilisateur=utilisateur,
                                            generer_pdf=pdf_relances)
    url = reverse("relances:mise_en_demeure", args=[med.pk])
    horloge.jour(76)  # dimanche : rien n'est refait ni envoyé
    page = _page(connecte, url)
    assert "Pas d'envoi le dimanche : revenez lundi." in page
    med.refresh_from_db()
    assert med.date_lettre == date(2026, 5, 16)
    horloge.jour(77)  # lundi : l'aperçu montre la lettre du jour
    page = _page(connecte, url)
    med.refresh_from_db()
    assert med.date_lettre == date(2026, 5, 18) and med.date_limite == date(2026, 6, 2)
    assert "lettre datée du 18/05/2026" in page and "02/06/2026" in page
    reponse = connecte.post(reverse("relances:valider_mise_en_demeure", args=[med.pk]),
                            CONFIRME, follow=True)
    med.refresh_from_db()
    assert med.statut == StatutRelance.ENVOYEE and med.date_lettre == date(2026, 5, 18)
    assert "Mise en demeure datée du 18/05/2026" in html.unescape(reponse.content.decode())


def test_parametres_reglages_des_envois(connecte):
    page = _page(connecte, reverse("relances:parametres"))
    for texte in ("Jours sans envoi", "Moyens gratuits", "Moyens des rappels réguliers",
                  "Exemple : 10", "Exemple : 20,00", "Exemple : 30"):
        assert texte in page, texte
    assert "prescription" not in page.lower()
    reponse = connecte.post(reverse("relances:reglages"), {
        "jours_sans_envoi": ["5", "6"], "canaux_gratuits": ["email"],
        "rappel_canaux": ["email", "courrier_simple"]})
    assert reponse.status_code == 302
    parametres = ParametresRelances.charger()
    assert parametres.jours_sans_envoi == [5, 6]
    assert parametres.canaux_gratuits == ["email"]
    assert parametres.rappel_canaux == ["email", "courrier_simple"]
    refus = connecte.post(reverse("relances:reglages"), {
        "jours_sans_envoi": [str(j) for j in range(7)], "rappel_canaux": ["email"]})
    assert refus.status_code == 422
    assert ParametresRelances.charger().jours_sans_envoi == [5, 6]
