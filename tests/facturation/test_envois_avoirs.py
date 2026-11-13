"""Envoi des factures, annulation (décision D30 : jamais d'avoir ; l'avoir hérité reste
testé pour les factures de démonstration), attestation de droits, paiement et feuille de
soins (brief §6.5, §7 Factures et Référence de paiement, annexe G) — données fictives."""
from email import policy
from email.parser import BytesParser

import pytest

from apps.actes.models import Acte, NoteSeance
from apps.documents import envois
from apps.documents.models import CanalEnvoi, StatutEnvoi
from apps.facturation import services
from apps.facturation.creances import cle_tache_facturer
from apps.facturation.models import (
    Avoir,
    Compteur,
    Creance,
    Debiteur,
    DemandeAttestation,
    Facture,
    StatutAttestation,
    StatutCreance,
    StatutFacture,
    StatutFeuilleSoins,
    TypeFacture,
)
from apps.facturation.services import (
    TransitionInterdite,
    annuler_facture,
    attestation_non_obtenue,
    attestation_obtenue,
    basculer_apres_attestation,
    emettre,
    emettre_avoir,
    envoyer,
    facture_payee,
    marquer_feuille_soins,
    preparer_brouillons,
    preparer_envoi,
    relancer_attestation,
    synchroniser_envois,
)
from apps.referentiels.coordonnees import cle_payeur
from apps.socle.models import Journal, Tache
from connecteurs import registre
from connecteurs.simulation import CourrierSimule, MessagerieSimulee

from .conftest import D, FauxPDF

pytestmark = pytest.mark.django_db


def _emettre(acte, utilisateur, faux_pdf) -> Facture:
    (brouillon,) = preparer_brouillons(patient=acte.patient)
    return emettre(brouillon, utilisateur, generer_pdf=faux_pdf)


def _boite(donnees):
    dossier = donnees / "simulation" / "boite_envoi"
    return sorted(dossier.glob("*")) if dossier.exists() else []


# --- Envoi par e-mail ------------------------------------------------------------------


def test_email_reference_dans_l_objet_et_le_corps(acte_d, utilisateur, faux_pdf, donnees):
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    reference = f"{acte_d.patient.nom.upper()} {acte_d.patient.prenom} – {facture.numero}"
    envoi = preparer_envoi(facture)
    assert envoi.canal == CanalEnvoi.EMAIL and envoi.statut == StatutEnvoi.A_CONFIRMER
    assert envoi.adresse == facture.destinataire.email
    assert reference in envoi.objet
    assert reference in envoi.corps
    assert "35,35 €" in envoi.corps and "01/04/2026" in envoi.corps
    assert "FR76 3000 6000 0112 3456 7890 189" in envoi.corps
    assert "à l'ordre de Camille Orthofictive" in envoi.corps
    assert "recopier la référence" in envoi.corps
    assert list(envoi.pieces.all()) == [facture.document]
    assert acte_d.nomenclature.libelle not in envoi.corps  # aucune donnée clinique
    # Rien ne part sans confirmation.
    assert _boite(donnees) == []
    with pytest.raises(envois.EnvoiNonConfirme):
        envois.expedier(envoi)
    assert preparer_envoi(facture).pk == envoi.pk  # pas de second envoi en parallèle


def test_envoyer_apres_confirmation(acte_d, utilisateur, faux_pdf, donnees, horloge):
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    envoi = preparer_envoi(facture)
    horloge.avancer(hours=2)
    facture = envoyer(facture, envoi, utilisateur)
    assert facture.statut == StatutFacture.ENVOYEE
    assert facture.envoyee_le == horloge.instant
    (eml,) = [p for p in _boite(donnees) if p.suffix == ".eml"]
    message = BytesParser(policy=policy.default).parsebytes(eml.read_bytes())
    assert facture.reference_paiement in message["Subject"]
    assert [p.get_filename() for p in message.iter_attachments()] == [facture.document.nom_fichier]
    assert Journal.objects.filter(action="facture_envoyee", objet_id=facture.pk).exists()


