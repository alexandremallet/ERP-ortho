"""Assistant « Remplir une fiche contact depuis un texte collé » (décision du 14/11/2026 ;
brief §6.1) : chaque valeur doit figurer dans le texte, contrôles de forme, seulement les
différences, acceptation champ par champ, création rapide pré-remplie. Réponses simulées,
aucun réseau ; texte, noms et adresses fictifs."""
import json
from urllib.parse import parse_qs, urlsplit

import pytest
from django.urls import reverse

from apps.assistant import essais, services
from apps.assistant.models import DemandeIA, Proposition, StatutDemande, StatutProposition
from apps.referentiels import ia
from apps.referentiels.models import Contact, TypeContact
from apps.socle.models import Journal

pytestmark = pytest.mark.django_db

TEXTE = """Dr Jeanne DUPOND-FICTIF
Médecin généraliste
12 rue des Essais Fictifs
Bâtiment B
00100 Ville-Exemple
Tél. : 01.23.45.67.89 — Port. 06 12 34 56 78
Secrétariat : +33 1 98 76 54 32
jeanne.dupond@exemple.invalid
Apicrypt : jeanne.dupond@fictif.apicrypt.invalid
MSSanté : jeanne.dupond@fictif.mssante.invalid
RPPS 10101234567 — ADELI 009912345"""

LU = {
    "civilite": "Dr", "nom": "DUPOND-FICTIF", "prenom": "Jeanne", "type": "medecin",
    "type_mots": "Médecin généraliste", "email": "jeanne.dupond@exemple.invalid",
    "adresse_apicrypt": "jeanne.dupond@fictif.apicrypt.invalid",
    "adresse_mssante": "jeanne.dupond@fictif.mssante.invalid",
    "telephone_portable": "0612345678", "telephone_fixe": "01.23.45.67.89",
    "telephone_secretariat": "+33 1 98 76 54 32", "adresse_ligne1": "12 rue des Essais Fictifs",
    "adresse_ligne2": "Bâtiment B", "code_postal": "00100", "ville": "Ville-Exemple",
    "rpps": "10101234567", "adeli": "009912345",
}
ATTENDU = {
    "civilite": "Dr", "nom": "DUPOND-FICTIF", "prenom": "Jeanne", "type": "medecin",
    "email": "jeanne.dupond@exemple.invalid",
    "adresse_apicrypt": "jeanne.dupond@fictif.apicrypt.invalid",
    "adresse_mssante": "jeanne.dupond@fictif.mssante.invalid",
    "telephone_portable": "06 12 34 56 78", "telephone_fixe": "01 23 45 67 89",
    "telephone_secretariat": "01 98 76 54 32", "adresse_numero": "12",
    "adresse_rue": "rue des Essais Fictifs", "adresse_complement": "Bâtiment B",
    "code_postal": "00100", "ville": "Ville-Exemple", "rpps": "10101234567",
    "adeli": "009912345",
}
TEMOINS = ("DUPOND", "Jeanne", "Essais", "01.23", "0612345678", "10101234567", "Ville-Exemple")


def lu(**autres):
    return {**LU, **autres}


@pytest.fixture
def contact(db):
    return Contact.objects.create(type=TypeContact.AUTRE, nom="Dupond-Fictif", prenom="Jeanne")


@pytest.fixture
def allume(db):
    return essais.allumer()


def lire(contact, reponse, texte=TEXTE, utilisateur=None):
    demande = ia.demander_pour_fiche(contact, texte, utilisateur)
    with essais.reponses_simulees({ia.CODE: reponse}) as client:
        services.traiter(demande)
    demande.refresh_from_db()
    return demande, client


def proposees(contact):
    return {p.champ: p for p in services.propositions_de(contact, competences=ia.CODE)}


# --- Chaque valeur doit figurer dans le texte ---------------------------------------------


def test_tout_ce_qui_est_ecrit_est_trouve():
    assert ia.champs_trouves(TEXTE, LU) == ATTENDU


@pytest.mark.parametrize("champ, valeur", [
    ("email", "autre.adresse@exemple.invalid"),          # e-mail inventé
    ("email", "jeanne.dupond@fictif.apicrypt.invalid"),  # adresse Apicrypt, pas un e-mail
    ("adresse_apicrypt", "jeanne.dupond@exemple.invalid"),
    ("telephone_portable", "06 99 99 99 99"),            # absent du texte
    ("telephone_portable", "01 23 45 67 89"),            # un fixe n'est pas un portable
    ("telephone_fixe", "06 12 34 56 78"),
    ("telephone_secretariat", "12345"),                  # pas un numéro français
    ("rpps", "1010123456"),                              # 10 chiffres
    ("rpps", "10101234568"),                             # 11 chiffres absents du texte
    ("adeli", "00991234"),
    ("code_postal", "00101"),
    ("code_postal", "1234"),
    ("nom", "MARTIN"),                                   # nom inventé
    ("prenom", "Jean"),                                  # pas un mot entier du texte
    ("ville", "Paris"),
    ("adresse_ligne1", "14 avenue Imaginaire"),
    ("type", "chirurgien"),                              # hors de la liste
    ("type_mots", "Pédiatre"),                           # justification absente du texte
    ("civilite", "Pr"),
])
def test_valeur_absente_ou_mal_formee_ecartee(champ, valeur):
    trouves = ia.champs_trouves(TEXTE, lu(**{champ: valeur}))
    cible = {"type_mots": "type", "adresse_ligne1": "adresse_rue"}.get(champ, champ)
    assert cible not in trouves


