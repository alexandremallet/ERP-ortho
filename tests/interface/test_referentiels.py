"""Référentiels dans un vrai navigateur : arborescence (recherche, dépliage mémorisé,
rafraîchissement), création rapide, édition en ligne de la fiche patient, payeur par
défaut, archivage."""
import re

import pytest
from playwright.sync_api import expect

from .outils import attendre_edition, attendre_reponse, champ_bloc

pytestmark = pytest.mark.interface


def _patient(nom):
    from apps.referentiels.models import Patient
    return Patient.objects.get(nom=nom)


def test_recherche_au_fil_de_la_frappe_insensible_aux_accents(page, url):
    page.goto(url("/"))
    liste = page.locator("#arbre-liste")
    expect(liste).to_contain_text("BIDULARD Simone")
    with attendre_reponse(page, "/dossiers/arbre/", "GET"):
        page.locator("#arbre-q").press_sequentially("chimereau", delay=20)
    expect(liste).to_contain_text("CHIMÉREAU Odette")
    expect(liste).not_to_contain_text("BIDULARD Simone")
    # Le lieu du patient trouvé est déplié pour le montrer.
    expect(liste.get_by_role("link", name=re.compile("CHIMÉREAU Odette"))).to_be_visible()
    with attendre_reponse(page, "/dossiers/arbre/", "GET"):
        page.locator("#arbre-q").fill("zzz-introuvable")
    expect(liste).to_contain_text("Aucun lieu ni patient")


def test_depliage_d_un_lieu_memorise_apres_rechargement(page, url):
    page.goto(url("/"))
    noeud = page.locator("#arbre-liste details", has=page.get_by_role(
        "link", name="Résidence fictive Le Clos Imaginaire"))
    expect(noeud).not_to_have_attribute("open", "")
    # On touche le résumé hors du lien (qui, lui, ouvre la fiche du lieu).
    noeud.locator("summary .arbre-meta").tap()
    expect(noeud).to_have_attribute("open", "")
    expect(noeud.get_by_role("link", name=re.compile("FACTICEBERT Andrée"))).to_be_visible()
    page.reload()
    noeud = page.locator("#arbre-liste details", has=page.get_by_role(
        "link", name="Résidence fictive Le Clos Imaginaire"))
    expect(noeud).to_have_attribute("open", "")
    noeud.locator("summary .arbre-meta").tap()
    expect(noeud).not_to_have_attribute("open", "")
    page.reload()
    expect(page.locator("#arbre-liste details", has=page.get_by_role(
        "link", name="Résidence fictive Le Clos Imaginaire"))).not_to_have_attribute("open", "")