def test_envoi_en_attente_du_reseau_puis_synchronisation(acte_d, utilisateur, faux_pdf, donnees):
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    envoi = preparer_envoi(facture)
    faux = MessagerieSimulee(donnees)
    faux.hors_ligne = True
    with registre.remplacer(messagerie=faux):
        facture = envoyer(facture, envoi, utilisateur)
        assert facture.statut == StatutFacture.EMISE
        assert synchroniser_envois() == 0
        faux.hors_ligne = False
        assert envois.expedier_en_attente() == 1
    assert synchroniser_envois() == 1
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.ENVOYEE and facture.envoyee_le is not None
    assert synchroniser_envois() == 0


def test_sans_email_courrier_simple(lieu, ancrer, creer_acte, creer_patient, creer_contact,
                                    cabinet, utilisateur, faux_pdf, donnees):
    ancrer(lieu)
    payeur = creer_contact(email=False)
    acte = creer_acte(creer_patient(lieu, payeur=payeur))
    facture = _emettre(acte, utilisateur, faux_pdf)
    envoi = preparer_envoi(facture)
    assert envoi.canal == CanalEnvoi.COURRIER_SIMPLE
    assert "allée des Essais" in envoi.adresse
    with registre.remplacer(courrier=CourrierSimule(donnees)):
        facture = envoyer(facture, envoi, utilisateur)
    assert facture.statut == StatutFacture.ENVOYEE


def test_sans_coordonnees_tache_et_aucun_envoi(lieu, ancrer, creer_acte, creer_patient,
                                               creer_contact, cabinet, utilisateur, faux_pdf):
    ancrer(lieu)
    payeur = creer_contact(email=False, adresse=False)
    acte = creer_acte(creer_patient(lieu, payeur=payeur))
    facture = _emettre(acte, utilisateur, faux_pdf)
    assert preparer_envoi(facture) is None
    tache = Tache.objects.get(cle=cle_payeur(payeur.pk), statut=Tache.Statut.A_FAIRE)
    assert tache.type == Tache.Type.COORDONNEES_MANQUANTES
    assert acte.patient.nom not in tache.libelle
    assert not services.envois_de(facture).exists()
    assert Facture.objects.get(pk=facture.pk).statut == StatutFacture.EMISE


def test_brouillon_ne_s_envoie_pas(acte_d):
    (brouillon,) = preparer_brouillons(patient=acte_d.patient)
    with pytest.raises(TransitionInterdite):
        preparer_envoi(brouillon)


def test_aucune_note_de_seance_dans_le_message(acte_d, utilisateur, faux_pdf):
    secret = "Observation confidentielle fictive 4242"
    NoteSeance.objects.create(acte=acte_d, texte=secret)
    envoi = preparer_envoi(_emettre(acte_d, utilisateur, faux_pdf))
    assert secret not in envoi.objet and secret not in envoi.corps


# --- Annulation (décision D30) ----------------------------------------------------------------


def test_annulation_garde_le_numero_et_rend_les_actes_refacturables(acte_d, utilisateur,
                                                                    faux_pdf, horloge):
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    envoi = preparer_envoi(facture)  # préparé, pas parti
    cpam = Creance.objects.get(acte=acte_d, debiteur=Debiteur.CPAM)
    ancienne = Creance.objects.get(acte=acte_d, debiteur=Debiteur.PAYEUR)
    appels = faux_pdf.appels
    horloge.avancer(hours=2)
    annulee = annuler_facture(facture, "Erreur de payeur (test fictif)", utilisateur)
    assert annulee.statut == StatutFacture.ANNULEE and annulee.numero == "2026-0001"
    assert annulee.motif_annulation == "Erreur de payeur (test fictif)"
    assert annulee.annulee_par == utilisateur and annulee.annulee_le == horloge.instant
    # Aucune pièce, aucun numéro de la série « avoir », aucun envoi.
    assert not Avoir.objects.exists() and faux_pdf.appels == appels
    assert not Compteur.objects.filter(serie="avoir").exists()
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.ANNULE
    ancienne.refresh_from_db()
    assert ancienne.statut == StatutCreance.ANNULEE
    assert ancienne.motif == "Facture 2026-0001 annulée : Erreur de payeur (test fictif)"
    cpam.refresh_from_db()
    assert cpam.statut == StatutCreance.OUVERTE  # la part CPAM n'est pas facturée
    acte = Acte.objects.get(pk=acte_d.pk)
    assert not acte.est_fige
    nouvelle = Creance.objects.get(acte=acte, debiteur=Debiteur.PAYEUR, statut="ouverte")
    assert nouvelle.pk != ancienne.pk and nouvelle.facture is None
    assert Tache.objects.get(cle=cle_tache_facturer(acte.pk), statut="a_faire")
    # Refacturé avec un NOUVEAU numéro ; l'ancien ne resservira jamais.
    refaite = _emettre(acte, utilisateur, faux_pdf)
    assert refaite.numero == "2026-0002" and refaite.total == D("35.35")
    assert Facture.objects.filter(numero="2026-0001").count() == 1
    journal = Journal.objects.get(action="facture_annulee", objet_id=facture.pk)
    assert "Erreur de payeur" not in str(journal.detail)  # jamais le texte du motif


