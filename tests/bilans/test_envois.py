"""Envoi du CRBO (brief §6.9) — simulation seulement, données fictives.

Décision D23 : le compte rendu suit l'ordre des moyens de contact de la fiche du médecin
(par défaut e-mail, Apicrypt, MSSanté, courrier — D22), sans avertissement ni case de
confirmation supplémentaire pour l'e-mail ; l'aperçu et la confirmation de tout envoi
restent (brief §1)."""
import pytest

from apps.actes.models import BasePriseEnCharge
from apps.bilans import services
from apps.bilans.models import StatutBilan
from apps.documents import envois as service_envois
from apps.documents.models import CanalEnvoi, Envoi, StatutEnvoi
from apps.referentiels.models import Canal, TypeContact
from apps.socle.models import Journal, Tache
from apps.actes.reglages import regler_acces_direct

from .conftest import choisir_le_trouble

pytestmark = pytest.mark.django_db


@pytest.fixture
def finalise(bilan, utilisateur, faux_pdf):
    return services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)


def _canaux(bilan, contact=None):
    return [c.canal for c in services.canaux_possibles(bilan, contact)]


def test_d23_ordre_par_defaut_des_canaux(finalise, creer_contact):
    """Par défaut : e-mail, Apicrypt, MSSanté, courrier ; le premier est proposé."""
    assert _canaux(finalise) == ["email", "apicrypt", "mssante", "courrier_simple"]
    possibles = services.canaux_possibles(finalise)
    assert [c.prefere for c in possibles] == [True, False, False, False]
    assert _canaux(finalise, creer_contact()) == []


def test_d23_ordre_propre_a_la_fiche_du_medecin(finalise, creer_contact):
    medecin = finalise.destinataire
    medecin.ordre_canaux = ["courrier", "mssante", "email", "apicrypt"]
    medecin.save()
    assert _canaux(finalise) == ["courrier_simple", "mssante", "email", "apicrypt"]
    # Seuls les moyens dont l'adresse est connue sont proposés, dans cet ordre.
    sans_courrier = creer_contact(apicrypt=True, email=True)
    sans_courrier.ordre_canaux = ["courrier", "apicrypt", "email", "mssante"]
    sans_courrier.save()
    assert _canaux(finalise, sans_courrier) == ["apicrypt", "email"]
    # Ancien « canal préféré » sans ordre propre : il passe en tête.
    pref = creer_contact(apicrypt=True, email=True, prefere=Canal.APICRYPT)
    assert _canaux(finalise, pref) == ["apicrypt", "email"]


def test_d23_ordre_par_defaut_modifiable_dans_les_parametres(finalise):
    from apps.ordonnances.models import ParametresOrdonnances

    parametres = ParametresOrdonnances.charger()
    parametres.ordre_canaux = ["mssante", "courrier", "apicrypt", "email"]
    parametres.save()
    assert _canaux(finalise) == ["mssante", "courrier_simple", "apicrypt", "email"]


def test_rien_ne_part_sans_confirmation(finalise, boite_envoi):
    envoi = services.preparer_envoi(finalise, CanalEnvoi.APICRYPT)
    assert envoi.statut == StatutEnvoi.A_CONFIRMER
    assert list(envoi.pieces.values_list("pk", flat=True)) == [finalise.document_id]
    assert not boite_envoi.exists() or not any(boite_envoi.iterdir())
    with pytest.raises(service_envois.EnvoiNonConfirme):
        service_envois.expedier(envoi)
    finalise.refresh_from_db()
    assert finalise.statut == StatutBilan.FINALISE


def test_envoi_confirme_part_et_clot_la_tache(finalise, utilisateur, boite_envoi):
    cle = services.cle_tache_envoyer(finalise.pk)
    assert Tache.objects.get(cle=cle).ouverte
    envoi = services.preparer_envoi(finalise, CanalEnvoi.APICRYPT)
    assert services.preparer_envoi(finalise, CanalEnvoi.APICRYPT).pk == envoi.pk  # idempotent
    envoi = services.envoyer(finalise, envoi, utilisateur)
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.simule
    assert any(boite_envoi.iterdir())
    finalise.refresh_from_db()
    assert finalise.statut == StatutBilan.ENVOYE
    assert Tache.objects.get(cle=cle).statut == Tache.Statut.FAITE
    actions = list(Journal.objects.filter(objet_type="bilans.bilan", objet_id=finalise.pk)
                   .values_list("action", flat=True))
    assert {"crbo_envoi_prepare", "crbo_envoye", "bilan_statut"} <= set(actions)


