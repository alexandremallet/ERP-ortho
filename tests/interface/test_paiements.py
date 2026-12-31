"""Revue hebdomadaire dans un vrai navigateur : import du relevé (sélecteur et
glisser-déposer), validation d'une proposition, rapprochement à la main avec total en
direct, chèque et remise, étape 4 verrouillée puis ouverte, lot de relances, exports."""
import re
from datetime import date

import pytest
from playwright.sync_api import expect

from .outils import deposer_fichier

pytestmark = pytest.mark.interface


def ofx(transactions) -> str:
    blocs = "".join(
        "<STMTTRN>\n<TRNTYPE>CREDIT\n"
        f"<DTPOSTED>{jour:%Y%m%d}\n<TRNAMT>{montant}\n<FITID>{fitid}\n"
        f"<NAME>{libelle}\n</STMTTRN>\n"
        for jour, montant, libelle, fitid in transactions)
    return ("OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nCHARSET:1252\n\n"
            "<OFX>\n<BANKMSGSRSV1>\n<STMTTRNRS>\n<STMTRS>\n<BANKTRANLIST>\n"
            f"{blocs}</BANKTRANLIST>\n</STMTRS>\n</STMTTRNRS>\n</BANKMSGSRSV1>\n</OFX>\n")


def _facture_a_payer():
    from apps.facturation.models import Facture

    for f in Facture.objects.filter(statut="envoyee", lieu__isnull=True,
                                    origine="").order_by("pk"):
        if f.patient_id and f.total and f.total > 0:
            return f
    for f in Facture.objects.filter(statut="envoyee", lieu__isnull=True).order_by("pk"):
        if f.patient_id and f.total:
            return f
    raise AssertionError("Aucune facture envoyée à payer.")


def _releve_pour(facture, fitid="INTERFACE-1"):
    libelle = f"VIR {facture.patient.nom.upper()} {facture.patient.prenom.upper()} {facture.numero}"
    montant = f"{facture.total:.2f}"
    return ofx([(date(2026, 11, 10), montant, libelle, fitid)]).encode("cp1252"), libelle


def _importer(page, url, contenu, maniere):
    page.goto(url("/relances/revue/?etape=1"))
    if maniere == "selecteur":
        page.locator("form.form-import input[type=file]").set_input_files(
            {"name": "releve-fictif.ofx", "mimeType": "application/x-ofx", "buffer": contenu})
    else:
        deposer_fichier(page, "[data-zone-depot]", "releve-fictif.ofx", contenu,
                        "application/x-ofx")
    expect(page.locator("[data-nom-fichier]")).to_have_text("releve-fictif.ofx")
    with page.expect_navigation():
        page.get_by_role("button", name="Importer le relevé").tap()
    rapport = page.locator(".rapport-import")
    expect(rapport).to_be_visible()
    expect(rapport).to_contain_text("OFX")
    return rapport


@pytest.mark.parametrize("maniere", ["selecteur", "glisser_deposer"])
def test_import_du_releve_puis_validation_d_un_clic(page, url, maniere):
    from apps.paiements.models import LigneReleve

    facture = _facture_a_payer()
    contenu, libelle = _releve_pour(facture)
    page.goto(url("/relances/revue/"))
    expect(page.locator(".etapes-revue li").nth(3)).to_contain_text("verrouillée")
    rapport = _importer(page, url, contenu, maniere)
    expect(rapport.locator("div:has(dt:text-is('Nouvelles')) dd")).to_have_text("1")
    # Étape 4 déverrouillée par le relevé de la semaine.
    expect(page.locator(".etapes-revue li").nth(3)).not_to_contain_text("verrouillée")

    page.goto(url("/relances/revue/?etape=2"))
    ligne = LigneReleve.objects.get(identifiant_banque="INTERFACE-1")
    carte = page.locator(f"#ligne-{ligne.pk}")
    expect(carte).to_contain_text(libelle)
    expect(carte.locator(".proposition-tete")).to_contain_text(facture.numero)
    with page.expect_navigation():
        carte.locator(".proposition-tete").get_by_role("button", name="Valider").tap()
    expect(page.locator(f"#ligne-{ligne.pk}")).to_have_count(0)
    facture.refresh_from_db()
    assert facture.statut == "payee"
    ligne.refresh_from_db()
    assert ligne.statut == "rapprochee"