def test_annulation_motif_obligatoire_et_refus(acte_d, utilisateur, faux_pdf):
    (brouillon,) = preparer_brouillons(patient=acte_d.patient)
    with pytest.raises(TransitionInterdite):
        annuler_facture(brouillon, "motif", utilisateur)
    facture = emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    for motif in ("", "   ", None):
        with pytest.raises(ValueError):
            annuler_facture(facture, motif, utilisateur)
    with pytest.raises(ValueError):
        annuler_facture(facture, "motif", None)
    facture_payee(facture)
    with pytest.raises(TransitionInterdite) as refus:
        annuler_facture(facture, "motif", utilisateur)
    assert str(refus.value) == ("Cette facture est payée : il faudrait d'abord annuler le "
                                "paiement.")
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.PAYEE and not facture.motif_annulation


def test_annulation_deux_fois_refusee(acte_d, utilisateur, faux_pdf):
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    annuler_facture(facture, "motif fictif", utilisateur)
    with pytest.raises(TransitionInterdite):
        annuler_facture(facture, "motif fictif", utilisateur)
    assert Journal.objects.filter(action="facture_annulee").count() == 1


def test_facture_annulee_figee(acte_d, utilisateur, faux_pdf):
    from apps.facturation.models import ContenuFige

    facture = annuler_facture(_emettre(acte_d, utilisateur, faux_pdf), "motif", utilisateur)
    facture.total = D("1.00")
    with pytest.raises(ContenuFige):
        facture.save()


# --- Avoir HÉRITÉ (D30) : plus aucun écran ni service ne l'appelle ---------------------------


def test_avoir_annule_la_facture_et_rend_les_actes_refacturables(acte_d, utilisateur, faux_pdf):
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    cpam = Creance.objects.get(acte=acte_d, debiteur=Debiteur.CPAM)
    ancienne = Creance.objects.get(acte=acte_d, debiteur=Debiteur.PAYEUR)
    avoir = emettre_avoir(facture, "Erreur de payeur (test fictif)", utilisateur,
                          generer_pdf=faux_pdf)
    assert avoir.numero == "AV-2026-0001"
    assert avoir.montant == D("35.35") and avoir.document.type == "avoir"
    assert avoir.empreinte_pdf == avoir.document.empreinte
    assert facture.numero in faux_pdf.html[-1] and "35,35" in faux_pdf.html[-1]
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.ANNULEE and facture.numero == "2026-0001"
    ancienne.refresh_from_db()
    assert ancienne.statut == StatutCreance.ANNULEE and ancienne.motif == "Avoir AV-2026-0001"
    cpam.refresh_from_db()
    assert cpam.statut == StatutCreance.OUVERTE  # la part CPAM n'est pas facturée
    acte = Acte.objects.get(pk=acte_d.pk)
    assert not acte.est_fige
    nouvelle = Creance.objects.get(acte=acte, debiteur=Debiteur.PAYEUR, statut="ouverte")
    assert nouvelle.pk != ancienne.pk and nouvelle.facture is None
    assert Tache.objects.get(cle=cle_tache_facturer(acte.pk), statut="a_faire")
    refaite = _emettre(acte, utilisateur, faux_pdf)
    assert refaite.numero == "2026-0002" and refaite.total == D("35.35")
    assert Compteur.objects.get(serie="avoir").dernier_numero == 1
    assert Journal.objects.filter(action="emission_avoir", objet_id=avoir.pk).exists()


