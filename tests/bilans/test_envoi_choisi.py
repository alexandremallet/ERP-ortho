"""Décision D83 : bloc « Envoyer le compte rendu » sous le bilan — données fictives,
connecteurs simulés.

Cases par destinataire et par moyen, grisées sans coordonnée ; « + Ajouter » écrit la
coordonnée sur la fiche du contact sans quitter le bilan ; « Autre destinataire » crée un
contact lié au patient ; le médecin coché par défaut ; un seul aperçu puis une seule
confirmation (rien ne part avant) ; journal et tâches justes."""
import json

import pytest
from django.urls import reverse

from apps.bilans import services
from apps.bilans.models import Bilan, StatutBilan
from apps.documents.models import CanalEnvoi, Envoi, StatutEnvoi
from apps.referentiels.models import Contact, ContactPatient, RoleContact, TypeContact
from apps.socle.models import Journal, Tache
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import FauxPDF, choisir_le_trouble

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture(autouse=True)
def generateur(settings):
    faux = FauxPDF()
    settings.BILANS_GENERATEUR_PDF = faux
    return faux


@pytest.fixture
def brouillon(acte, utilisateur, cabinet):  # noqa: F811
    bilan = services.creer_pour_acte(acte, utilisateur)
    bilan.indications = "Indication fictive"
    bilan.save()
    return choisir_le_trouble(bilan, utilisateur)  # décision D134 : prêt à finaliser


def _choisis(bilan):
    return services.envois_choisis(Bilan.objects.get(pk=bilan.pk))


def _ligne(bilan, contact):
    return next(l for l in services.lignes_envoi(bilan) if l.contact.pk == contact.pk)


def _moyen(bilan, contact, canal):
    return next(m for m in _ligne(bilan, contact).moyens if m.canal == canal)


# --- Lignes et cases ---------------------------------------------------------------------------


def test_lignes_medecins_equipe_et_moyens(brouillon, lieu, creer_contact, creer_patient,
                                          creer_acte, utilisateur):  # noqa: F811
    traitant = creer_contact(email=True)
    patient = brouillon.acte.patient
    patient.medecin_traitant = traitant
    patient.save()
    idec = creer_contact(TypeContact.IDEC, email=True, apicrypt=True, lieu=lieu)
    creer_contact(TypeContact.AIDANT, email=True, lieu=lieu)  # pas de l'équipe soignante
    lignes = services.lignes_envoi(brouillon)
    assert [(l.contact.pk, l.role) for l in lignes] == [
        (brouillon.destinataire_id, "Médecin prescripteur"),
        (traitant.pk, "Médecin traitant"),
        (idec.pk, "IDEC"),
    ]
    medecin = lignes[0]
    assert [m.canal for m in medecin.moyens] == ["email", "apicrypt", "mssante",
                                                 "courrier_simple"]
    assert all(m.disponible for m in medecin.moyens)
    # Pour l'IDEC : e-mail et courrier seulement ; courrier grisé (pas d'adresse).
    moyens = {m.canal: m for m in lignes[2].moyens}
    assert list(moyens) == ["email", "courrier_simple"]
    assert moyens["email"].disponible and not moyens["courrier_simple"].disponible
    assert moyens["courrier_simple"].raison == "adresse postale incomplète"
    assert moyens["courrier_simple"].ajoutable
    # Médecin traitant sans adresse postale ni Apicrypt : grisés, « + Ajouter ».
    traitant_moyens = {m.canal: m for m in lignes[1].moyens}
    assert not traitant_moyens["apicrypt"].disponible
    assert traitant_moyens["apicrypt"].raison == "pas d'adresse Apicrypt"


def test_par_defaut_le_medecin_sur_son_premier_moyen(brouillon, lieu, creer_contact):
    creer_contact(TypeContact.IDEC, email=True, lieu=lieu)
    medecin = brouillon.destinataire
    assert brouillon.envois_choisis is None
    assert _choisis(brouillon) == {(medecin.pk, CanalEnvoi.EMAIL)}
    # Ordre propre au médecin : MSSanté d'abord.
    medecin.ordre_canaux = ["mssante", "email"]
    medecin.save()
    assert _choisis(brouillon) == {(medecin.pk, CanalEnvoi.MSSANTE)}
    # Sans aucune coordonnée : rien de coché.
    Contact.objects.filter(pk=medecin.pk).update(email="", adresse_apicrypt="",
                                                 adresse_mssante="", adresse_rue="")
    assert _choisis(brouillon) == set()