def test_telephones_avec_espaces_points_et_indicatif():
    texte = "Portable 06.12.34.56.78 ; fixe +33 (0)1 23 45 67 89 ; secrétariat 01-98-76-54-32"
    trouves = ia.champs_trouves(texte, {
        "telephone_portable": "06 12 34 56 78", "telephone_fixe": "0123456789",
        "telephone_secretariat": "+33198765432"})
    assert trouves == {"telephone_portable": "06 12 34 56 78",
                       "telephone_fixe": "01 23 45 67 89",
                       "telephone_secretariat": "01 98 76 54 32"}


def test_prenom_recopie_dans_le_nom_est_separe():
    trouves = ia.champs_trouves(TEXTE, {"nom": "Dr Jeanne DUPOND-FICTIF", "prenom": None})
    assert (trouves["nom"], trouves["prenom"]) == ("DUPOND-FICTIF", "Jeanne")


def test_un_numero_inclus_dans_un_plus_long_est_ecarte():
    assert "rpps" not in ia.champs_trouves("RPPS 101012345678", {"rpps": "10101234567"})


def test_reponse_hors_schema_type_inconnu(contact, allume):
    demande, _ = lire(contact, lu(type="chirurgien"))
    assert demande.statut != StatutDemande.TERMINEE
    assert not Proposition.objects.exists()


def test_question_courte_et_schema_strict(contact, allume):
    _, client = lire(contact, LU)
    (requete,) = client.requetes
    assert requete.schema["additionalProperties"] is False
    assert requete.schema["properties"]["type"]["enum"] == [*TypeContact.values, None]
    assert set(requete.schema["required"]) == set(requete.schema["properties"])
    assert TEXTE in requete.utilisateur
    assert len(requete.systeme) < 900 and requete.max_jetons <= 400


# --- Propositions : seulement les différences, champ par champ ------------------------------


def test_seulement_ce_qui_differe(contact, allume):
    contact.email = "JEANNE.DUPOND@exemple.invalid"
    contact.telephone_fixe = "01.23.45.67.89"
    contact.save()
    lire(contact, LU)
    champs = proposees(contact)
    assert "email" not in champs and "telephone_fixe" not in champs
    assert "nom" not in champs and "prenom" not in champs  # mêmes nom et prénom
    assert set(champs) == set(ATTENDU) - {"email", "telephone_fixe", "nom", "prenom"}
    assert champs["type"].valeur_affichee == "Médecin"
    assert "remplace « Autre »" in champs["type"].explication
    assert champs["telephone_portable"].libelle == "Téléphone portable"


def test_acceptation_champ_par_champ_puis_tout_accepter(contact, allume, django_user_model):
    utilisateur = django_user_model.objects.create_user(username="gestion-fictive")
    debut = Journal.objects.order_by("-pk").values_list("pk", flat=True).first() or 0
    lire(contact, LU, utilisateur=utilisateur)
    champs = proposees(contact)
    services.accepter(champs["telephone_portable"], utilisateur)
    contact.refresh_from_db()
    assert contact.telephone_portable == "06 12 34 56 78"
    assert contact.email == ""  # pas encore accepté
    services.ignorer(champs["civilite"], utilisateur)
    services.tout_accepter(contact, utilisateur, competences=ia.CODE)
    contact.refresh_from_db()
    assert contact.civilite == ""
    assert contact.type == TypeContact.MEDECIN
    assert contact.rpps == "10101234567" and contact.adeli == "009912345"
    assert (contact.adresse_numero, contact.adresse_rue, contact.code_postal, contact.ville) == (
        "12", "rue des Essais Fictifs", "00100", "Ville-Exemple")
    traces = Journal.objects.filter(pk__gt=debut, action="modification", objet_id=contact.pk)
    assert traces.filter(detail__champ="telephone_portable", detail__source="assistant").exists()
    # Journal sans le texte collé ni les valeurs.
    for entree in Journal.objects.filter(pk__gt=debut):
        texte = json.dumps(entree.detail, ensure_ascii=False)
        for temoin in TEMOINS:
            assert temoin not in texte, (entree.action, temoin)


