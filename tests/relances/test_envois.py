"""Relances 1 à 3 : rien ne part sans validation, validation par lot, destinataires
choisis, canaux possibles, contenu des messages (brief §1, §6.7, §7 « Référence de
paiement », règle 3 des factures)."""
import html
import re

import pytest
from django.urls import reverse

from apps.documents.models import CanalEnvoi, Envoi, StatutEnvoi
from apps.facturation.messages import date_fr, euros
from apps.referentiels.models import ContactPatient, MesureProtection, RoleContact
from apps.relances import services
from apps.relances.models import ParametresRelances, Relance, StatutRelance
from apps.socle.models import Tache
from connecteurs import registre

from .conftest import NOTE_CLINIQUE, D

pytestmark = pytest.mark.django_db


def _lier(patient, contact, role):
    return ContactPatient.objects.create(patient=patient, contact=contact, role=role)


def _due(facture):
    (due,) = [d for d in services.relances_dues() if d.facture.pk == facture.pk]
    return due


def _activer_sms():
    parametres = ParametresRelances.charger()
    parametres.sms_actif = True
    parametres.save()


def _fichiers_boite():
    dossier = registre.dossier_boite_envoi()
    return sorted(p.name for p in dossier.glob("*")) if dossier.exists() else []


# --- Rien ne part sans validation ; lot ; destinataires cochés --------------------------


def test_rien_ne_part_sans_validation(facture, horloge, utilisateur):
    horloge.jour(30)
    avant = _fichiers_boite()
    due = _due(facture)
    relance = services.preparer_relance(facture, due.etape.code, due.destinataires_coches,
                                        utilisateur=utilisateur)
    assert relance.statut == StatutRelance.A_CONFIRMER
    assert [e.statut for e in relance.envois.all()] == [StatutEnvoi.A_CONFIRMER]
    assert _fichiers_boite() == avant
    # Non validée, l'étape n'est pas faite : elle reste due, avec sa relance en cours.
    horloge.jour(31)
    assert _due(facture).relance_en_cours == relance
    apercu = services.apercu(relance)
    assert apercu["envois"][0]["objet"].endswith(facture.reference_paiement)
    assert apercu["envois"][0]["simulation"] is True


def test_validation_exige_un_utilisateur(facture, horloge, utilisateur):
    horloge.jour(30)
    due = _due(facture)
    relance = services.preparer_relance(facture, due.etape.code, due.destinataires_coches)
    with pytest.raises(ValueError):
        services.valider_lot([relance], None)
    assert relance.envois.get().statut == StatutEnvoi.A_CONFIRMER


def test_lot_seuls_les_destinataires_coches_recoivent(facture, horloge, utilisateur,
                                                     creer_contact):
    aidant = creer_contact()
    _lier(facture.patient, aidant, RoleContact.AIDANT)
    horloge.jour(30)
    due = _due(facture)
    proposes = {d.contact.pk: d for d in due.destinataires}
    assert proposes[facture.destinataire_id].coche
    assert not proposes[aidant.pk].coche and proposes[aidant.pk].roles == ("aidant",)
    assert due.destinataires_coches == [facture.destinataire]

    relance = services.preparer_relance(facture, due.etape.code, due.destinataires_coches,
                                        utilisateur=utilisateur)
    rapport = services.valider_lot([relance], utilisateur)
    assert rapport.envoyees == [relance.pk]
    partis = Envoi.objects.filter(statut=StatutEnvoi.ENVOYE, objet_type="relances.relance")
    assert [e.destinataire_id for e in partis] == [facture.destinataire_id]
    assert not Envoi.objects.filter(destinataire=aidant).exists()


def test_lot_de_plusieurs_relances_et_second_contact(facture, horloge, utilisateur,
                                                     creer_contact, traiter_jour):
    aidant = creer_contact()
    _lier(facture.patient, aidant, RoleContact.REFERENT_FAMILIAL)
    horloge.jour(30)
    traiter_jour(facture)
    horloge.jour(45)
    due = _due(facture)
    relance = services.preparer_relance(facture, due.etape.code,
                                        [facture.destinataire, aidant], utilisateur=utilisateur)
    assert {e.destinataire_id for e in relance.envois.all()} == {facture.destinataire_id, aidant.pk}
    rapport = services.valider_lot([relance, relance], utilisateur)  # doublon ignoré
    assert rapport.envoyees == [relance.pk]
    assert len(rapport.envois.envoyes) == 2