def test_d23_email_sans_confirmation_supplementaire(finalise, utilisateur, boite_envoi):
    """Plus de case « e-mail non sécurisé » ; l'aperçu (envoi « à confirmer ») et la
    confirmation ordinaires restent."""
    envoi = services.preparer_envoi(finalise, CanalEnvoi.EMAIL)
    assert envoi.statut == StatutEnvoi.A_CONFIRMER  # rien n'est parti : aperçu d'abord
    assert not boite_envoi.exists() or not any(boite_envoi.iterdir())
    with pytest.raises(service_envois.EnvoiNonConfirme):
        service_envois.expedier(envoi)
    # L'objet et le corps nomment le patient, comme pour les autres canaux.
    assert finalise.acte.patient.reference in envoi.objet
    assert finalise.acte.patient.reference in envoi.corps
    envoi = services.envoyer(finalise, envoi, utilisateur)
    assert envoi.statut == StatutEnvoi.ENVOYE
    assert "non_securise" not in Journal.objects.get(action="crbo_envoi_prepare").detail


def test_d23_argument_de_confirmation_accepte_et_ignore(finalise, utilisateur):
    envoi = services.preparer_envoi(finalise, CanalEnvoi.EMAIL, email_non_securise_confirme=False)
    envoi = services.envoyer(finalise, envoi, utilisateur, email_non_securise_confirme=False)
    assert envoi.statut == StatutEnvoi.ENVOYE


def test_message_securise_cite_le_patient(finalise):
    envoi = services.preparer_envoi(finalise, CanalEnvoi.MSSANTE)
    assert finalise.acte.patient.reference in envoi.objet


def test_canal_indisponible_refuse(finalise, creer_contact):
    finalise.destinataire.adresse_mssante = ""
    finalise.destinataire.save()
    with pytest.raises(services.EnvoiImpossible):
        services.preparer_envoi(finalise, CanalEnvoi.MSSANTE)
    with pytest.raises(services.EnvoiImpossible):
        services.preparer_envoi(finalise, CanalEnvoi.SMS)


def test_brouillon_ne_s_envoie_pas(bilan):
    with pytest.raises(services.EnvoiImpossible):
        services.preparer_envoi(bilan, CanalEnvoi.APICRYPT)


def test_courrier_simple(finalise, utilisateur):
    envoi = services.envoyer(finalise, services.preparer_envoi(finalise, CanalEnvoi.COURRIER_SIMPLE),
                             utilisateur)
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.canal == CanalEnvoi.COURRIER_SIMPLE


def test_copie_equipe_soignante_en_envois_distincts(bilan, utilisateur, faux_pdf, lieu,
                                                    creer_contact):
    idec = creer_contact(TypeContact.IDEC, email=True, mssante=True, lieu=lieu)
    infirmiere = creer_contact(TypeContact.INFIRMIERE, adresse=True, lieu=lieu)
    creer_contact(TypeContact.AIDANT, email=True, lieu=lieu)  # pas de l'équipe soignante
    autre_lieu = creer_contact(TypeContact.IDEC, email=True)
    bilan.copie_equipe_soignante = True
    bilan.save()
    bilan = services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    assert services.contacts_equipe(bilan) == sorted([idec, infirmiere],
                                                     key=lambda c: (c.nom, c.prenom))
    au_medecin = services.preparer_envoi(bilan, CanalEnvoi.APICRYPT)
    a_l_idec = services.preparer_envoi(bilan, CanalEnvoi.MSSANTE, destinataire=idec)
    a_l_infirmiere = services.preparer_envoi(bilan, CanalEnvoi.COURRIER_SIMPLE,
                                             destinataire=infirmiere)
    assert len({au_medecin.pk, a_l_idec.pk, a_l_infirmiere.pk}) == 3
    with pytest.raises(services.EnvoiImpossible):
        services.preparer_envoi(bilan, CanalEnvoi.EMAIL, destinataire=autre_lieu)
    # Chacun se confirme séparément : la copie partie ne fait pas « envoyé » le bilan.
    services.envoyer(bilan, a_l_idec, utilisateur)
    bilan.refresh_from_db()
    assert bilan.statut == StatutBilan.FINALISE
    assert Envoi.objects.get(pk=au_medecin.pk).statut == StatutEnvoi.A_CONFIRMER
    assert Envoi.objects.get(pk=a_l_infirmiere.pk).statut == StatutEnvoi.A_CONFIRMER
    services.envoyer(bilan, au_medecin, utilisateur)
    bilan.refresh_from_db()
    assert bilan.statut == StatutBilan.ENVOYE


def test_copie_equipe_refusee_si_non_prevue(finalise, lieu, creer_contact):
    idec = creer_contact(TypeContact.IDEC, email=True, mssante=True, lieu=lieu)
    with pytest.raises(services.EnvoiImpossible):
        services.preparer_envoi(finalise, CanalEnvoi.MSSANTE, destinataire=idec)