def test_correction_refusee_si_mal_formee(contact, allume, django_user_model):
    from django.core.exceptions import ValidationError

    utilisateur = django_user_model.objects.create_user(username="gestion-fictive")
    lire(contact, LU)
    champs = proposees(contact)
    with pytest.raises(ValidationError):
        services.accepter(champs["rpps"], utilisateur, "12345")
    with pytest.raises(ValidationError):
        services.accepter(champs["telephone_portable"], utilisateur, "pas un numéro")
    assert proposees(contact)["rpps"].statut == StatutProposition.PROPOSEE


def test_nouveau_texte_perime_les_anciennes_propositions(contact, allume):
    lire(contact, LU)
    anciennes = list(proposees(contact).values())
    lire(contact, {**{k: None for k in LU}, "email": "jeanne.dupond@exemple.invalid"})
    for p in anciennes:
        p.refresh_from_db()
        assert p.statut == StatutProposition.PERIMEE
    assert set(proposees(contact)) == {"email"}


def test_texte_vide_ou_trop_long(contact, allume):
    from django.core.exceptions import ValidationError

    with pytest.raises(ValidationError):
        ia.demander_pour_fiche(contact, "   ")
    with pytest.raises(ValidationError):
        ia.demander_pour_fiche(contact, "x" * (ia.LONGUEUR_TEXTE_MAX + 1))


def test_rien_si_eteint(contact):
    assert ia.demander_pour_fiche(contact, TEXTE) is None
    assert not DemandeIA.objects.exists()


def test_exemple_du_mode_simule(contact, allume):
    demande = ia.demander_pour_fiche(contact, TEXTE)
    services.traiter(demande)  # réponse d'exemple (ASSISTANT_SIMULE)
    assert set(proposees(contact)) == {"email", "adresse_apicrypt", "adresse_mssante",
                                       "telephone_portable", "telephone_fixe", "code_postal"}


# --- Écrans -----------------------------------------------------------------------------------


def test_fiche_bloc_present_allume_absent_eteint(connecte, contact):
    url = reverse("referentiels:contact", args=[contact.pk])
    page = connecte.get(url).content.decode()
    assert "Remplir avec l&#x27;assistant" not in page and "Remplir avec l'assistant" not in page
    assert "assistant-change" not in page
    essais.allumer()
    page = connecte.get(url).content.decode()
    assert "Remplir avec l" in page
    assert reverse("referentiels:contact_texte", args=[contact.pk]) in page
    assert f'id="contact-champs-{contact.pk}"' in page
    assert page.count("assistant-change from:body delay:400ms") == 1


def test_fiche_coller_puis_accepter(connecte, contact):
    essais.allumer()
    url = reverse("referentiels:contact_texte", args=[contact.pk])
    reponse = connecte.post(url, {"texte": TEXTE}, HTTP_HX_REQUEST="true")
    assert reponse.status_code == 200
    assert reponse["HX-Trigger-After-Swap"] == "assistant-change"
    assert "assistant-sablier" in reponse.content.decode()
    demande = DemandeIA.objects.get(competence=ia.CODE)
    assert demande.entree["texte"] == TEXTE.strip()
    with essais.reponses_simulees({ia.CODE: LU}):
        services.traiter(demande)
    page = connecte.get(reverse("referentiels:contact", args=[contact.pk])).content.decode()
    assert "06 12 34 56 78" in page and "Tout accepter" in page
    champs = connecte.get(reverse("referentiels:contact_champs", args=[contact.pk]))
    assert champs.status_code == 200
    assert f'id="contact-champs-{contact.pk}"' in champs.content.decode()


def test_fiche_texte_vide_message(connecte, contact):
    essais.allumer()
    reponse = connecte.post(reverse("referentiels:contact_texte", args=[contact.pk]),
                            {"texte": ""}, HTTP_HX_REQUEST="true")
    assert "Collez d&#x27;abord un texte" in reponse.content.decode() \
        or "Collez d'abord un texte" in reponse.content.decode()
    assert not DemandeIA.objects.exists()


def _demande_de(reponse):
    return int(parse_qs(urlsplit(reponse["Location"]).query)["assistant"][0])