def test_creation_rapide_d_un_patient_puis_fiche_ouverte(page, url):
    page.goto(url("/"))
    with page.expect_navigation():
        page.get_by_role("link", name="+ Patient").tap()
    page.get_by_label("Nom", exact=True).fill("TESTINTERFACE")
    page.get_by_label("Prénom", exact=True).fill("Paulette")
    page.get_by_label("Lieu de vie").select_option(label="Résidence fictive Les Quatre Vents")
    page.get_by_label("Date de naissance").fill("1931-04-02")
    with page.expect_navigation():
        page.get_by_role("button", name="Créer").tap()
    expect(page).to_have_url(re.compile(r"/dossiers/patients/\d+/$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("TESTINTERFACE Paulette")
    # La fiche ouverte est mise en évidence dans l'arborescence.
    expect(page.locator("#arbre-liste a[aria-current=page]")).to_contain_text(
        "TESTINTERFACE Paulette")
    from apps.referentiels.models import Patient
    cree = Patient.objects.latest("pk")
    assert page.url.endswith(f"/dossiers/patients/{cree.pk}/")
    assert cree.prenom == "Paulette" and cree.date_naissance.isoformat() == "1931-04-02"


def test_fiche_patient_edition_en_ligne_texte_date_liste(page, url):
    patient = _patient("Chimérier")
    page.goto(url(f"/dossiers/patients/{patient.pk}/"))

    mutuelle = page.get_by_label("Mutuelle", exact=True)
    mutuelle.fill("Mutuelle fictive du test")
    with attendre_edition(page):
        mutuelle.press("Tab")
    expect(champ_bloc(page.get_by_label("Mutuelle", exact=True))).to_have_class(
        re.compile("champ-ok"))

    naissance = page.get_by_label("Date de naissance")
    naissance.fill("1930-01-15")
    with attendre_edition(page):
        naissance.press("Tab")
    expect(champ_bloc(page.get_by_label("Date de naissance"))).to_have_class(
        re.compile("champ-ok"))

    ald = page.get_by_label("ALD", exact=True)
    bloc_ald = champ_bloc(ald)
    expect(bloc_ald).to_have_class(re.compile("champ-vide-important"))  # ALD inconnue
    with attendre_edition(page):
        ald.select_option("oui")
    bloc_ald = champ_bloc(page.get_by_label("ALD", exact=True))
    expect(bloc_ald).to_have_class(re.compile("champ-ok"))
    expect(bloc_ald).not_to_have_class(re.compile("champ-vide-important"))

    page.reload()
    expect(page.get_by_label("Mutuelle", exact=True)).to_have_value("Mutuelle fictive du test")
    expect(page.get_by_label("Date de naissance")).to_have_value("1930-01-15")
    expect(page.get_by_label("ALD", exact=True)).to_have_value("oui")


def test_numero_de_securite_sociale_invalide_refuse_en_ligne(page, url):
    patient = _patient("Chimérier")
    page.goto(url(f"/dossiers/patients/{patient.pk}/"))
    champ = page.get_by_role("textbox", name=re.compile("sécurité sociale", re.I))
    champ.fill("12345")
    with attendre_edition(page) as info:
        champ.press("Tab")
    assert info.value.status == 422
    champ = page.get_by_role("textbox", name=re.compile("sécurité sociale", re.I))
    bloc = champ_bloc(champ)
    expect(bloc.locator(".erreurs")).to_be_visible()
    expect(champ).to_have_value("12345")
    # L'aide de l'écran reste affichée avec l'erreur (et le libellé ne change pas).
    expect(bloc.locator(".aide")).to_have_text("Facultatif, 15 chiffres.")
    champ.fill("")
    with attendre_edition(page):
        champ.press("Tab")
    bloc = champ_bloc(page.get_by_role("textbox", name=re.compile("sécurité sociale", re.I)))
    expect(bloc).to_have_class(re.compile("champ-ok"))
    expect(bloc.locator(".aide")).to_have_text("Facultatif, 15 chiffres.")


def test_fiche_d_appel_libelle_d_ecran_conserve(page, url):
    """« Note de l'appel » (libellé propre à la fiche d'appel) survit à l'enregistrement."""
    from apps.ordonnances.models import DemandeMedecin

    demande = next(d for d in DemandeMedecin.objects.select_related("medecin")
                   if not d.medecin.email and not d.medecin.adresse_apicrypt)
    page.goto(url(f"/ordonnances/demandes/{demande.pk}/"))
    note = page.locator("#fiche-appel").get_by_label("Note de l'appel", exact=True)
    note.fill("Rappeler après 14 h (note fictive)")
    with attendre_edition(page):
        note.press("Tab")
    expect(champ_bloc(page.locator("#fiche-appel").get_by_label("Note de l'appel", exact=True))
           ).to_have_class(re.compile("champ-ok"))


def test_arborescence_suit_le_changement_de_nom(page, url):
    patient = _patient("Chimérier")
    page.goto(url(f"/dossiers/patients/{patient.pk}/"))
    liste = page.locator("#arbre-liste")
    expect(liste).to_contain_text("CHIMÉRIER Thérèse")
    nom = page.locator(f"#ed-referentiels-patient-{patient.pk}-nom")
    nom.fill("Renommé-Interface")
    with page.expect_response(lambda r: "/dossiers/arbre/" in r.url):
        nom.press("Tab")
    expect(liste).to_contain_text("RENOMMÉ-INTERFACE Thérèse")
    expect(liste).not_to_contain_text("CHIMÉRIER Thérèse")
    # Le patient courant reste désigné dans l'arborescence rafraîchie.
    expect(liste.locator("a[aria-current=page]")).to_contain_text("RENOMMÉ-INTERFACE")


def test_payeur_par_defaut_bascule_d_un_lien_a_l_autre(page, url):
    from apps.referentiels.models import ContactPatient
    patient = _patient("Chimérinette")
    payeur, autre = (ContactPatient.objects.get(patient=patient, payeur_par_defaut=True),
                     ContactPatient.objects.get(patient=patient, payeur_par_defaut=False))
    page.goto(url(f"/dossiers/patients/{patient.pk}/"))
    liens = page.locator("#contacts li.lien-contact")
    expect(liens).to_have_count(2)

    def ligne(lien):
        return liens.filter(has=page.locator(".pastille", has_text=re.compile(
            f"^{lien.get_role_display()}$")))

    with page.expect_navigation():
        ligne(autre).get_by_role("button", name="Payeur par défaut").tap()
    expect(ligne(autre).locator(".pastille-accent")).to_have_text("Payeur par défaut")
    ligne_payeur = ligne(payeur)
    expect(ligne_payeur.locator(".pastille-accent")).to_have_count(0)
    expect(ligne_payeur.get_by_role("button", name="Payeur par défaut")).to_be_visible()
    autre.refresh_from_db(), payeur.refresh_from_db()
    assert autre.payeur_par_defaut and not payeur.payeur_par_defaut


def test_archiver_puis_voir_les_archives(page, url):
    patient = _patient("Postichebert")
    page.goto(url(f"/dossiers/patients/{patient.pk}/"))
    with page.expect_navigation():
        page.get_by_role("button", name="Archiver").tap()
    expect(page.locator(".messages")).to_contain_text("Archivé")
    expect(page.get_by_role("button", name="Désarchiver")).to_be_visible()
    # Fiche archivée : plus modifiable en ligne.
    expect(page.get_by_label("Mutuelle", exact=True)).to_be_disabled()
    page.goto(url("/"))
    liste = page.locator("#arbre-liste")
    expect(liste).not_to_contain_text("POSTICHEBERT Odette")
    case = page.get_by_label("Voir les archivés")
    with attendre_reponse(page, "/dossiers/arbre/", "GET"):
        case.check()
    expect(liste).to_contain_text("POSTICHEBERT Odette")
    archive = liste.locator("a.arbre-patient", has_text="POSTICHEBERT Odette")
    expect(archive).to_contain_text("archivé")
    expect(archive).to_have_class(re.compile("arbre-archive"))


def test_changement_de_lieu_vers_un_site_a_deux_entites_fenetre_obligatoire(page, url):
    """Décision D12 : choisir un lieu de vie qui facture séparément EHPAD et SMR ouvre une
    fenêtre qu'on ne ferme qu'en choisissant l'entité ou en gardant l'ancien lieu."""
    from apps.referentiels.models import Lieu

    patient = _patient("Chimérier")
    ancien = patient.lieu_de_vie
    site = Lieu.objects.get(nom_affichage="Pôle fictif des Sources")
    page.goto(url(f"/dossiers/patients/{patient.pk}/"))
    lieu = page.locator(f"#ed-referentiels-patient-{patient.pk}-lieu_de_vie")
    with attendre_edition(page):
        lieu.select_option(str(site.pk))
    fenetre = page.locator("dialog#fenetre-entite")
    expect(fenetre).to_be_visible()
    expect(fenetre).to_contain_text("Pôle fictif des Sources facture séparément")
    assert fenetre.evaluate("d => d.matches(':modal')") is True
    page.keyboard.press("Escape")
    expect(fenetre).to_be_visible()
    patient.refresh_from_db()
    assert patient.lieu_de_vie == ancien  # rien n'est enregistré avant le choix

    # « Garder l'ancien lieu de vie » : la fenêtre se ferme, le champ revient à l'ancien lieu.
    fenetre.get_by_role("button", name="Garder l'ancien lieu de vie").tap()
    expect(page.locator("dialog#fenetre-entite")).to_have_count(0)
    expect(page.locator(f"#ed-referentiels-patient-{patient.pk}-lieu_de_vie")).to_have_value(
        str(ancien.pk))

    with attendre_edition(page):
        page.locator(f"#ed-referentiels-patient-{patient.pk}-lieu_de_vie").select_option(
            str(site.pk))
    fenetre = page.locator("dialog#fenetre-entite")
    with page.expect_navigation():
        fenetre.get_by_role("button", name="EHPAD des Sources (fictif)").tap()
    patient.refresh_from_db()
    assert patient.lieu_de_vie == site
    assert patient.entite_facturation.nom == "EHPAD des Sources (fictif)"
    expect(page.locator(".messages")).to_contain_text("EHPAD des Sources (fictif)")
    expect(page.locator(f"#ed-referentiels-patient-{patient.pk}-lieu_de_vie")).to_have_value(
        str(site.pk))
    expect(page.locator("dialog#fenetre-entite")).to_have_count(0)


# --- Assistant : remplir une fiche contact depuis un texte collé ----------------------------


@pytest.mark.parametrize("largeur, hauteur", [(1440, 960), (960, 1440)])
def test_assistant_remplit_une_fiche_contact(nouvelle_page, url, largeur, hauteur):
    """Signature fictive collée sur la fiche d'un médecin, réponse simulée (aucun réseau),
    « Tout accepter » : les champs de la fiche se mettent à jour sans recharger la page."""
    from pathlib import Path

    from apps.assistant import essais, services
    from apps.assistant.models import DemandeIA
    from apps.referentiels import ia
    from apps.referentiels.models import Contact

    from .tactile import cibles_trop_petites, defilement_horizontal

    essais.allumer()
    contact = Contact.objects.filter(type="medecin", archive_le__isnull=True).order_by("pk").first()
    signature = (f"Dr {contact.prenom} {contact.nom.upper()}\nMédecin généraliste\n"
                 "Port. 06 12 34 56 78\nsecretariat.fictif@exemple.invalid\n00100 Ville-Exemple")
    page = nouvelle_page(viewport={"width": largeur, "height": hauteur})
    page.goto(url(f"/dossiers/contacts/{contact.pk}/"))
    page.get_by_label("Coller un texte (signature d'e-mail, en-tête…)", exact=True).fill(signature)
    with attendre_reponse(page, f"/dossiers/contacts/{contact.pk}/assistant/"):
        page.get_by_role("button", name="Remplir avec l'assistant").tap()
    bloc = page.locator("#assistant-texte .assistant-bloc")
    expect(bloc.locator(".assistant-sablier")).to_be_visible()
    demande = DemandeIA.objects.get(competence=ia.CODE, objet_id=contact.pk)
    reponse = {nom: None for nom in ia.SCHEMA["required"]}
    reponse.update(nom=contact.nom.upper(), telephone_portable="06 12 34 56 78",
                   email="secretariat.fictif@exemple.invalid", code_postal="00100",
                   ville="Ville-Exemple")
    with essais.reponses_simulees({ia.CODE: reponse}):
        services.traiter(demande)
    expect(bloc).to_contain_text("06 12 34 56 78", timeout=10_000)
    expect(bloc).to_contain_text("Ville-Exemple")
    assert defilement_horizontal(page) == 0
    # Cibles de l'assistant (les liens « patients liés » existants, au fil d'une liste, ne
    # relèvent pas de ce chantier).
    cibles = page.locator("#assistant-texte").locator("button:visible, textarea:visible, "
                                                       "summary:visible")
    for i in range(cibles.count()):
        boite = cibles.nth(i).bounding_box()
        assert boite["width"] >= 44 and boite["height"] >= 44, cibles.nth(i).inner_text()
    assert not [c for c in cibles_trop_petites(page, 44) if "Accepter" in c or "Ignorer" in c]
    if (largeur, hauteur) == (1440, 960):
        sorties = Path(__file__).resolve().parents[2] / "sorties"
        sorties.mkdir(exist_ok=True)
        page.locator("#assistant-texte").screenshot(path=str(sorties / "assistant-fiche-contact.png"))
    with attendre_reponse(page, "/assistant/propositions/tout-accepter/"):
        bloc.get_by_role("button", name="Tout accepter").tap()
    portable = page.locator(f"#contact-champs-{contact.pk} input[name=telephone_portable]")
    expect(portable).to_have_value("06 12 34 56 78", timeout=5_000)
    contact.refresh_from_db()
    assert contact.telephone_portable == "06 12 34 56 78"
    assert contact.code_postal == "00100" and contact.ville == "Ville-Exemple"
