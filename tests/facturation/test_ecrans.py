"""Écrans du lot 3 « Facturation des patients » (brief §1, §3, §6.5, §7 Factures, §12 lot 3)
— données fictives, faux générateur de PDF, envois en simulation."""
import html as html_lib
import re

import pytest
from django.urls import reverse

from apps.actes.models import NoteSeance, ZoneALDOrdonnance
from apps.documents.models import Envoi, StatutEnvoi
from apps.documents.pdf import EchecGenerationPDF
from apps.facturation import urls as urls_facturation
from apps.facturation.models import (
    Avoir,
    Compteur,
    Creance,
    Debiteur,
    DemandeAttestation,
    Facture,
    ParametresFacturation,
    StatutAttestation,
    StatutCreance,
    StatutFacture,
    StatutFeuilleSoins,
    TypeFacture,
)
from apps.facturation.services import emettre, facture_payee, preparer_brouillons
from apps.referentiels.coordonnees import cle_payeur
from apps.referentiels.models import ALD
from apps.referentiels.views import historique_patient
from apps.socle.middleware import CLE_ACTIVITE
from apps.socle.models import Journal, Tache
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import D

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}
CONFIRME = {"confirmation": "on"}
SECRET = "Observation confidentielle fictive 9191"


@pytest.fixture(autouse=True)
def generateur(settings, faux_pdf):
    """Le générateur de PDF des écrans est le faux générateur des tests."""
    settings.FACTURATION_GENERATEUR_PDF = faux_pdf
    return faux_pdf


def _page(client, url, status=200) -> str:
    reponse = client.get(url)
    assert reponse.status_code == status, (url, reponse.status_code)
    return reponse.content.decode()


def _brouillon(patient) -> Facture:
    (brouillon,) = preparer_brouillons(patient=patient)
    return brouillon


def _emettre(acte, utilisateur, faux_pdf) -> Facture:  # noqa: F811
    return emettre(_brouillon(acte.patient), utilisateur, generer_pdf=faux_pdf)


def _reference(patient, numero) -> str:
    return f"{patient.nom.upper()} {patient.prenom} – {numero}"


def _actions_formulaires(page: str) -> set[str]:
    return set(re.findall(r'<form[^>]*action="([^"]*)"', page))


def _boite(donnees):
    dossier = donnees / "simulation" / "boite_envoi"
    return sorted(dossier.glob("*")) if dossier.exists() else []


# --- Session et URL -----------------------------------------------------------------


def test_toutes_les_pages_exigent_une_session(client, utilisateur, acte_d, acte_f,  # noqa: F811
                                              faux_pdf):
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    brouillon = _brouillon(acte_f.patient)
    envoi = Envoi.objects.create(canal="email", adresse="x@exemple.invalid",
                                 objet_type="facturation.facture", objet_id=facture.pk)
    demande = DemandeAttestation.objects.get(acte=acte_f)
    adresses = [
        ("get", reverse("facturation:tableau")),
        ("post", reverse("facturation:preparer")),
        ("get", reverse("facturation:facture", args=[brouillon.pk])),
        ("post", reverse("facturation:emettre", args=[brouillon.pk])),
        ("post", reverse("facturation:abandonner", args=[brouillon.pk])),
        ("get", reverse("facturation:pdf", args=[facture.pk])),
        ("get", reverse("facturation:a_imprimer", args=[facture.pk])),
        ("post", reverse("facturation:remise_papier", args=[facture.pk])),
        ("post", reverse("facturation:logo")),
        ("post", reverse("facturation:preparer_envoi", args=[facture.pk])),
        ("get", reverse("facturation:envoi", args=[facture.pk, envoi.pk])),
        ("post", reverse("facturation:confirmer_envoi", args=[facture.pk, envoi.pk])),
        ("post", reverse("facturation:annuler_envoi", args=[facture.pk, envoi.pk])),
        ("post", reverse("facturation:annuler", args=[facture.pk])),
        ("post", reverse("facturation:avoir", args=[facture.pk])),  # ancienne adresse
        ("post", reverse("facturation:feuille_soins", args=[facture.pk])),
        ("get", reverse("facturation:pdf_avoir", args=[1])),
        ("get", reverse("facturation:attestations")),
        ("post", reverse("facturation:attestation_relancee", args=[demande.pk])),
        ("post", reverse("facturation:attestation_obtenue", args=[demande.pk])),
        ("post", reverse("facturation:attestation_non_obtenue", args=[demande.pk])),
        ("post", reverse("facturation:bascule", args=[demande.pk])),
        ("get", reverse("facturation:etablissements")),  # lot 6
        ("post", reverse("facturation:preparer_etablissement")),  # lot 6
        ("get", reverse("facturation:creances")),
        ("get", reverse("facturation:parametres")),
    ]
    assert len(adresses) == len(urls_facturation.urlpatterns)
    for methode, url in adresses:
        donnees = {**CONFIRME, "motif": "fictif", "statut": "envoyee"} if methode == "post" else {}
        reponse = getattr(client, methode)(url, donnees)
        assert reponse.status_code == 302, url
        assert reponse["Location"].startswith(reverse("socle:connexion")), url
    brouillon.refresh_from_db()
    facture.refresh_from_db()
    envoi.refresh_from_db()
    demande.refresh_from_db()
    assert brouillon.statut == StatutFacture.BROUILLON and brouillon.numero == ""
    assert facture.statut == StatutFacture.EMISE and not facture.motif_annulation
    assert not Avoir.objects.exists()
    assert envoi.statut == StatutEnvoi.A_CONFIRMER
    assert demande.statut == StatutAttestation.DEMANDEE