def test_journal_des_envois(finalise, utilisateur):
    premier = services.preparer_envoi(finalise, CanalEnvoi.APICRYPT)
    services.annuler_envoi(finalise, premier, utilisateur)
    second = services.envoyer(finalise, services.preparer_envoi(finalise, CanalEnvoi.MSSANTE),
                              utilisateur)
    statuts = dict(services.envois_de(finalise).values_list("pk", "statut"))
    assert statuts == {premier.pk: StatutEnvoi.ANNULE, second.pk: StatutEnvoi.ENVOYE}


def test_envoi_manuel_apicrypt(finalise, utilisateur):
    envoi = services.preparer_envoi(finalise, CanalEnvoi.APICRYPT)
    envoi = services.noter_envoi_manuel(finalise, envoi, utilisateur)
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.detail == "manuel"
    finalise.refresh_from_db()
    assert finalise.statut == StatutBilan.ENVOYE
    with pytest.raises(services.EnvoiImpossible):
        services.noter_envoi_manuel(finalise, services.preparer_envoi(
            finalise, CanalEnvoi.EMAIL), utilisateur)


def test_envoi_manuel_mssante(finalise, utilisateur, boite_envoi):
    envoi = services.noter_envoi_manuel(
        finalise, services.preparer_envoi(finalise, CanalEnvoi.MSSANTE), utilisateur)
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.detail == "manuel"
    assert not boite_envoi.exists() or not any(boite_envoi.iterdir())


def test_rouvrir_annule_les_envois_en_cours(finalise, utilisateur, faux_pdf):
    envoi = services.preparer_envoi(finalise, CanalEnvoi.APICRYPT)
    services.rouvrir(finalise, "Motif fictif", utilisateur)
    assert Envoi.objects.get(pk=envoi.pk).statut == StatutEnvoi.ANNULE
    bilan = services.finaliser(finalise, utilisateur, generer_pdf=faux_pdf)
    nouveau = services.preparer_envoi(bilan, CanalEnvoi.APICRYPT)
    assert nouveau.pk != envoi.pk
    assert list(nouveau.pieces.values_list("pk", flat=True)) == [bilan.document_id]


def test_envoi_parti_hors_ligne_rattrape(finalise, utilisateur, monkeypatch):
    envoi = services.preparer_envoi(finalise, CanalEnvoi.APICRYPT)
    service_envois.confirmer(envoi, utilisateur)
    service_envois.expedier(envoi)  # parti sans passer par services.envoyer
    assert services.rattraper_envois(finalise).statut == StatutBilan.ENVOYE


def test_acces_direct_clot_la_tache_crbo_au_medecin_traitant(lieu, creer_patient, creer_acte,
                                                              creer_contact, utilisateur,
                                                              faux_pdf, cabinet):
    regler_acces_direct(True)
    traitant = creer_contact(apicrypt=True)
    autre = creer_contact(apicrypt=True)
    patient = creer_patient(lieu, medecin_traitant=traitant)
    acte = creer_acte(patient, base_prise_en_charge=BasePriseEnCharge.ACCES_DIRECT,
                      ald_en_rapport_declare=False)
    cle = services.cle_tache_acces_direct(acte.pk)
    assert cle == f"crbo:acte:{acte.pk}"
    assert Tache.objects.get(cle=cle).ouverte  # ouverte par apps.ordonnances
    bilan = services.creer_pour_acte(acte, utilisateur)
    assert bilan.destinataire == traitant
    bilan.indications = "Indication fictive"
    bilan.destinataire = autre
    bilan.save()
    choisir_le_trouble(bilan, utilisateur)  # décision D134
    bilan = services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    # Un envoi à un autre médecin ne clôt pas la tâche de l'accès direct.
    services.envoyer(bilan, services.preparer_envoi(bilan, CanalEnvoi.APICRYPT), utilisateur)
    assert Tache.objects.get(cle=cle).ouverte
    bilan = services.rouvrir(bilan, "Motif fictif : mauvais destinataire", utilisateur)
    bilan.destinataire = traitant
    bilan.save()
    bilan = services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    services.envoyer(bilan, services.preparer_envoi(bilan, CanalEnvoi.APICRYPT), utilisateur)
    assert Tache.objects.get(cle=cle).statut == Tache.Statut.FAITE
    assert Tache.objects.filter(cle=cle).count() == 1  # aucun doublon
    # Réenregistrer l'acte ne rouvre pas la tâche faite.
    from apps.actes.models import Acte

    Acte.objects.get(pk=acte.pk).save()
    assert Tache.objects.filter(cle=cle, statut=Tache.Statut.A_FAIRE).count() == 0