def test_cocher_decocher_memorise_sur_le_bilan(brouillon, utilisateur):  # noqa: F811
    medecin = brouillon.destinataire
    services.choisir_envoi(brouillon, medecin.pk, CanalEnvoi.COURRIER_SIMPLE, True, utilisateur)
    services.choisir_envoi(brouillon, medecin.pk, CanalEnvoi.EMAIL, False, utilisateur)
    bilan = Bilan.objects.get(pk=brouillon.pk)
    assert bilan.envois_choisis == [{"contact": medecin.pk, "canal": "courrier_simple"}]
    assert _choisis(bilan) == {(medecin.pk, "courrier_simple")}
    assert Journal.objects.filter(action="crbo_choix_envoi", objet_id=bilan.pk).count() == 2
    assert not Envoi.objects.exists()  # cocher ne fait rien partir


def test_case_grisee_refusee_et_destinataire_inconnu(brouillon, utilisateur, creer_contact):  # noqa: F811
    medecin = brouillon.destinataire
    Contact.objects.filter(pk=medecin.pk).update(adresse_mssante="")
    with pytest.raises(services.EnvoiImpossible, match="Coordonnée manquante"):
        services.choisir_envoi(brouillon, medecin.pk, CanalEnvoi.MSSANTE, True, utilisateur)
    etranger = creer_contact(email=True)
    with pytest.raises(services.EnvoiImpossible):
        services.choisir_envoi(brouillon, etranger.pk, CanalEnvoi.EMAIL, True, utilisateur)
    with pytest.raises(services.EnvoiImpossible):
        services.choisir_envoi(brouillon, medecin.pk, CanalEnvoi.SMS, True, utilisateur)


def test_idec_cochee_coche_la_copie_sur_le_brouillon(brouillon, utilisateur, lieu,  # noqa: F811
                                                     creer_contact, generateur):
    idec = creer_contact(TypeContact.IDEC, email=True, lieu=lieu)
    assert not brouillon.copie_equipe_soignante
    assert services.choisir_envoi(brouillon, idec.pk, CanalEnvoi.EMAIL, True, utilisateur)
    bilan = Bilan.objects.get(pk=brouillon.pk)
    assert bilan.copie_equipe_soignante
    assert (idec.pk, "email") in _choisis(bilan)
    # Finalisé sans la mention : la case de l'IDEC est grisée.
    bilan.copie_equipe_soignante = False
    bilan.save()
    bilan = services.finaliser(bilan, utilisateur, generer_pdf=generateur)
    moyen = _moyen(bilan, idec, "email")
    assert not moyen.disponible and "rouvrez" in moyen.raison
    assert (idec.pk, "email") not in _choisis(bilan)
    with pytest.raises(services.EnvoiImpossible):
        services.choisir_envoi(bilan, idec.pk, CanalEnvoi.EMAIL, True, utilisateur)


# --- « + Ajouter » : la coordonnée manquante, sans quitter le bilan -------------------------


def test_ajouter_une_coordonnee_rend_la_case_disponible(brouillon, utilisateur, lieu,  # noqa: F811
                                                        creer_contact):
    idec = creer_contact(TypeContact.IDEC, lieu=lieu)
    assert not _moyen(brouillon, idec, "email").disponible
    with pytest.raises(services.CoordonneeInvalide) as erreur:
        services.ajouter_coordonnee(brouillon, idec.pk, CanalEnvoi.EMAIL,
                                    {f"c{idec.pk}-email-email": "pas-une-adresse"}, utilisateur)
    assert erreur.value.form.errors
    services.ajouter_coordonnee(brouillon, idec.pk, CanalEnvoi.EMAIL,
                                {f"c{idec.pk}-email-email": "idec.fictive@exemple.invalid"},
                                utilisateur)
    idec.refresh_from_db()
    assert idec.email == "idec.fictive@exemple.invalid"
    moyen = _moyen(brouillon, idec, "email")
    assert moyen.disponible and not moyen.coche  # disponible, pas coché d'office
    # Adresse postale : rue, code postal et ville exigés.
    prefixe = f"c{idec.pk}-courrier_simple-"
    with pytest.raises(services.CoordonneeInvalide):
        services.ajouter_coordonnee(brouillon, idec.pk, CanalEnvoi.COURRIER_SIMPLE,
                                    {prefixe + "adresse_rue": "rue fictive"}, utilisateur)
    services.ajouter_coordonnee(brouillon, idec.pk, CanalEnvoi.COURRIER_SIMPLE, {
        prefixe + "adresse_numero": "3", prefixe + "adresse_rue": "rue de l'Exemple fictive",
        prefixe + "code_postal": "00300", prefixe + "ville": "Ville-Fictive"}, utilisateur)
    assert _moyen(brouillon, idec, "courrier_simple").disponible
    traces = Journal.objects.filter(action="modification", objet_type="referentiels.contact",
                                    objet_id=idec.pk)
    assert {e.detail["champ"] for e in traces} >= {"email", "adresse_rue", "code_postal",
                                                   "ville"}