def test_aucune_url_de_suppression():
    for motif in urls_facturation.urlpatterns:
        texte = f"{motif.pattern} {motif.name}".lower()
        for interdit in ("suppr", "delete", "effac", "retir"):
            assert interdit not in texte, texte


def test_lien_facturation_dans_la_navigation(connecte):  # noqa: F811
    page = _page(connecte, reverse("facturation:tableau"))
    nav = re.search(r'<nav class="navigation".*?</nav>', page, re.S).group(0)
    assert f'href="{reverse("facturation:tableau")}" aria-current="page"' in nav
    assert ">Facturation<" in nav


def test_pages_principales_sans_ressource_externe(connecte, acte_d):  # noqa: F811
    brouillon = _brouillon(acte_d.patient)
    for url in (reverse("facturation:tableau"), reverse("facturation:facture", args=[brouillon.pk]),
                reverse("facturation:creances"), reverse("facturation:attestations"),
                reverse("facturation:parametres")):
        page = _page(connecte, url)
        assert "css/facturation.css" in page, url
        assert "http://" not in page and "https://" not in page, url
        assert "supprimer" not in page.lower(), url


# --- Critère du lot 3 : ticket modérateur, montant total, ALD ------------------------------


def test_parcours_ticket_moderateur(connecte, acte_d, generateur):  # noqa: F811
    patient = acte_d.patient
    tableau = _page(connecte, reverse("facturation:tableau"))
    zone = re.search(r'id="a-facturer".*?</section>', tableau, re.S).group(0)
    assert patient.reference in zone and "35,35" in zone
    assert str(patient.destinataire_facture()) in zone  # destinataire prévu
    assert "Préparer les factures" in zone

    reponse = connecte.post(reverse("facturation:preparer"))
    assert reponse.status_code == 302
    brouillon = Facture.objects.brouillons().get(patient=patient)
    assert brouillon.total == D("35.35") and brouillon.type == TypeFacture.TICKET_MODERATEUR
    zone = re.search(r'id="brouillons".*?</section>',
                     _page(connecte, reverse("facturation:tableau")), re.S).group(0)
    assert "Ticket modérateur" in zone and "35,35" in zone
    assert reverse("facturation:facture", args=[brouillon.pk]) in zone
    assert "Abandonner le brouillon" in zone

    url = reverse("facturation:facture", args=[brouillon.pk])
    apercu = _page(connecte, url)
    cadre = re.search(r'<iframe[^>]*srcdoc="([^"]*)"', apercu, re.S)
    assert cadre and "sandbox" in re.search(r"<iframe[^>]*>", apercu).group(0)
    contenu = html_lib.unescape(cadre.group(1))
    assert "BROUILLON" in contenu and "35,35" in contenu and patient.reference in contenu
    assert "2026-0001" in apercu and "indicatif" in apercu
    assert 'name="confirmation"' in apercu and "confirm(" not in apercu

    # Sans confirmation : rien n'est émis ni numéroté.
    refus = connecte.post(reverse("facturation:emettre", args=[brouillon.pk]))
    assert refus.status_code == 422
    assert "Cochez la case" in refus.content.decode()
    brouillon.refresh_from_db()
    assert brouillon.statut == StatutFacture.BROUILLON and brouillon.numero == ""
    assert not Compteur.objects.filter(dernier_numero__gt=0).exists()
    assert generateur.appels == 0

    # Avec confirmation : facture numérotée, fiche avec la référence de paiement.
    reponse = connecte.post(reverse("facturation:emettre", args=[brouillon.pk]), CONFIRME)
    assert reponse.status_code == 302 and reponse["Location"] == url
    facture = Facture.objects.get(pk=brouillon.pk)
    assert facture.numero == "2026-0001" and facture.statut == StatutFacture.EMISE
    fiche = _page(connecte, url)
    assert _reference(patient, "2026-0001") in fiche
    assert "Facture figée : pour la corriger, annulez-la puis refaites-la" in fiche
    assert "Annuler la facture…" in fiche
    assert "Ouvrir le PDF" in fiche and reverse("facturation:pdf", args=[facture.pk]) in fiche
    assert "35,35" in fiche and "01/04/2026" in fiche
    assert Journal.objects.filter(action="emission_facture").count() == 1  # pas de doublon