def test_rapprochement_a_la_main_total_reparti_en_direct(page, url):
    from apps.paiements.models import LigneReleve

    ligne = LigneReleve.objects.filter(statut__in=["a_rapprocher", "a_expliquer"]).order_by(
        "pk").first()
    page.goto(url(f"/paiements/lignes/{ligne.pk}/rapprocher/"))
    formulaire = page.locator("form[data-repartition]")
    total = formulaire.locator("[data-total-reparti]")
    reste = formulaire.locator("[data-reste]")
    expect(total).to_have_text("0,00 €")
    champs = formulaire.locator(".champ-montant")
    if champs.count() == 0:
        page.locator("input[name=q]").first.fill("")
        formulaire.get_by_role("button", name="Chercher").tap()
    assert champs.count() > 0, "Aucune créance proposée au rapprochement."
    champs.first.press_sequentially("1,5", delay=30)
    expect(total).to_have_text("1,50 €")
    champs.first.fill("")
    champs.first.press_sequentially("10", delay=30)
    expect(total).to_have_text("10,00 €")
    # « Solde » remplit le champ avec le solde de la créance.
    formulaire.locator("[data-remplir]").first.tap()
    solde = champs.first.get_attribute("data-solde")
    assert champs.first.input_value() == solde
    expect(total).not_to_have_text("10,00 €")
    expect(reste).not_to_have_text("—")


def test_cheque_saisi_puis_remise(page, url):
    from apps.paiements.models import Paiement, RemiseCheques

    page.goto(url("/relances/revue/?etape=3"))
    with page.expect_navigation():
        page.get_by_role("link", name="Saisir un chèque reçu").tap()
    page.get_by_label("Date du chèque").fill("2026-11-11")
    page.get_by_label("Montant du chèque (€)").fill("12,34")
    page.get_by_label("Numéro du chèque", exact=True).fill("0001234")
    case = page.locator("input[name=creances]").first
    case.locator("xpath=ancestor::label[1]").tap()
    expect(case).to_be_checked()
    avant = set(Paiement.objects.values_list("pk", flat=True))
    with page.expect_navigation():
        page.get_by_role("button", name="Enregistrer le chèque").tap()
    cheque = Paiement.objects.exclude(pk__in=avant).get()
    assert str(cheque.montant) == "12.34"
    page.goto(url("/relances/revue/?etape=3"))
    ligne = page.locator("#cheques tr", has_text="0001234")
    expect(ligne).to_have_count(1)
    expect(ligne.locator("input[name=cheques]")).to_be_checked()
    page.locator("#cheques input[type=date]").fill("2026-11-12")
    remises = RemiseCheques.objects.count()
    with page.expect_navigation():
        page.get_by_role("button", name="Créer la remise avec les chèques cochés").tap()
    assert RemiseCheques.objects.count() == remises + 1
    cheque.refresh_from_db()
    assert cheque.remise_id is not None


def test_lot_de_relances_apres_le_releve(page, url):
    from apps.relances.models import STATUTS_EN_COURS, Relance

    page.goto(url("/relances/revue/?etape=4"))
    expect(page.locator(".verrou-relances")).to_be_visible()
    expect(page.get_by_role("button", name="Préparer les relances cochées")).to_have_count(0)
    contenu = ofx([(date(2026, 11, 10), "1.00", "VIR FICTIF SANS REFERENCE", "INTERFACE-R")]
                  ).encode("cp1252")
    _importer(page, url, contenu, "selecteur")
    page.goto(url("/relances/revue/?etape=4"))
    expect(page.locator(".verrou-relances")).to_have_count(0)
    cartes = page.locator("#a-preparer article.carte-relance")
    assert cartes.count() >= 1, "Le jeu fictif doit avoir au moins une relance due."
    # Une relance sans destinataire dit pourquoi et où agir (plus de cadre vide).
    for i in range(cartes.count()):
        c = cartes.nth(i)
        if c.locator("input[name^=dest_]").count() == 0:
            expect(c.locator(".sans-destinataire")).to_contain_text("Aucun destinataire")
    carte = cartes.filter(has=page.locator("input[name^=dest_]")).first
    destinataire = carte.locator(".destinataire input[name^=dest_]").first
    etat_initial = destinataire.is_checked()
    destinataire.locator("xpath=ancestor::label[1]").tap()
    expect(destinataire).to_be_checked(checked=not etat_initial)
    if etat_initial:  # on garde au moins le destinataire par défaut
        destinataire.locator("xpath=ancestor::label[1]").tap()
        expect(destinataire).to_be_checked()
    en_cours_avant = Relance.objects.filter(statut__in=STATUTS_EN_COURS).count()
    envoyees_avant = Relance.objects.filter(statut="envoyee").count()
    with page.expect_navigation():
        page.get_by_role("button", name="Préparer les relances cochées").tap()
    assert Relance.objects.filter(statut__in=STATUTS_EN_COURS).count() > en_cours_avant
    assert Relance.objects.filter(statut="envoyee").count() == envoyees_avant
    lot = page.locator("#form-lot")
    expect(lot).to_be_visible()
    expect(lot.locator(".apercu-envoi, .corps-message").first).to_be_visible()
    # « Valider le lot » exige sa case de confirmation.
    lot.get_by_role("button", name="Valider le lot").tap()
    case = lot.locator("input[name=confirmation]")
    assert case.evaluate("e => e.validationMessage") or page.locator(".erreurs").count()
    assert Relance.objects.filter(statut="envoyee").count() == envoyees_avant
    lot.locator("label.confirmation-case").tap()
    with page.expect_navigation():
        lot.get_by_role("button", name="Valider le lot").tap()
    assert Relance.objects.filter(statut="envoyee").count() > envoyees_avant