# --- « Autre destinataire » : contact créé et lié au patient ---------------------------------


def test_autre_destinataire_cree_lie_et_coche(brouillon, utilisateur):  # noqa: F811
    with pytest.raises(services.CoordonneeInvalide):  # ni e-mail ni adresse
        services.ajouter_destinataire(brouillon, {"autre-nom": "Kinéfictif"}, utilisateur)
    with pytest.raises(services.CoordonneeInvalide):  # adresse incomplète
        services.ajouter_destinataire(brouillon, {"autre-nom": "Kinéfictif",
                                                  "autre-adresse_rue": "rue fictive"},
                                      utilisateur)
    contact = services.ajouter_destinataire(brouillon, {
        "autre-nom": "Kinéfictif", "autre-prenom": "Dominique",
        "autre-qualite": "Kinésithérapeute (fictif)",
        "autre-email": "kine.fictif@exemple.invalid"}, utilisateur)
    assert contact.type == TypeContact.AUTRE and "Kinésithérapeute" in contact.notes
    patient = brouillon.acte.patient
    assert ContactPatient.objects.filter(patient=patient, contact=contact,
                                         role=RoleContact.AUTRE, archive_le__isnull=True).exists()
    ligne = _ligne(brouillon, contact)
    assert ligne.role == "Autre destinataire"
    assert [m.canal for m in ligne.moyens] == ["email", "courrier_simple"]
    assert (contact.pk, "email") in _choisis(brouillon)
    # Le médecin coché par défaut le reste.
    assert (brouillon.destinataire_id, "email") in _choisis(brouillon)


def test_autre_destinataire_reapparait_sur_le_bilan_suivant(brouillon, utilisateur, creer_acte,  # noqa: F811
                                                            generateur, medecin):
    from datetime import date

    contact = services.ajouter_destinataire(brouillon, {
        "autre-nom": "Famillefictive", "autre-adresse_rue": "chemin fictif",
        "autre-code_postal": "00400", "autre-ville": "Bourg-Fictif"}, utilisateur)
    assert (contact.pk, "courrier_simple") in _choisis(brouillon)
    acte2 = creer_acte(brouillon.acte.patient, date=date(2026, 9, 1), prescripteur=medecin,
                       type="bilan_renouvellement")
    suivant = services.creer_pour_acte(acte2, utilisateur)
    assert contact.pk in [l.contact.pk for l in services.lignes_envoi(suivant)]
    assert (contact.pk, "courrier_simple") not in _choisis(suivant)  # pas coché d'office


# --- Aperçu groupé et confirmation unique -------------------------------------------------