def test_facture_emise_sans_formulaire_de_modification(connecte, acte_d, utilisateur,  # noqa: F811
                                                       faux_pdf):
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    fiche = _page(connecte, reverse("facturation:facture", args=[facture.pk]))
    # Formulaires du socle présents sur toutes les pages : verrouillage et recherche.
    assert _actions_formulaires(fiche) <= {
        reverse("facturation:preparer_envoi", args=[facture.pk]), reverse("socle:verrouiller"),
        reverse("socle:recherche")}
    envois_htmx = set(re.findall(r'hx-post="([^"]*)"', fiche))
    assert all(adresse.startswith("/recherche/") for adresse in envois_htmx), envois_htmx
    assert "/edition/" not in fiche
    # Une émission de plus ne renumérote rien.
    connecte.post(reverse("facturation:emettre", args=[facture.pk]), CONFIRME)
    facture.refresh_from_db()
    assert facture.numero == "2026-0001"
    assert Journal.objects.filter(action="emission_facture").count() == 1


def test_sans_vitale_brouillon_du_montant_total(connecte, acte_f):  # noqa: F811
    connecte.post(reverse("facturation:preparer"))
    brouillon = Facture.objects.brouillons().get(patient=acte_f.patient)
    assert brouillon.type == TypeFacture.TOTAL and brouillon.total == D("88.37")
    zone = re.search(r'id="brouillons".*?</section>',
                     _page(connecte, reverse("facturation:tableau")), re.S).group(0)
    assert "Montant total" in zone and "88,37" in zone


def test_ald_avec_vitale_rien_a_facturer_et_creance_cpam(connecte, lieu, ancrer,  # noqa: F811
                                                         creer_acte, creer_patient, cabinet):
    ancrer(lieu)
    acte = creer_acte(creer_patient(lieu, ald=ALD.OUI), zone_ald_ordonnance=ZoneALDOrdonnance.ALD)
    assert acte.circuit == "C" and not acte.porte_deplacement
    tableau = _page(connecte, reverse("facturation:tableau"))
    assert "Aucun acte à facturer au payeur." in tableau
    connecte.post(reverse("facturation:preparer"))
    assert not Facture.objects.exists()

    creances = _page(connecte, reverse("facturation:creances"))
    cpam = re.search(r'id="debiteur-cpam".*?</section>', creances, re.S).group(0)
    ligne = next(l for l in re.findall(r"<tr>.*?</tr>", cpam, re.S)
                 if acte.patient.reference in l)
    assert "88,37" in ligne and "Paiement CPAM attendu" in ligne
    assert Creance.objects.get(acte=acte, debiteur=Debiteur.CPAM).montant == D("88.37")


def test_creances_prochaine_action_et_anciennete(connecte, acte_d, utilisateur, faux_pdf,  # noqa: F811
                                                 horloge):
    creances = _page(connecte, reverse("facturation:creances"))
    payeur = re.search(r'id="debiteur-payeur".*?</section>', creances, re.S).group(0)
    assert "À facturer" in payeur and "1 j" in payeur  # acte du 01/03, aujourd'hui 02/03
    _emettre(acte_d, utilisateur, faux_pdf)
    horloge.avancer(days=10)
    session = connecte.session  # dix jours sans activité verrouilleraient la session
    session[CLE_ACTIVITE] = horloge().timestamp()
    session.save()
    payeur = re.search(r'id="debiteur-payeur".*?</section>',
                       _page(connecte, reverse("facturation:creances")), re.S).group(0)
    assert "Facture à envoyer" in payeur and "2026-0001" in payeur and "10 j" in payeur
    assert "<form" not in re.search(r"<h1>.*", creances, re.S).group(0)  # lecture seule


# --- Erreurs à l'émission ------------------------------------------------------------------


def test_emission_sans_destinataire_refusee_en_clair(connecte, lieu, ancrer, creer_acte,  # noqa: F811
                                                     creer_patient, cabinet, generateur):
    ancrer(lieu)
    patient = creer_patient(lieu, payeur=None)
    creer_acte(patient)
    tableau = _page(connecte, reverse("facturation:tableau"))
    assert "aucun payeur : à renseigner" in tableau
    assert reverse("referentiels:patient", args=[patient.pk]) in tableau
    brouillon = _brouillon(patient)
    reponse = connecte.post(reverse("facturation:emettre", args=[brouillon.pk]), CONFIRME)
    assert reponse.status_code == 409
    page = reponse.content.decode()
    assert "Rien n&#x27;a été émis" in page or "Rien n'a été émis" in page
    assert "Aucun payeur ni représentant légal" in page
    brouillon.refresh_from_db()
    assert brouillon.numero == "" and generateur.appels == 0