def test_destinataire_etranger_au_patient_refuse(facture, horloge, utilisateur, creer_contact):
    horloge.jour(30)
    due = _due(facture)
    with pytest.raises(services.DestinataireInvalide):
        services.preparer_relance(facture, due.etape.code, [creer_contact()])
    with pytest.raises(services.DestinataireInvalide):
        services.preparer_relance(facture, due.etape.code, [])
    assert not Relance.objects.exists()


def test_etape_non_due_refusee(facture, horloge):
    horloge.jour(29)
    with pytest.raises(services.EtapeNonDue):
        services.preparer_relance(facture, "relance_1", [facture.destinataire])
    horloge.jour(30)
    with pytest.raises(services.EtapeNonDue):
        services.preparer_relance(facture, "relance_2", [facture.destinataire])
    with pytest.raises(services.ErreurRelance):
        services.preparer_relance(facture, "mise_en_demeure", [facture.destinataire])


def test_preparer_deux_fois_rend_la_meme_relance(facture, horloge, utilisateur, creer_contact):
    horloge.jour(30)
    premiere = services.preparer_relance(facture, "relance_1", [facture.destinataire])
    assert services.preparer_relance(facture, "relance_1", [facture.destinataire]) == premiere
    aidant = creer_contact()
    _lier(facture.patient, aidant, RoleContact.AIDANT)
    with pytest.raises(services.RelanceDejaPreparee):
        services.preparer_relance(facture, "relance_1", [aidant])
    services.annuler_relance(premiere, utilisateur)
    seconde = services.preparer_relance(facture, "relance_1", [aidant])
    assert seconde != premiere and seconde.statut == StatutRelance.A_CONFIRMER


# --- Destinataire par défaut, SMS, coordonnées manquantes ---------------------------------


def test_sous_protection_le_representant_legal_est_coche(ancre, creer_acte, creer_patient,
                                                        creer_contact, emettre_et_envoyer,
                                                        horloge):
    patient = creer_patient(mesure_protection=MesureProtection.TUTELLE)
    tuteur = creer_contact()
    _lier(patient, tuteur, RoleContact.REPRESENTANT_LEGAL)
    payeur = patient.payeur_par_defaut()
    facture = emettre_et_envoyer(creer_acte(patient))
    assert facture.destinataire == tuteur
    horloge.jour(30)
    due = _due(facture)
    assert due.destinataires_coches == [tuteur]
    proposes = {d.contact.pk: d for d in due.destinataires}
    assert not proposes[payeur.pk].coche
    assert services.destinataire_par_defaut(facture) == tuteur


def test_mesure_posee_apres_emission_le_representant_legal_passe_par_defaut(
        facture, horloge, creer_contact):
    patient = facture.patient
    tuteur = creer_contact()
    _lier(patient, tuteur, RoleContact.REPRESENTANT_LEGAL)
    patient.mesure_protection = MesureProtection.CURATELLE
    patient.save()
    horloge.jour(30)
    assert _due(facture).destinataires_coches == [tuteur]


def test_sms_absent_si_option_inactive_ou_sans_portable(ancre, creer_acte, creer_patient,
                                                        creer_contact, emettre_et_envoyer,
                                                        horloge):
    avec_portable = emettre_et_envoyer(creer_acte(creer_patient(payeur=creer_contact(portable=True))))
    sans_portable = emettre_et_envoyer(creer_acte(creer_patient()))
    horloge.jour(30)
    assert _due(avec_portable).destinataires[0].canaux_possibles == ("email",)
    _activer_sms()
    assert _due(avec_portable).destinataires[0].canaux_possibles == ("email", "sms")
    assert _due(sans_portable).destinataires[0].canaux_possibles == ("email",)


def test_sms_demande_alors_que_l_option_est_inactive_est_signale(facture, horloge):
    horloge.jour(30)
    relance = services.preparer_relance(facture, "relance_1", [facture.destinataire],
                                        canaux=["email", "sms"])
    assert [e.canal for e in relance.envois.all()] == ["email"]
    assert {"contact": facture.destinataire_id, "canal": "sms",
            "motif": "sms_inactif"} in relance.signalements