def test_rien_ne_part_avant_l_apercu_et_la_confirmation(brouillon, utilisateur, lieu,  # noqa: F811
                                                        creer_contact, generateur, boite_envoi):
    idec = creer_contact(TypeContact.IDEC, email=True, lieu=lieu)
    medecin = brouillon.destinataire
    services.choisir_envoi(brouillon, idec.pk, CanalEnvoi.EMAIL, True, utilisateur)
    services.choisir_envoi(brouillon, medecin.pk, CanalEnvoi.COURRIER_SIMPLE, True, utilisateur)
    with pytest.raises(services.EnvoiImpossible):  # brouillon : pas d'aperçu
        services.preparer_envois_choisis(brouillon, utilisateur)
    bilan = services.finaliser(brouillon, utilisateur, generer_pdf=generateur)
    tache = Tache.objects.get(cle=services.cle_tache_envoyer(bilan.pk))
    assert tache.ouverte
    envois, erreurs = services.preparer_envois_choisis(bilan, utilisateur)
    assert erreurs == [] and len(envois) == 3
    assert {(e.destinataire_id, e.canal) for e in envois} == {
        (medecin.pk, "email"), (medecin.pk, "courrier_simple"), (idec.pk, "email")}
    assert all(e.statut == StatutEnvoi.A_CONFIRMER for e in envois)
    assert not boite_envoi.exists() or not any(boite_envoi.iterdir())
    # Idempotent : un second aperçu ne double rien.
    envois_bis, _ = services.preparer_envois_choisis(bilan, utilisateur)
    assert sorted(e.pk for e in envois_bis) == sorted(e.pk for e in envois)
    # À l'IDEC, pas de « Docteur ».
    a_l_idec = next(e for e in envois if e.destinataire_id == idec.pk)
    assert a_l_idec.corps.startswith("Madame, Monsieur,")
    # Un envoi décoché au dernier moment : annulé, case décochée ; les autres partent.
    courrier = next(e for e in envois if e.canal == "courrier_simple")
    rapport = services.confirmer_envois_choisis(
        bilan, [e.pk for e in envois if e.pk != courrier.pk], utilisateur)
    assert len(rapport.envoyes) == 2 and [e.pk for e in rapport.annules] == [courrier.pk]
    assert Envoi.objects.get(pk=courrier.pk).statut == StatutEnvoi.ANNULE
    assert (medecin.pk, "courrier_simple") not in _choisis(bilan)
    bilan.refresh_from_db()
    assert bilan.statut == StatutBilan.ENVOYE
    tache.refresh_from_db()
    assert tache.statut == Tache.Statut.FAITE
    # Les cases parties s'affichent « envoyé » et ne se renvoient pas.
    assert _moyen(bilan, medecin, "email").parti
    assert services.preparer_envois_choisis(bilan, utilisateur) == ([], [])
    actions = set(Journal.objects.filter(objet_type="bilans.bilan", objet_id=bilan.pk)
                  .values_list("action", flat=True))
    assert {"crbo_envoi_prepare", "crbo_envoye", "crbo_choix_envoi"} <= actions


def test_rouvrir_puis_refinaliser_repropose_les_cases(brouillon, utilisateur, generateur):  # noqa: F811
    bilan = services.finaliser(brouillon, utilisateur, generer_pdf=generateur)
    envois, _ = services.preparer_envois_choisis(bilan, utilisateur)
    services.confirmer_envois_choisis(bilan, [e.pk for e in envois], utilisateur)
    bilan = services.rouvrir(bilan, "Motif fictif", utilisateur)
    bilan = services.finaliser(bilan, utilisateur, generer_pdf=generateur)
    moyen = _moyen(bilan, bilan.destinataire, "email")
    assert moyen.coche and not moyen.parti  # nouveau PDF : à renvoyer
    nouveaux, _ = services.preparer_envois_choisis(bilan, utilisateur)
    assert len(nouveaux) == 1 and nouveaux[0].pk not in {e.pk for e in envois}


# --- Écrans (HTMX) -----------------------------------------------------------------------------