def test_pdf_impossible_rien_n_est_numerote(connecte, acte_d, settings):  # noqa: F811
    def en_panne(html, destination):
        raise EchecGenerationPDF("navigateur fictif en panne")

    settings.FACTURATION_GENERATEUR_PDF = en_panne
    brouillon = _brouillon(acte_d.patient)
    reponse = connecte.post(reverse("facturation:emettre", args=[brouillon.pk]), CONFIRME)
    assert reponse.status_code == 409
    assert "Le PDF n" in reponse.content.decode() and "navigateur fictif en panne" in \
        reponse.content.decode()
    brouillon.refresh_from_db()
    assert brouillon.statut == StatutFacture.BROUILLON and brouillon.numero == ""
    assert not Compteur.objects.filter(dernier_numero__gt=0).exists()


def test_abandon_d_un_brouillon(connecte, acte_d):  # noqa: F811
    brouillon = _brouillon(acte_d.patient)
    reponse = connecte.post(reverse("facturation:abandonner", args=[brouillon.pk]))
    assert reponse.status_code == 302
    brouillon.refresh_from_db()
    assert brouillon.statut == StatutFacture.ANNULEE and brouillon.numero == ""
    assert Creance.objects.get(acte=acte_d, debiteur=Debiteur.PAYEUR).facture is None
    assert Journal.objects.filter(action="brouillon_abandonne", objet_id=brouillon.pk).exists()
    page = _page(connecte, reverse("facturation:facture", args=[brouillon.pk]))
    assert "Brouillon abandonné" in page and 'name="confirmation"' not in page
    assert acte_d.patient.reference in re.search(
        r'id="a-facturer".*?</section>', _page(connecte, reverse("facturation:tableau")),
        re.S).group(0)


def test_filtres_des_factures_emises(connecte, lieu, ancrer, creer_acte, creer_patient,  # noqa: F811
                                     cabinet, utilisateur, faux_pdf):
    ancrer(lieu)
    premiere = _emettre(creer_acte(creer_patient(lieu)), utilisateur, faux_pdf)
    seconde = _emettre(creer_acte(creer_patient(lieu)), utilisateur, faux_pdf)
    facture_payee(seconde)
    url = reverse("facturation:tableau")

    def numeros(page):
        zone = re.search(r'id="emises".*?</section>', page, re.S).group(0)
        return set(re.findall(r"20\d\d-\d{4}", zone))

    assert numeros(_page(connecte, url)) == {premiere.numero, seconde.numero}
    assert numeros(_page(connecte, f"{url}?statut=payee")) == {seconde.numero}
    assert numeros(_page(connecte, f"{url}?q={premiere.numero}")) == {premiere.numero}
    assert numeros(_page(connecte, f"{url}?q={seconde.patient.nom}")) == {seconde.numero}


# --- Envoi ---------------------------------------------------------------------------------


def test_envoi_apercu_puis_confirmation(connecte, acte_d, utilisateur, faux_pdf,  # noqa: F811
                                        donnees):
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    reference = _reference(acte_d.patient, facture.numero)
    reponse = connecte.post(reverse("facturation:preparer_envoi", args=[facture.pk]))
    assert reponse.status_code == 302
    envoi = Envoi.objects.get(objet_type="facturation.facture", objet_id=facture.pk)
    assert reponse["Location"] == reverse("facturation:envoi", args=[facture.pk, envoi.pk])
    assert envoi.statut == StatutEnvoi.A_CONFIRMER

    apercu = _page(connecte, reponse["Location"])
    objet = re.search(r'class="objet-message">(.*?)</dd>', apercu, re.S).group(1)
    corps = re.search(r'<pre class="corps-message">(.*?)</pre>', apercu, re.S).group(1)
    assert reference in html_lib.unescape(objet)
    assert reference in html_lib.unescape(corps) and "35,35" in corps
    assert facture.destinataire.email in apercu and "E-mail" in apercu
    assert "Facture 2026-0001.pdf" in apercu
    assert "SIMULATION" in apercu and "Confirmer et envoyer" in apercu
    # Rien n'est parti avant « Confirmer et envoyer ».
    assert _boite(donnees) == []
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.EMISE
    # Préparer de nouveau rend le même envoi, sans doublon.
    connecte.post(reverse("facturation:preparer_envoi", args=[facture.pk]))
    assert Envoi.objects.filter(objet_id=facture.pk).count() == 1

    reponse = connecte.post(reverse("facturation:confirmer_envoi", args=[facture.pk, envoi.pk]))
    assert reponse.status_code == 302
    facture.refresh_from_db()
    envoi.refresh_from_db()
    assert facture.statut == StatutFacture.ENVOYEE
    assert envoi.statut == StatutEnvoi.ENVOYE and envoi.simule
    assert len(_boite(donnees)) == 1
    fiche = _page(connecte, reverse("facturation:facture", args=[facture.pk]))
    historique = re.search(r'id="envois".*?</table>', fiche, re.S).group(0)
    assert "Envoyé (simulation)" in historique and "E-mail" in historique
    assert "Envoyée" in fiche
    assert Journal.objects.filter(action="facture_envoyee").count() == 1
    # Un second clic ne renvoie rien.
    connecte.post(reverse("facturation:confirmer_envoi", args=[facture.pk, envoi.pk]))
    assert len(_boite(donnees)) == 1