def test_export_csv_des_encaissements(page, url):
    page.goto(url("/paiements/encaissements/"))
    with page.expect_download() as info:
        page.get_by_role("link", name="Exporter en CSV").tap()
    telechargement = info.value
    assert telechargement.suggested_filename.endswith(".csv")
    texte = open(telechargement.path(), "rb").read().decode("utf-8-sig", errors="replace")
    assert texte.count("\n") >= 2, "Le CSV doit contenir un en-tête et des encaissements."


def test_export_du_dossier_d_une_facture(page, url):
    page.goto(url("/relances/revue/?etape=4"))
    if page.locator(".verrou-relances").count():
        with page.expect_navigation():
            page.get_by_role("link", name="Continuer sans relevé…").tap()
        page.locator("label.confirmation-case").tap()
        with page.expect_navigation():
            page.get_by_role("button", name="Continuer sans relevé").tap()
        page.goto(url("/relances/revue/?etape=4"))
    exporter = page.get_by_role("button", name="Exporter le dossier (zip)")
    if exporter.count() == 0:
        # Une contestation ouvre une décision : le dossier s'exporte depuis elle.
        carte = page.locator("#a-preparer article.carte-relance").first
        with page.expect_navigation():
            carte.get_by_role("link", name=re.compile("conteste")).tap()
        page.locator("textarea").first.fill("Contestation fictive")
        confirmation = page.locator("label.confirmation-case")
        if confirmation.count():
            confirmation.first.tap()
        with page.expect_navigation():
            page.locator("main form button[type=submit]").last.tap()
        page.goto(url("/relances/revue/?etape=4"))
    with page.expect_download() as info:
        page.get_by_role("button", name="Exporter le dossier (zip)").first.tap()
    telechargement = info.value
    assert telechargement.suggested_filename.endswith(".zip")
    assert open(telechargement.path(), "rb").read(2) == b"PK"


def _seule_cochee(page, jeton):
    """Ne garde cochée, parmi les relances à préparer, que celle de ``jeton`` (les autres
    cartes du jeu fictif ne sont pas l'objet du test)."""
    page.locator("#a-preparer input[name=relances_a_preparer]").evaluate_all(
        "(cases, jeton) => cases.forEach(c => { c.checked = (c.value === jeton); })", jeton)
    expect(page.locator(f"#a-preparer input[name=relances_a_preparer][value='{jeton}']")
           ).to_be_checked()


def test_payeur_sans_email_deux_choix_et_courrier_coche_expres(page, url):
    """Décision D44 : sans e-mail, l'écran ne propose pas d'envoyer ; il fait saisir les
    coordonnées, ou cocher exprès un courrier payant. Jamais de courrier d'office."""
    from apps.documents.models import CanalEnvoi
    from apps.referentiels.models import Contact
    from apps.relances import services
    from apps.relances.models import Relance

    contenu = ofx([(date(2026, 11, 10), "1.00", "VIR FICTIF SANS REFERENCE", "INTERFACE-D44")]
                  ).encode("cp1252")
    _importer(page, url, contenu, "selecteur")
    # Une relance due par e-mail, au-dessus du montant minimal, sans relance en cours :
    # son payeur perd son e-mail (fictif), garde son adresse postale.
    due = next((d for d in services.relances_dues()
                if not d.etablissement and not d.petite_somme and d.relance_en_cours is None
                and not d.mise_en_demeure and "email" in [c.value for c in d.etape.canaux]
                and d.destinataires_coches), None)
    assert due is not None, "Le jeu fictif doit avoir une relance due par e-mail."
    payeur = due.destinataires_coches[0]
    Contact.objects.filter(pk=payeur.pk).update(
        email="", adresse_numero="7", adresse_rue="rue de l'Interface", code_postal="99900",
        ville="Testeville")
    facture = due.facture

    page.goto(url("/relances/revue/?etape=4"))
    carte = page.locator(f"#due-{facture.pk}")
    bloc = carte.locator(".sans-email")
    expect(bloc).to_contain_text("Pas d'adresse e-mail")
    lien = bloc.get_by_role("link", name="Saisir son e-mail ou son numéro de portable")
    expect(lien).to_have_attribute("href", re.compile(rf"/contacts/{payeur.pk}/\?retour="))
    courrier = bloc.locator("input[value=courrier_simple]")
    expect(courrier).not_to_be_checked()  # jamais coché d'office
    expect(bloc).to_contain_text("Envoyer exceptionnellement par courrier (payant)")

    # Sans cocher le courrier : rien n'est préparé, et l'écran dit quoi faire.
    _seule_cochee(page, f"{facture.pk}:{due.code}")
    avant = Relance.objects.filter(facture=facture).count()
    with page.expect_navigation():
        page.get_by_role("button", name="Préparer les relances cochées").tap()
    expect(page.locator(".messages")).to_contain_text("n'a pas d'adresse e-mail")
    assert Relance.objects.filter(facture=facture).count() == avant

    # Courrier coché exprès : la relance est préparée par courrier, rien n'est parti.
    page.goto(url("/relances/revue/?etape=4"))
    carte = page.locator(f"#due-{facture.pk}")
    _seule_cochee(page, f"{facture.pk}:{due.code}")
    case = carte.locator(".sans-email input[value=courrier_simple]")
    case.locator("xpath=ancestor::label[1]").tap()
    expect(case).to_be_checked()
    with page.expect_navigation():
        page.get_by_role("button", name="Préparer les relances cochées").tap()
    relance = Relance.objects.filter(facture=facture).order_by("-pk").first()
    assert relance is not None and relance.statut == "a_confirmer"
    assert [e.canal for e in relance.envois.all()] == [CanalEnvoi.COURRIER_SIMPLE]