def test_avoir_refuse_sur_brouillon_payee_ou_sans_motif(acte_d, utilisateur, faux_pdf):
    (brouillon,) = preparer_brouillons(patient=acte_d.patient)
    with pytest.raises(TransitionInterdite):
        emettre_avoir(brouillon, "motif", utilisateur, generer_pdf=faux_pdf)
    facture = emettre(brouillon, utilisateur, generer_pdf=faux_pdf)
    with pytest.raises(ValueError):
        emettre_avoir(facture, "  ", utilisateur, generer_pdf=faux_pdf)
    facture_payee(facture)
    with pytest.raises(TransitionInterdite):
        emettre_avoir(facture, "motif", utilisateur, generer_pdf=faux_pdf)
    assert not Avoir.objects.exists()


def test_avoir_echec_du_pdf_ne_change_rien(acte_d, utilisateur, faux_pdf):
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    with pytest.raises(RuntimeError):
        emettre_avoir(facture, "motif fictif", utilisateur, generer_pdf=FauxPDF(echouer_au={1}))
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.EMISE
    assert Acte.objects.get(pk=acte_d.pk).est_fige
    assert not Compteur.objects.filter(serie="avoir", dernier_numero__gt=0).exists()
    avoir = emettre_avoir(facture, "motif fictif", utilisateur, generer_pdf=faux_pdf)
    assert avoir.numero == "AV-2026-0001"


def test_avoir_fige(acte_d, utilisateur, faux_pdf):
    from apps.facturation.models import ContenuFige

    avoir = emettre_avoir(_emettre(acte_d, utilisateur, faux_pdf), "motif fictif", utilisateur,
                          generer_pdf=faux_pdf)
    avoir.montant = D("1.00")
    with pytest.raises(ContenuFige):
        avoir.save()


# --- Attestation de droits ---------------------------------------------------------------


def test_attestation_obtenue_avant_facturation(acte_f, utilisateur):
    demande = DemandeAttestation.objects.get(acte=acte_f)
    (brouillon,) = preparer_brouillons(patient=acte_f.patient)
    resultat = attestation_obtenue(demande, utilisateur)
    assert resultat.demande.statut == StatutAttestation.OBTENUE
    assert not resultat.acte_facture and not resultat.bascule_possible
    assert resultat.circuit == "D"
    acte = Acte.objects.get(pk=acte_f.pk)
    assert acte.attestation_droits and acte.circuit == "D"
    creances = {c.debiteur: c.montant for c in Creance.objects.filter(acte=acte, statut="ouverte")}
    assert creances == {Debiteur.CPAM: D("53.02"), Debiteur.PAYEUR: D("35.35")}
    brouillon.refresh_from_db()
    assert brouillon.statut == StatutFacture.ANNULEE
    (nouveau,) = preparer_brouillons(patient=acte.patient)
    assert nouveau.type == TypeFacture.TICKET_MODERATEUR and nouveau.total == D("35.35")


def test_attestation_obtenue_apres_facturation_propose_la_bascule(acte_f, utilisateur, faux_pdf):
    facture = _emettre(acte_f, utilisateur, faux_pdf)
    demande = DemandeAttestation.objects.get(acte=acte_f)
    resultat = attestation_obtenue(demande, utilisateur)
    assert resultat.acte_facture and resultat.bascule_possible
    assert resultat.facture == facture and resultat.circuit == "F"
    # Rien d'automatique : facture et créances inchangées.
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.EMISE
    assert not Creance.objects.filter(acte=acte_f, debiteur=Debiteur.CPAM).exists()

    annulee = basculer_apres_attestation(demande, utilisateur, generer_pdf=faux_pdf)
    facture.refresh_from_db()
    # Bascule par annulation (D30) : la facture totale garde son numéro, aucun avoir.
    assert annulee == facture and facture.statut == StatutFacture.ANNULEE
    assert facture.numero == "2026-0001" and facture.total == D("88.37")
    assert facture.motif_annulation.startswith("Attestation de droits obtenue")
    assert not Avoir.objects.exists() and not Compteur.objects.filter(serie="avoir").exists()
    acte = Acte.objects.get(pk=acte_f.pk)
    assert acte.circuit == "D" and not acte.est_fige
    creances = {c.debiteur: c.montant for c in Creance.objects.filter(acte=acte, statut="ouverte")}
    assert creances == {Debiteur.CPAM: D("53.02"), Debiteur.PAYEUR: D("35.35")}
    nouvelle = _emettre(acte, utilisateur, faux_pdf)
    assert nouvelle.type == TypeFacture.TICKET_MODERATEUR and nouvelle.total == D("35.35")
    assert nouvelle.numero == "2026-0002"