def test_envoi_annule_avant_depart(connecte, acte_d, utilisateur, faux_pdf, donnees):  # noqa: F811
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    connecte.post(reverse("facturation:preparer_envoi", args=[facture.pk]))
    envoi = Envoi.objects.get(objet_id=facture.pk)
    connecte.post(reverse("facturation:annuler_envoi", args=[facture.pk, envoi.pk]))
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.ANNULE
    reponse = connecte.post(reverse("facturation:confirmer_envoi", args=[facture.pk, envoi.pk]))
    assert reponse.status_code == 302
    assert _boite(donnees) == []
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.EMISE


def test_envoi_d_une_autre_facture_refuse(connecte, lieu, ancrer, creer_acte,  # noqa: F811
                                          creer_patient, cabinet, utilisateur, faux_pdf):
    ancrer(lieu)
    premiere = _emettre(creer_acte(creer_patient(lieu)), utilisateur, faux_pdf)
    seconde = _emettre(creer_acte(creer_patient(lieu)), utilisateur, faux_pdf)
    connecte.post(reverse("facturation:preparer_envoi", args=[premiere.pk]))
    envoi = Envoi.objects.get(objet_id=premiere.pk)
    url = reverse("facturation:confirmer_envoi", args=[seconde.pk, envoi.pk])
    assert connecte.post(url).status_code == 404
    envoi.refresh_from_db()
    assert envoi.statut == StatutEnvoi.A_CONFIRMER


def test_payeur_sans_coordonnees_aucun_envoi(connecte, lieu, ancrer, creer_acte,  # noqa: F811
                                             creer_patient, creer_contact, cabinet,
                                             utilisateur, faux_pdf, donnees):
    ancrer(lieu)
    payeur = creer_contact(email=False, adresse=False)
    facture = _emettre(creer_acte(creer_patient(lieu, payeur=payeur)), utilisateur, faux_pdf)
    fiche = _page(connecte, reverse("facturation:facture", args=[facture.pk]))
    assert "ni e-mail ni adresse postale" in fiche
    assert reverse("referentiels:contact", args=[payeur.pk]) in fiche

    reponse = connecte.post(reverse("facturation:preparer_envoi", args=[facture.pk]), follow=True)
    page = reponse.content.decode()
    assert "aucun envoi n&#x27;a été préparé" in page or "aucun envoi n'a été préparé" in page
    assert not Envoi.objects.filter(objet_id=facture.pk).exists()
    assert Tache.objects.filter(cle=cle_payeur(payeur.pk), statut=Tache.Statut.A_FAIRE).exists()
    assert _boite(donnees) == []
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.EMISE


# --- PDF -------------------------------------------------------------------------------


def test_pdf_servi_seulement_avec_une_session(client, connecte, acte_d, utilisateur,  # noqa: F811
                                              faux_pdf):
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    url = reverse("facturation:pdf", args=[facture.pk])
    reponse = connecte.get(url)
    assert reponse.status_code == 200
    assert reponse["Content-Type"] == "application/pdf"
    assert reponse["Content-Disposition"].startswith("inline")
    assert "2026-0001" in reponse["Content-Disposition"]
    assert reponse.content.startswith(b"%PDF-")
    assert "no-store" in reponse["Cache-Control"]

    connecte.logout()
    sans_session = client.get(url)
    assert sans_session.status_code == 302
    assert sans_session["Location"].startswith(reverse("socle:connexion"))