def test_creation_rapide_pre_remplie_puis_validee(connecte):
    essais.allumer()
    page = connecte.get(reverse("referentiels:creer_contact")).content.decode()
    assert reverse("referentiels:contact_texte_creation") in page
    reponse = connecte.post(reverse("referentiels:contact_texte_creation"),
                            {"texte": TEXTE, "type": "medecin"})
    assert reponse.status_code == 302
    pk = _demande_de(reponse)
    url = reponse["Location"]
    en_cours = connecte.get(url).content.decode()
    assert "L&#x27;assistant lit le texte" in en_cours or "L'assistant lit le texte" in en_cours
    etat = connecte.get(reverse("referentiels:contact_texte_creation_etat") + f"?assistant={pk}")
    assert "HX-Refresh" not in etat
    with essais.reponses_simulees({ia.CODE: LU}):
        services.traiter(DemandeIA.objects.get(pk=pk))
    etat = connecte.get(reverse("referentiels:contact_texte_creation_etat") + f"?assistant={pk}")
    assert etat["HX-Refresh"] == "true"
    assert not Proposition.objects.exists()  # pas d'objet : rien à accepter ailleurs
    page = connecte.get(url).content.decode()
    assert 'value="06 12 34 56 78"' in page and 'value="10101234567"' in page
    assert 'value="DUPOND-FICTIF"' in page
    assert not Contact.objects.exists()  # rien n'est créé sans le geste
    donnees = {**ATTENDU}
    reponse = connecte.post(url, donnees)
    assert reponse.status_code == 302
    cree = Contact.objects.get()
    assert cree.telephone_portable == "06 12 34 56 78" and cree.rpps == "10101234567"
    assert cree.type == TypeContact.MEDECIN
    trace = Journal.objects.get(action="creation", objet_id=cree.pk)
    assert TEXTE[:20] not in json.dumps(trace.detail, ensure_ascii=False)


def test_creation_rapide_doublon_signale(connecte, contact):
    contact.type = TypeContact.MEDECIN
    contact.save()
    essais.allumer()
    reponse = connecte.post(reverse("referentiels:contact_texte_creation"), {"texte": TEXTE})
    pk = _demande_de(reponse)
    with essais.reponses_simulees({ia.CODE: LU}):
        services.traiter(DemandeIA.objects.get(pk=pk))
    page = connecte.post(reponse["Location"], {**ATTENDU, "nom": "Dupond-Fictif"})
    html = page.content.decode()
    assert page.status_code == 200 and "Existe peut-être déjà" in html
    assert Contact.objects.count() == 1


def test_creation_eteint_sans_bloc(connecte):
    page = connecte.get(reverse("referentiels:creer_contact")).content.decode()
    assert reverse("referentiels:contact_texte_creation") not in page


def test_aides_a_la_demande_masquees_par_defaut(connecte, contact):
    """Décision D74 : coller un texte est une aide « à la demande » ; réglage éteint, ni la
    fiche ni la création rapide ne la proposent ; les propositions déjà déposées restent."""
    essais.allumer(aides_a_la_demande=False)
    url = reverse("referentiels:contact", args=[contact.pk])
    page = connecte.get(url).content.decode()
    assert reverse("referentiels:contact_texte", args=[contact.pk]) not in page
    assert "Coller un texte" not in page
    creation = connecte.get(reverse("referentiels:creer_contact")).content.decode()
    assert reverse("referentiels:contact_texte_creation") not in creation
    assert "Coller un texte" not in creation
    lire(contact, lu())  # une proposition déposée (aide allumée un autre jour, par exemple)
    page = connecte.get(url).content.decode()
    assert "Coller un texte" not in page and "jeanne.dupond@exemple.invalid" in page


def test_nouvelles_adresses_exigent_une_session(client, utilisateur, contact):
    for methode, url in [
        ("post", reverse("referentiels:contact_texte", args=[contact.pk])),
        ("get", reverse("referentiels:contact_champs", args=[contact.pk])),
        ("post", reverse("referentiels:contact_texte_creation")),
        ("get", reverse("referentiels:contact_texte_creation_etat")),
    ]:
        reponse = getattr(client, methode)(url, {"texte": TEXTE} if methode == "post" else {})
        assert reponse.status_code == 302, url
        assert reponse["Location"].startswith(reverse("socle:connexion")), url
    assert not DemandeIA.objects.exists()


def test_a_verifier_titre_et_lien(contact):
    from apps.assistant import registre

    competence = registre.competence(ia.CODE)
    assert competence.titre_objet(contact) == "Fiche contact DUPOND-FICTIF Jeanne"
    assert competence.url_objet(contact).startswith(
        reverse("referentiels:contact", args=[contact.pk]))


def test_meme_numero_en_fixe_et_en_secretariat_garde_une_fois():
    """Vu sur le vrai modèle : le même numéro rangé deux fois. Il reste au secrétariat."""
    texte = "Dr Paul EXEMPLE - Tél. secrétariat : 01 99 00 12 34"
    trouves = ia.champs_trouves(texte, {"telephone_fixe": "01 99 00 12 34",
                                        "telephone_secretariat": "01.99.00.12.34"})
    assert trouves.get("telephone_secretariat") == "01 99 00 12 34"
    assert "telephone_fixe" not in trouves