def test_attestation_obtenue_apres_paiement_sans_bascule(acte_f, utilisateur, faux_pdf):
    facture = facture_payee(_emettre(acte_f, utilisateur, faux_pdf))
    resultat = attestation_obtenue(DemandeAttestation.objects.get(acte=acte_f), utilisateur)
    assert resultat.acte_facture and not resultat.bascule_possible
    with pytest.raises(TransitionInterdite):
        basculer_apres_attestation(resultat.demande, utilisateur, generer_pdf=faux_pdf)
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.PAYEE


def test_relance_et_non_obtention_de_l_attestation(acte_f):
    demande = DemandeAttestation.objects.get(acte=acte_f)
    demande = relancer_attestation(demande)
    demande = relancer_attestation(demande)
    assert demande.statut == StatutAttestation.RELANCEE and demande.nombre_relances == 2
    demande = attestation_non_obtenue(demande)
    assert demande.statut == StatutAttestation.NON_OBTENUE and demande.close_le
    with pytest.raises(TransitionInterdite):
        relancer_attestation(demande)


# --- Paiement et feuille de soins -------------------------------------------------------------


def test_facture_totale_payee_feuille_de_soins_a_faire(acte_f, utilisateur, faux_pdf):
    facture = facture_payee(_emettre(acte_f, utilisateur, faux_pdf))
    assert facture.statut == StatutFacture.PAYEE and facture.payee_le
    assert facture.statut_feuille_soins == StatutFeuilleSoins.A_FAIRE
    cle = services.cle_tache_feuille_soins(facture.pk)
    tache = Tache.objects.get(cle=cle, statut="a_faire")
    assert acte_f.patient.nom not in tache.libelle
    facture = marquer_feuille_soins(facture, StatutFeuilleSoins.ENVOYEE, utilisateur)
    assert facture.statut_feuille_soins == StatutFeuilleSoins.ENVOYEE
    assert not Tache.objects.filter(cle=cle, statut="a_faire").exists()
    assert facture_payee(facture).statut == StatutFacture.PAYEE  # idempotent


def test_ticket_moderateur_paye_sans_feuille_de_soins(acte_d, utilisateur, faux_pdf):
    facture = facture_payee(_emettre(acte_d, utilisateur, faux_pdf))
    assert facture.statut_feuille_soins == StatutFeuilleSoins.VIDE
    assert not Tache.objects.filter(cle=services.cle_tache_feuille_soins(facture.pk)).exists()


def test_brouillon_ne_se_paie_pas(acte_d):
    (brouillon,) = preparer_brouillons(patient=acte_d.patient)
    with pytest.raises(TransitionInterdite):
        facture_payee(brouillon)
    with pytest.raises(ValueError):
        marquer_feuille_soins(brouillon, "inconnu", None)


def test_facture_non_payee_annule_le_paiement_et_la_feuille_de_soins(db):
    """Retour en arrière de facture_payee : statut d'avant, feuille de soins sans objet."""
    from datetime import date

    from apps.facturation import services
    from apps.facturation.models import Facture, StatutFacture, StatutFeuilleSoins, TypeFacture
    from apps.referentiels.models import Lieu, Patient
    from apps.socle.models import Tache

    lieu = Lieu.objects.create(nom_affichage="Résidence fictive")
    patient = Patient.objects.create(nom="Testard", prenom="Odette", lieu_de_vie=lieu)
    facture = Facture.objects.create(
        patient=patient, type=TypeFacture.TOTAL, statut=StatutFacture.EMISE,
        numero="2026-9001", total="88.37", date_emission=date(2026, 3, 2),
    )
    services.facture_payee(facture)
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.PAYEE
    assert facture.statut_feuille_soins == StatutFeuilleSoins.A_FAIRE
    cle = services.cle_tache_feuille_soins(facture.pk)
    assert Tache.objects.filter(cle=cle, statut=Tache.Statut.A_FAIRE).exists()

    services.facture_non_payee(facture)
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.EMISE and facture.payee_le is None
    assert facture.statut_feuille_soins == ""
    assert not Tache.objects.filter(cle=cle, statut=Tache.Statut.A_FAIRE).exists()

    # Sans effet sur une facture qui n'est pas payée.
    assert services.facture_non_payee(facture).statut == StatutFacture.EMISE