def test_pdf_altere_erreur_claire_sans_telechargement(connecte, acte_d, utilisateur,  # noqa: F811
                                                      faux_pdf):
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    facture.document.chemin_absolu.write_bytes(b"%PDF-1.4\n% contenu remplace\n%%EOF\n")
    reponse = connecte.get(reverse("facturation:pdf", args=[facture.pk]))
    assert reponse.status_code == 409
    assert reponse["Content-Type"].startswith("text/html")
    assert "Content-Disposition" not in reponse
    page = reponse.content.decode()
    assert "PDF indisponible" in page and "empreinte" in page
    assert b"%PDF-" not in reponse.content
    assert Journal.objects.filter(action="pdf_altere", objet_id=facture.pk).exists()

    facture.document.chemin_absolu.unlink()
    absent = connecte.get(reverse("facturation:pdf", args=[facture.pk]))
    assert absent.status_code == 409 and "introuvable" in absent.content.decode()


# --- Annulation (décision D30 : jamais d'avoir) et feuille de soins ------------------------

# Le mot « avoir » (une pièce comptable) ne doit plus apparaître à l'écran ; « savoir »,
# « pouvoir »… ne comptent pas.
MOT_AVOIR = re.compile(r"(?<![a-zà-ÿ])avoirs?(?![a-zà-ÿ])", re.I)


def _texte_visible(page: str) -> str:
    """Le texte de la page, sans balises, scripts ni attributs (adresses comprises)."""
    page = re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S | re.I)
    return html_lib.unescape(re.sub(r"<[^>]+>", " ", page))


def test_annuler_la_facture_motif_et_confirmation_obligatoires(connecte, acte_d, utilisateur,  # noqa: F811
                                                               faux_pdf):
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    url = reverse("facturation:annuler", args=[facture.pk])
    # L'ancienne adresse mène au même écran.
    assert "Annuler la facture" in _page(connecte, reverse("facturation:avoir",
                                                            args=[facture.pk]))
    page = _page(connecte, url)
    assert 'name="motif"' in page and 'name="confirmation"' in page
    assert "Annuler la facture" in page and not MOT_AVOIR.search(_texte_visible(page))

    sans_motif = connecte.post(url, {**CONFIRME, "motif": "   "})
    assert sans_motif.status_code == 422
    assert "Indiquez pourquoi vous annulez la facture" in html_lib.unescape(
        sans_motif.content.decode())
    sans_confirmation = connecte.post(url, {"motif": "Erreur de payeur (fictif)"})
    assert sans_confirmation.status_code == 422
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.EMISE

    appels = faux_pdf.appels
    reponse = connecte.post(url, {**CONFIRME, "motif": "Erreur de payeur (fictif)"})
    assert reponse.status_code == 302
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.ANNULEE and facture.numero == "2026-0001"
    assert facture.motif_annulation == "Erreur de payeur (fictif)"
    assert facture.annulee_par == utilisateur
    assert not Avoir.objects.exists() and faux_pdf.appels == appels  # aucune pièce produite
    assert not Compteur.objects.filter(serie="avoir").exists()
    fiche = _page(connecte, reverse("facturation:facture", args=[facture.pk]))
    assert "Facture annulée" in fiche and "Erreur de payeur (fictif)" in fiche
    assert "Préparer l" not in fiche  # une facture annulée ne s'envoie plus
    assert not MOT_AVOIR.search(_texte_visible(fiche))
    assert Journal.objects.filter(action="facture_annulee", objet_id=facture.pk).count() == 1
    # Les actes reviennent dans « À facturer » et se refacturent sous un NOUVEAU numéro.
    tableau = _page(connecte, reverse("facturation:tableau"))
    assert acte_d.patient.reference in re.search(r'id="a-facturer".*?</section>', tableau,
                                                 re.S).group(0)
    assert not MOT_AVOIR.search(_texte_visible(tableau))
    nouvelle = _emettre(acte_d, utilisateur, faux_pdf)
    assert nouvelle.numero == "2026-0002" and nouvelle.total == D("35.35")


def test_annulation_refusee_sur_facture_payee(connecte, acte_d, utilisateur, faux_pdf):  # noqa: F811
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    facture_payee(facture)
    url = reverse("facturation:annuler", args=[facture.pk])
    page = html_lib.unescape(_page(connecte, url))
    assert "Cette facture est payée : il faudrait d'abord annuler le paiement" in page
    assert 'name="motif"' not in page
    reponse = connecte.post(url, {**CONFIRME, "motif": "fictif"})
    assert reponse.status_code == 409
    assert "il faudrait d'abord annuler le paiement" in html_lib.unescape(
        reponse.content.decode())
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.PAYEE
    fiche = html_lib.unescape(_page(connecte, reverse("facturation:facture", args=[facture.pk])))
    assert "il faudrait d'abord annuler le paiement" in fiche
    assert "Annuler la facture…" not in fiche