def test_le_sms_ne_contient_que_reference_et_montant(ancre, creer_acte, creer_patient,
                                                    creer_contact, emettre_et_envoyer,
                                                    horloge, utilisateur):
    _activer_sms()
    facture = emettre_et_envoyer(creer_acte(creer_patient(payeur=creer_contact(portable=True))))
    horloge.jour(30)
    due = _due(facture)
    relance = services.preparer_relance(facture, due.etape.code, due.destinataires_coches)
    sms = relance.envois.get(canal=CanalEnvoi.SMS)
    assert facture.reference_paiement in sms.corps and euros(D("35.35")) in sms.corps
    assert len(sms.corps) <= 160 and not sms.pieces.exists()
    reste = sms.corps.replace(facture.reference_paiement, "").replace(euros(D("35.35")), "")
    assert not re.search(r"\d", reste)  # ni date, ni IBAN, ni date de naissance
    rapport = services.valider_lot([relance], utilisateur)
    assert len(rapport.envois.envoyes) == 2


def test_destinataire_sans_coordonnee_signale(facture, horloge, creer_contact):
    injoignable = creer_contact(email=False, adresse=False)
    _lier(facture.patient, injoignable, RoleContact.AIDANT)
    horloge.jour(30)
    proposes = {d.contact.pk: d for d in _due(facture).destinataires}
    assert not proposes[injoignable.pk].joignable
    relance = services.preparer_relance(facture, "relance_1",
                                        [facture.destinataire, injoignable])
    assert [e.destinataire_id for e in relance.envois.all()] == [facture.destinataire_id]
    motifs = {(s["contact"], s["canal"], s["motif"]) for s in relance.signalements}
    assert (injoignable.pk, "email", "coordonnee_manquante") in motifs
    assert (injoignable.pk, "", "aucun_canal") in motifs


def test_aucun_destinataire_joignable_rien_n_est_cree(facture, horloge, creer_contact):
    injoignable = creer_contact(email=False, adresse=False)
    _lier(facture.patient, injoignable, RoleContact.AIDANT)
    horloge.jour(30)
    with pytest.raises(services.AucunEnvoiPossible) as erreur:
        services.preparer_relance(facture, "relance_1", [injoignable])
    assert erreur.value.signalements
    assert not Relance.objects.exists()
    assert not Envoi.objects.filter(objet_type="relances.relance").exists()


def test_payeur_sans_email_courrier_au_choix(ancre, creer_acte, creer_patient, creer_contact,
                                            emettre_et_envoyer, horloge, pdf_relances,
                                            utilisateur):
    """D44 : sans e-mail, rien n'est envoyé d'office ; le courrier (payant) se choisit
    exprès, à part (``sans_email``, ``courrier_possible``)."""
    facture = emettre_et_envoyer(creer_acte(creer_patient(payeur=creer_contact(email=False))))
    horloge.jour(30)
    (propose,) = _due(facture).destinataires
    assert propose.canaux_possibles == () and propose.autres_canaux == ()
    assert propose.sans_email and propose.courrier_possible and propose.coche
    assert propose.url_fiche == reverse("referentiels:contact", args=[facture.destinataire_id])
    with pytest.raises(services.AucunEnvoiPossible):  # jamais de courrier d'office
        services.preparer_relance(facture, "relance_1", [facture.destinataire])
    assert not Relance.objects.exists()
    with pytest.raises(ValueError):  # le recommandé est réservé à la mise en demeure
        services.preparer_relance(facture, "relance_1", [facture.destinataire],
                                  canaux=["recommande_ar"])
    relance = services.preparer_relance(facture, "relance_1", [facture.destinataire],
                                        canaux=["courrier_simple"], generer_pdf=pdf_relances)
    (envoi,) = relance.envois.all()
    assert envoi.canal == CanalEnvoi.COURRIER_SIMPLE and envoi.pieces.count() == 1


# --- Relance 3 : courrier unique et tâche d'appel ---------------------------------------------


def test_relance_3_un_pdf_et_une_tache_d_appel(ancre, creer_acte, creer_patient, creer_contact,
                                               emettre_et_envoyer, avancer_jusqua,
                                               pdf_relances, utilisateur):
    payeur = creer_contact(portable=True)
    facture = emettre_et_envoyer(creer_acte(creer_patient(payeur=payeur)))
    avancer_jusqua(facture, "relance_3")
    due = _due(facture)
    assert due.tache_appel
    relance = services.preparer_relance(facture, due.etape.code, due.destinataires_coches,
                                        utilisateur=utilisateur, generer_pdf=pdf_relances)
    (courrier,) = relance.envois.all()
    assert courrier.canal == CanalEnvoi.COURRIER_SIMPLE
    (piece,) = courrier.pieces.all()
    assert piece.nom_fichier.endswith(".pdf")
    tache = relance.tache_appel
    assert tache.type == Tache.Type.APPEL and tache.cle == f"relance:{facture.pk}:appel"
    assert tache.champs_saisis["telephone"] == payeur.telephone_portable
    assert facture.patient.nom not in tache.libelle and payeur.nom not in tache.libelle
    lettre = html.unescape(pdf_relances.htmls[-1])
    assert facture.reference_paiement in lettre and "Rappel de la facture" in lettre
    rapport = services.valider_lot([relance], utilisateur)
    assert rapport.envoyees == [relance.pk]