def test_ecran_bloc_sous_le_bilan_et_gestes_htmx(connecte, brouillon, lieu, creer_contact):  # noqa: F811
    idec = creer_contact(TypeContact.IDEC, lieu=lieu)
    url_bilan = reverse("bilans:bilan", args=[brouillon.pk])
    page = connecte.get(url_bilan).content.decode()
    assert page.index('id="bloc-pied"') < page.index('id="envoi"') < page.index('id="finaliser"')
    # « + Ajouter » ouvre les champs sur place…
    url = reverse("bilans:envoi_coordonnee", args=[brouillon.pk])
    reponse = connecte.get(url, {"contact": idec.pk, "canal": "email"}, **HX)
    html = reponse.content.decode()
    assert reponse.status_code == 200 and f'name="c{idec.pk}-email-email"' in html
    assert html.lstrip().startswith("<section") and 'id="envoi"' in html
    # … saisie refusée : 422, les champs restent ouverts avec le message.
    reponse = connecte.post(url, {"contact": idec.pk, "canal": "email",
                                  f"c{idec.pk}-email-email": "faux"}, **HX)
    assert reponse.status_code == 422 and f'name="c{idec.pk}-email-email"' in \
        reponse.content.decode()
    # … puis enregistrée : la case devient disponible.
    reponse = connecte.post(url, {"contact": idec.pk, "canal": "email",
                                  f"c{idec.pk}-email-email": "idec2.fictive@exemple.invalid"},
                            **HX)
    assert reponse.status_code == 200 and "Coordonnée enregistrée" in reponse.content.decode()
    idec.refresh_from_db()
    assert idec.email == "idec2.fictive@exemple.invalid"
    # Cocher la case (HTMX) : mémorisé, copie à l'équipe cochée aussi (hors bande).
    reponse = connecte.post(reverse("bilans:envoi_choix", args=[brouillon.pk]),
                            {"contact": idec.pk, "canal": "email", "coche": "1"}, **HX)
    assert reponse.status_code == 200
    assert 'hx-swap-oob="true"' in reponse.content.decode()
    assert (idec.pk, "email") in _choisis(brouillon)
    # Décocher.
    connecte.post(reverse("bilans:envoi_choix", args=[brouillon.pk]),
                  {"contact": idec.pk, "canal": "email"}, **HX)
    assert (idec.pk, "email") not in _choisis(brouillon)
    # Autre destinataire.
    reponse = connecte.post(reverse("bilans:envoi_autre", args=[brouillon.pk]),
                            {"autre-nom": "Fictif"}, **HX)
    assert reponse.status_code == 422 and "e-mail ou une adresse postale" in \
        reponse.content.decode()
    reponse = connecte.post(reverse("bilans:envoi_autre", args=[brouillon.pk]),
                            {"autre-nom": "Orthofictif", "autre-email": "o@exemple.invalid"},
                            **HX)
    assert reponse.status_code == 200 and "Orthofictif".upper() in reponse.content.decode()


def test_ecran_apercu_groupe_et_confirmation(connecte, brouillon, utilisateur, generateur,  # noqa: F811
                                             lieu, creer_contact):
    idec = creer_contact(TypeContact.IDEC, email=True, lieu=lieu)
    services.choisir_envoi(brouillon, idec.pk, CanalEnvoi.EMAIL, True, utilisateur)
    bilan = services.finaliser(brouillon, utilisateur, generer_pdf=generateur)
    page = connecte.get(reverse("bilans:bilan", args=[bilan.pk])).content.decode()
    assert "Aperçu avant envoi (2)" in page
    reponse = connecte.post(reverse("bilans:preparer_envois", args=[bilan.pk]))
    assert reponse["Location"] == reverse("bilans:apercu_envois", args=[bilan.pk])
    apercu = connecte.get(reponse["Location"]).content.decode()
    envois = list(Envoi.objects.order_by("pk"))
    assert len(envois) == 2 and all(e.statut == StatutEnvoi.A_CONFIRMER for e in envois)
    for envoi in envois:
        assert f'name="envoi" value="{envoi.pk}" checked' in apercu
        assert envoi.adresse in apercu
    assert "SIMULATION" in apercu and "Confirmer et envoyer" in apercu
    assert bilan.document.nom_fichier in apercu
    # Confirmé sans l'IDEC : seul le médecin reçoit.
    au_medecin = next(e for e in envois if e.destinataire_id == bilan.destinataire_id)
    connecte.post(reverse("bilans:confirmer_envois", args=[bilan.pk]), {"envoi": [au_medecin.pk]})
    statuts = {e.destinataire_id: e.statut for e in Envoi.objects.all()}
    assert statuts == {bilan.destinataire_id: StatutEnvoi.ENVOYE, idec.pk: StatutEnvoi.ANNULE}
    page = connecte.get(reverse("bilans:bilan", args=[bilan.pk])).content.decode()
    assert "envoyé le" in page and "Aperçu avant envoi (" not in page


def test_journal_sans_donnee_du_patient(brouillon, utilisateur):  # noqa: F811
    contact = services.ajouter_destinataire(brouillon, {
        "autre-nom": "Secretfictif", "autre-email": "secret@exemple.invalid"}, utilisateur)
    services.choisir_envoi(brouillon, contact.pk, CanalEnvoi.EMAIL, False, utilisateur)
    patient = brouillon.acte.patient
    for entree in Journal.objects.all():
        texte = f"{entree.action} {json.dumps(entree.detail, default=str)}"
        for interdit in (patient.nom, patient.prenom, "secret@exemple.invalid"):
            assert interdit not in texte, (entree.action, interdit)