def test_pages_de_facturation_sans_le_mot_avoir(connecte, acte_d, acte_f, utilisateur,  # noqa: F811
                                                faux_pdf):
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    totale = _emettre(acte_f, utilisateur, faux_pdf)
    demande = DemandeAttestation.objects.get(acte=acte_f)
    connecte.post(reverse("facturation:attestation_obtenue", args=[demande.pk]))
    urls = [
        reverse("facturation:tableau"),
        reverse("facturation:facture", args=[facture.pk]),
        reverse("facturation:facture", args=[totale.pk]),
        reverse("facturation:annuler", args=[facture.pk]),
        reverse("facturation:bascule", args=[demande.pk]),
        reverse("facturation:attestations") + "?statut=toutes",
        reverse("facturation:creances"),
        reverse("facturation:parametres"),
        reverse("facturation:etablissements"),
    ]
    for url in urls:
        reponse = connecte.get(url)
        assert reponse.status_code in (200, 422), url
        assert not MOT_AVOIR.search(_texte_visible(reponse.content.decode())), url


def test_feuille_de_soins_d_une_facture_totale_payee(connecte, acte_f, utilisateur,  # noqa: F811
                                                     faux_pdf):
    facture = _emettre(acte_f, utilisateur, faux_pdf)
    url_fiche = reverse("facturation:facture", args=[facture.pk])
    assert "Feuille de soins papier" not in _page(connecte, url_fiche)
    facture_payee(facture)
    fiche = _page(connecte, url_fiche)
    assert "Feuille de soins papier" in fiche and "À faire" in fiche
    reponse = connecte.post(reverse("facturation:feuille_soins", args=[facture.pk]),
                            {"statut": StatutFeuilleSoins.ENVOYEE})
    assert reponse.status_code == 302
    facture.refresh_from_db()
    assert facture.statut_feuille_soins == StatutFeuilleSoins.ENVOYEE
    connecte.post(reverse("facturation:feuille_soins", args=[facture.pk]), {"statut": "inconnu"})
    facture.refresh_from_db()
    assert facture.statut_feuille_soins == StatutFeuilleSoins.ENVOYEE


# --- Attestation de droits et bascule ---------------------------------------------------------


def test_attestation_obtenue_bascule_apres_confirmation(connecte, acte_f, utilisateur,  # noqa: F811
                                                        faux_pdf):
    facture = _emettre(acte_f, utilisateur, faux_pdf)
    demande = DemandeAttestation.objects.get(acte=acte_f)
    liste = _page(connecte, reverse("facturation:attestations"))
    assert acte_f.patient.reference in liste and facture.numero in liste
    for bouton in ("Relancée", "Obtenue", "Non obtenue"):
        assert f">{bouton}</button>" in liste

    connecte.post(reverse("facturation:attestation_relancee", args=[demande.pk]))
    demande.refresh_from_db()
    assert demande.statut == StatutAttestation.RELANCEE and demande.nombre_relances == 1

    reponse = connecte.post(reverse("facturation:attestation_obtenue", args=[demande.pk]))
    assert reponse.status_code == 302
    assert reponse["Location"] == reverse("facturation:bascule", args=[demande.pk])
    demande.refresh_from_db()
    facture.refresh_from_db()
    assert demande.statut == StatutAttestation.OBTENUE
    assert facture.statut == StatutFacture.EMISE and not Avoir.objects.exists()  # rien d'automatique

    proposition = _page(connecte, reponse["Location"])
    assert "Basculer vers l&#x27;Assurance Maladie" in proposition \
        or "Basculer vers l'Assurance Maladie" in proposition
    assert "88,37" in proposition and 'name="confirmation"' in proposition
    obtenues = _page(connecte, reverse("facturation:attestations") + "?statut=obtenue")
    assert reverse("facturation:bascule", args=[demande.pk]) in obtenues

    sans_confirmation = connecte.post(reverse("facturation:bascule", args=[demande.pk]))
    assert sans_confirmation.status_code == 422
    facture.refresh_from_db()
    assert facture.statut == StatutFacture.EMISE

    reponse = connecte.post(reverse("facturation:bascule", args=[demande.pk]), CONFIRME)
    assert reponse.status_code == 302
    facture.refresh_from_db()
    acte_f.refresh_from_db()
    # Bascule par annulation de la facture totale (D30) : aucun avoir, le numéro reste.
    assert facture.statut == StatutFacture.ANNULEE and not Avoir.objects.exists()
    assert facture.numero == "2026-0001" and facture.motif_annulation
    assert acte_f.circuit == "D"
    nouvelle = Creance.objects.get(acte=acte_f, debiteur=Debiteur.PAYEUR,
                                   statut=StatutCreance.OUVERTE)
    assert nouvelle.montant == D("35.35")
    zone = re.search(r'id="a-facturer".*?</section>',
                     _page(connecte, reverse("facturation:tableau")), re.S).group(0)
    assert acte_f.patient.reference in zone and "35,35" in zone
    # La proposition ne revient plus.
    assert connecte.get(reverse("facturation:bascule", args=[demande.pk])).status_code == 302