def test_relance_3_sans_adresse_la_tache_d_appel_suffit(ancre, creer_acte, creer_patient,
                                                       creer_contact, emettre_et_envoyer,
                                                       avancer_jusqua, utilisateur):
    payeur = creer_contact(adresse=False)
    payeur.telephone_fixe = "01 00 00 00 99"
    payeur.save()
    facture = emettre_et_envoyer(creer_acte(creer_patient(payeur=payeur)))
    avancer_jusqua(facture, "relance_3")
    relance = services.preparer_relance(facture, "relance_3", [payeur], utilisateur=utilisateur)
    assert not relance.envois.exists()
    assert {"contact": payeur.pk, "canal": "courrier_simple",
            "motif": "coordonnee_manquante"} in relance.signalements
    assert relance.tache_appel.champs_saisis["telephone"] == "01 00 00 00 99"
    services.valider_lot([relance], utilisateur)
    relance.refresh_from_db()
    assert relance.statut == StatutRelance.ENVOYEE


# --- Contenu des messages ------------------------------------------------------------------------


def test_contenu_des_messages_sans_donnee_clinique(ancre, creer_acte, creer_patient,
                                                   creer_contact, emettre_et_envoyer,
                                                   horloge, traiter_jour, pdf_relances):
    _activer_sms()
    facture = emettre_et_envoyer(creer_acte(creer_patient(payeur=creer_contact(portable=True))))
    from apps.actes.models import NoteSeance

    acte = facture.creances.get().acte
    NoteSeance.objects.create(acte=acte, texte=NOTE_CLINIQUE)
    intitule = acte.nomenclature.libelle
    for n in range(0, 80):
        horloge.jour(n)
        traiter_jour(facture)
    envois = Envoi.objects.filter(objet_type="relances.relance")
    assert {e.canal for e in envois} == {"email", "sms", "courrier_simple", "recommande_ar"}
    reference = facture.reference_paiement
    assert reference.startswith(f"{facture.patient.nom.upper()} {facture.patient.prenom} – ")
    for envoi in envois:
        texte = f"{envoi.objet}\n{envoi.corps}"
        assert NOTE_CLINIQUE not in texte and intitule not in texte
        if envoi.canal == CanalEnvoi.EMAIL:
            assert reference in envoi.objet
            assert reference in envoi.corps
            assert facture.document in envoi.pieces.all()
        if envoi.canal == CanalEnvoi.EMAIL and envoi.relances.get().etape != "mise_en_demeure":
            assert euros(D("35.35")) in envoi.corps
            assert date_fr(facture.date_emission) in envoi.corps
        if envoi.canal == CanalEnvoi.SMS:
            assert reference in envoi.corps
    for lettre in map(html.unescape, pdf_relances.htmls):
        assert NOTE_CLINIQUE not in lettre and intitule not in lettre
        assert reference in lettre and euros(D("35.35")) in lettre
        assert date_fr(facture.date_emission) in lettre


def test_modele_sans_reference_refuse(db):
    from django.core.exceptions import ValidationError

    parametres = ParametresRelances.charger()
    for champ, valeur in (
        ("objet_relance_1", "Rappel de facture"),
        ("corps_relance_1", "Merci de régler {solde} ({date_facture}) par chèque à {ordre_cheque}."),
        ("corps_relance_2", "{reference} {date_facture} {solde}"),         # aucun moyen de paiement
        ("corps_relance_3", "{reference} {date_facture} {solde} {iban} {note}"),  # variable inconnue
        ("texte_sms", "Facture {reference} du {date_facture}, {solde}"),   # date interdite en SMS
        ("corps_mise_en_demeure", "{reference} {date_facture} {solde}"),   # délai absent
    ):
        setattr(parametres, champ, valeur)
        with pytest.raises(ValidationError):
            parametres.save()
        parametres = ParametresRelances.charger()