# --- Assistant : « Expliquer une ligne du relevé » ----------------------------------------------


@pytest.mark.parametrize("largeur, hauteur", [(1440, 960), (960, 1440)])
def test_assistant_propose_la_facture_d_un_libelle_approximatif(nouvelle_page, url, largeur,
                                                                 hauteur):
    """Import d'un relevé fictif dont le libellé porte un nom tronqué par la banque : la
    règle ne trouve rien, l'assistant (réponse simulée, aucun réseau) propose la facture,
    « Valider » la rapproche."""
    from pathlib import Path

    from apps.assistant import essais, services
    from apps.assistant.models import DemandeIA
    from apps.paiements import ia
    from apps.paiements.models import LigneReleve

    from .tactile import cibles_trop_petites, defilement_horizontal

    essais.allumer()
    facture = _facture_a_payer()
    tronque = facture.patient.nom.upper()[:-1]
    assert len(tronque) >= 4, "nom fictif trop court pour l'essai"
    libelle = f"VIR SEPA {tronque} REF FICTIVE"
    contenu = ofx([(date(2026, 11, 10), f"{facture.total:.2f}", libelle,
                    "INTERFACE-IA")]).encode("cp1252")
    page = nouvelle_page(viewport={"width": largeur, "height": hauteur})
    _importer(page, url, contenu, "selecteur")
    ligne = LigneReleve.objects.get(identifiant_banque="INTERFACE-IA")
    demande = DemandeIA.objects.get(competence=ia.CODE, objet_id=ligne.pk)
    numero = next(c["n"] for c in demande.entree["candidats"]
                  if facture.numero in c["factures"])

    page.goto(url(f"/paiements/lignes/{ligne.pk}/rapprocher/"))
    bloc = page.locator(f"#assistant-ligne-{ligne.pk}")
    expect(bloc).to_contain_text("L'assistant cherche")
    # D123 : mise en file d'office à l'import, dite en clair sur l'écran.
    zone = page.locator("#paiements-assistant-zone")
    expect(zone).to_contain_text("L'assistant regarde 1 virement : sa proposition arrivera "
                                 "dans « À vérifier »")
    with essais.reponses_simulees({ia.CODE: {"mots": tronque, "candidat": numero,
                                             "niveau": "possible"}}):
        services.traiter(demande)
    # La zone de la page interroge toutes les 4 s tant qu'une demande est en cours.
    expect(bloc).to_contain_text("L'assistant propose", timeout=12_000)
    expect(bloc).to_contain_text(facture.numero)
    expect(bloc).to_contain_text(f"« {tronque} »")
    assert defilement_horizontal(page) == 0
    petites = [c for c in cibles_trop_petites(page, 44) if "arbre" not in c]
    assert [c for c in petites if "Valider" in c or "Ignorer" in c] == [], petites
    if (largeur, hauteur) == (1440, 960):
        sorties = Path(__file__).resolve().parents[2] / "sorties"
        sorties.mkdir(exist_ok=True)
        bloc.scroll_into_view_if_needed()
        page.screenshot(path=str(sorties / "assistant-ligne-releve.png"), full_page=False)
    with page.expect_navigation():
        bloc.get_by_role("button", name="Valider").tap()
    ligne.refresh_from_db()
    assert ligne.statut == "rapprochee"
    facture.refresh_from_db()
    assert facture.statut == "payee"
    expect(page.locator(".messages, .message").first).to_contain_text(facture.numero)