def test_attestation_obtenue_avant_facturation_sans_bascule(connecte, acte_f):  # noqa: F811
    demande = DemandeAttestation.objects.get(acte=acte_f)
    reponse = connecte.post(reverse("facturation:attestation_obtenue", args=[demande.pk]))
    assert reponse.status_code == 302
    assert reponse["Location"].startswith(reverse("facturation:attestations"))
    acte_f.refresh_from_db()
    assert acte_f.circuit == "D" and not Avoir.objects.exists()


def test_attestation_non_obtenue(connecte, acte_f):  # noqa: F811
    demande = DemandeAttestation.objects.get(acte=acte_f)
    connecte.post(reverse("facturation:attestation_non_obtenue", args=[demande.pk]),
                  {"filtre": "en_cours"})
    demande.refresh_from_db()
    assert demande.statut == StatutAttestation.NON_OBTENUE
    page = _page(connecte, reverse("facturation:attestations") + "?statut=non_obtenue")
    assert acte_f.patient.reference in page and "Non obtenue" in page


# --- Paramètres --------------------------------------------------------------------------------


def test_parametres_edition_en_ligne(connecte):  # noqa: F811
    ParametresFacturation.charger()
    page = _page(connecte, reverse("facturation:parametres"))
    assert "ne change plus rien une fois la série commencée" in page
    assert reverse("facturation:parametres") in _page(connecte, reverse("facturation:tableau"))
    url = "/edition/facturation/parametresfacturation/1/echeance_jours/"
    assert f'hx-post="{url}"' in page
    reponse = connecte.post(url, {"echeance_jours": "45"}, **HX)
    assert reponse.status_code == 200 and "Enregistré ✓" in reponse.content.decode()
    relue = _page(connecte, reverse("facturation:parametres"))
    assert re.search(r'name="echeance_jours"[^>]*value="45"', relue)
    assert ParametresFacturation.charger().echeance_jours == 45
    # Un modèle d'e-mail sans {reference} est refusé.
    refus = connecte.post("/edition/facturation/parametresfacturation/1/modele_objet_facture/",
                          {"modele_objet_facture": "Votre facture"}, **HX)
    assert refus.status_code == 422


def test_parametres_signalent_la_serie_commencee(connecte, acte_d, utilisateur,  # noqa: F811
                                                 faux_pdf):
    assert "Série des factures commencée" not in _page(connecte, reverse("facturation:parametres"))
    _emettre(acte_d, utilisateur, faux_pdf)
    page = _page(connecte, reverse("facturation:parametres"))
    assert "Série des factures commencée" in page and "2026-0002" in page


# --- Historique et confidentialité --------------------------------------------------------------


def test_historique_du_patient(connecte, acte_d, utilisateur, faux_pdf):  # noqa: F811
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    url = reverse("facturation:facture", args=[facture.pk])
    elements = [e for e in historique_patient(acte_d.patient) if e[2] == url]
    assert len(elements) == 1
    quand, libelle, _ = elements[0]
    assert quand == facture.date_emission
    assert libelle.startswith("Facture 2026-0001 — 35,35") and libelle.endswith("émise")
    fiche = _page(connecte, reverse("referentiels:patient", args=[acte_d.patient.pk]))
    assert "Facture 2026-0001" in fiche


def test_aucune_note_de_seance_dans_les_pages(connecte, acte_d, acte_f, utilisateur,  # noqa: F811
                                               faux_pdf):
    NoteSeance.objects.create(acte=acte_d, texte=SECRET)
    NoteSeance.objects.create(acte=acte_f, texte=SECRET)
    brouillon = _brouillon(acte_f.patient)
    facture = _emettre(acte_d, utilisateur, faux_pdf)
    connecte.post(reverse("facturation:preparer_envoi", args=[facture.pk]))
    envoi = Envoi.objects.get(objet_id=facture.pk)
    demande = DemandeAttestation.objects.get(acte=acte_f)
    urls = [
        reverse("facturation:tableau"),
        reverse("facturation:facture", args=[brouillon.pk]),
        reverse("facturation:facture", args=[facture.pk]),
        reverse("facturation:envoi", args=[facture.pk, envoi.pk]),
        reverse("facturation:annuler", args=[facture.pk]),
        reverse("facturation:creances"),
        reverse("facturation:attestations"),
        reverse("facturation:attestations") + "?statut=toutes",
        reverse("facturation:parametres"),
    ]
    for url in urls:
        assert SECRET not in _page(connecte, url), url
    connecte.post(reverse("facturation:attestation_obtenue", args=[demande.pk]))
    assert SECRET not in _page(connecte, reverse("facturation:attestations") + "?statut=toutes")
