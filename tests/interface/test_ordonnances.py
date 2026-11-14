"""Ordonnances dans un vrai navigateur : import d'un fichier, liste de contrôle case par
case, « Contrôler », redressement dans le canvas et image dérivée, « Copier le chemin »,
fiche d'appel, caméra (accordée et refusée)."""
import hashlib
import re

import pytest
from playwright.sync_api import expect

from .outils import attendre_reponse, png_fictif
from .tactile import champs_sans_libelle, cibles_trop_petites, defilement_horizontal

pytestmark = pytest.mark.interface

PATIENT = ("Inventelin", "INVENTELIN Gaston")


def _dimensions_jpeg(octets: bytes) -> tuple[int, int]:
    """(largeur, hauteur) lues dans le segment SOF d'un JPEG."""
    i = 2
    while i < len(octets):
        assert octets[i] == 0xFF
        marqueur, longueur = octets[i + 1], int.from_bytes(octets[i + 2:i + 4], "big")
        if marqueur in (0xC0, 0xC1, 0xC2):
            hauteur = int.from_bytes(octets[i + 5:i + 7], "big")
            largeur = int.from_bytes(octets[i + 7:i + 9], "big")
            return largeur, hauteur
        i += 2 + longueur
    raise AssertionError("JPEG sans segment SOF")


def _choisir_patient(page, url, recherche=PATIENT[0].lower(), reference=PATIENT[1]):
    page.goto(url("/ordonnances/nouvelle/"))
    with attendre_reponse(page, "/ordonnances/patients/", "GET"):
        page.locator("#recherche-patient").fill(recherche)
    with page.expect_navigation():
        page.locator("#patients-trouves a", has_text=reference).tap()
    expect(page.locator(".patient-choisi")).to_contain_text(reference)


def _enregistrer(page):
    from apps.ordonnances.models import Ordonnance

    avant = set(Ordonnance.objects.values_list("pk", flat=True))
    with page.expect_navigation():
        page.get_by_role("button", name="Enregistrer l'ordonnance").tap()
    nouvelles = Ordonnance.objects.exclude(pk__in=avant)
    assert nouvelles.count() == 1, "Une ordonnance et une seule doit être créée."
    ordonnance = nouvelles.get()
    expect(page).to_have_url(re.compile(rf"/ordonnances/{ordonnance.pk}/"))
    return ordonnance


def _sha256(chemin) -> str:
    return hashlib.sha256(chemin.read_bytes()).hexdigest()


def test_import_controle_redressement_et_copie_du_chemin(nouvelle_page, url):
    from apps.ordonnances.models import Ordonnance

    page = nouvelle_page(permissions=["clipboard-read", "clipboard-write"])
    _choisir_patient(page, url)
    image = png_fictif(120, 80)
    page.locator("[data-capture] input[type=file]").set_input_files(
        {"name": "ordonnance-fictive.png", "mimeType": "image/png", "buffer": image})
    expect(page.locator("[data-capture-image]")).to_be_visible()
    ordonnance = _enregistrer(page)
    original = ordonnance.document
    assert original.chemin_absolu.read_bytes() == image, "Le fichier part tel quel."
    expect(page.locator("img.scan")).to_be_visible()
    assert page.locator("img.scan").evaluate("i => i.naturalWidth") == 120

    # Liste de contrôle : chaque interrupteur s'enregistre seul.
    bloc_signature = page.locator(".case-controle", has=page.locator(
        "legend", has_text="Signature du prescripteur présente"))
    with attendre_reponse(page, f"/ordonnances/{ordonnance.pk}/case/signature_presente/"):
        bloc_signature.locator("label.choix-non").tap()
    bloc_signature = page.locator(".case-controle", has=page.locator(
        "legend", has_text="Signature du prescripteur présente"))
    expect(bloc_signature).to_have_class(re.compile("champ-ok"))
    expect(bloc_signature.locator("input[value=false]")).to_be_checked()
    ordonnance.refresh_from_db()
    assert ordonnance.signature_presente is False
    assert ordonnance.patient_identifie is not True  # les autres cases n'ont pas bougé
    for libelle in ("Prescripteur identifié", "Patient identifié",
                    "Libellé de la prescription conforme"):
        bloc = page.locator(".case-controle", has=page.locator("legend", has_text=libelle))
        with attendre_reponse(page, "/case/"):
            bloc.locator("label.choix-oui").tap()
        expect(page.locator(".case-controle", has=page.locator(
            "legend", has_text=libelle))).to_have_class(re.compile("champ-ok"))
    bloc_zone = page.locator(".case-controle", has=page.locator("legend", has_text="Zone ALD"))
    with attendre_reponse(page, f"/ordonnances/{ordonnance.pk}/case/zone_ald/"):
        bloc_zone.locator("label", has_text="Hors ALD").tap()
    ordonnance.refresh_from_db()
    assert (ordonnance.signature_presente, ordonnance.prescripteur_identifie,
            ordonnance.patient_identifie, ordonnance.libelle_conforme,
            ordonnance.zone_ald) == (False, True, True, True, "hors_ald")
    assert ordonnance.verdict == "a_controler"

    # « Contrôler » : verdict et non-conformités.
    with page.expect_navigation():
        page.get_by_role("button", name="Contrôler").tap()
    resultat = page.locator("#resultat")
    expect(resultat.locator(".verdict")).to_contain_text("Non conforme")
    expect(resultat.locator(".non-conformites")).to_contain_text(re.compile("ignature"))
    expect(page.locator("h1 .badge")).to_have_text("non conforme")
    # Une case changée après le contrôle : le bandeau invite à recontrôler (hors bande).
    expect(page.locator("#bandeau-controle")).not_to_contain_text("Contrôler")
    bloc_signature = page.locator(".case-controle", has=page.locator(
        "legend", has_text="Signature du prescripteur présente"))
    with attendre_reponse(page, f"/ordonnances/{ordonnance.pk}/case/signature_presente/"):
        bloc_signature.locator("label.choix-oui").tap()
    expect(page.locator("#bandeau-controle")).to_contain_text("Contrôler")
    with page.expect_navigation():
        page.get_by_role("button", name="Contrôler").tap()
    expect(page.locator("#resultat .verdict")).to_contain_text(re.compile("onforme"))
    expect(page.locator("#bandeau-controle")).not_to_contain_text("Contrôler")

    # Redressement : un quart de tour dans le canvas, puis image dérivée.
    toile = page.locator("[data-toile]")
    page.wait_for_function("() => document.querySelector('[data-toile]').width === 120")
    assert toile.evaluate("t => [t.width, t.height]") == [120, 80]
    page.get_by_role("button", name="Tourner d'un quart de tour vers la droite").tap()
    assert toile.evaluate("t => [t.width, t.height]") == [80, 120]
    # Le haut rouge de l'image passe à droite : pixel (5, 60) blanc, (75, 60) rouge.
    pixels = toile.evaluate("""t => { const c = t.getContext('2d');
        return [Array.from(c.getImageData(5, 60, 1, 1).data),
                Array.from(c.getImageData(75, 60, 1, 1).data)]; }""")
    assert pixels[0][:3] == [255, 255, 255] and pixels[1][0] > 150 and pixels[1][1] < 80
    with page.expect_response(lambda r: r.url.endswith(f"/ordonnances/{ordonnance.pk}/exporter/")
                              ) as info:
        with page.expect_navigation():
            page.get_by_role("button", name="Enregistrer l'image pour Soins 2000").tap()
    assert info.value.status == 200
    expect(page).to_have_url(re.compile(r"#export$"))
    ordonnance = Ordonnance.objects.get(pk=ordonnance.pk)
    assert ordonnance.document_export_id and ordonnance.document_export_id != original.pk
    derive = ordonnance.document_export
    assert _dimensions_jpeg(derive.chemin_absolu.read_bytes()) == (80, 120)
    # L'original est intact : mêmes octets, même empreinte.
    assert ordonnance.document_id == original.pk
    assert original.chemin_absolu.read_bytes() == image
    assert _sha256(original.chemin_absolu) == original.empreinte

    # « Copier le chemin » : le presse-papiers reçoit le dossier de l'image.
    chemin = page.locator("#chemin-export").input_value()
    assert chemin
    bouton = page.locator("#export [data-copier='#chemin-export']")
    expect(bouton).to_have_text("Copier le chemin")
    bouton.tap()
    expect(bouton).to_have_text("Copié ✓")
    assert page.evaluate("navigator.clipboard.readText()") == chemin


def test_fiche_d_appel_l_adresse_saisie_prepare_l_envoi_a_confirmer(page, url):
    from apps.documents import envois
    from apps.documents.models import Envoi
    from apps.ordonnances.models import DemandeMedecin
    from apps.referentiels.models import Contact

    demande = next(d for d in DemandeMedecin.objects.select_related("medecin", "envoi")
                   if not d.medecin.email and not d.medecin.adresse_apicrypt
                   and d.statut == "a_envoyer")
    # Décision D22 : MSSanté et l'adresse postale sont aussi des moyens de contact. Le
    # jeu de démonstration donne une adresse postale à ce médecin fictif (son courrier
    # est alors préparé) : pour ce test, il n'en a aucune et rien n'est préparé.
    Contact.objects.filter(pk=demande.medecin_id).update(adresse_mssante="", adresse_rue="")
    if demande.envoi is not None and demande.envoi.statut == "a_confirmer":
        envois.annuler_automatiquement(demande.envoi, "test_interface")
    DemandeMedecin.objects.filter(pk=demande.pk).update(envoi=None, objet="", corps="", canal="")
    envois_partis = Envoi.objects.filter(statut="envoye").count()
    page.goto(url(f"/ordonnances/demandes/{demande.pk}/"))
    fiche = page.locator("#fiche-appel")
    expect(fiche).to_be_visible()
    zone = page.locator("#zone-envoi")
    expect(zone).to_contain_text("Aucune adresse connue pour ce médecin")
    expect(zone.get_by_role("button", name=re.compile("Confirmer"))).to_have_count(0)
    email = fiche.get_by_label("E-mail", exact=True)
    email.fill("secretariat.interface@exemple.invalid")
    with page.expect_response(lambda r: "/zone-envoi/" in r.url):
        email.press("Tab")
    zone = page.locator("#zone-envoi")
    expect(zone).not_to_contain_text("Aucune adresse connue pour ce médecin")
    expect(zone).to_contain_text("Rien n'est parti")
    expect(zone).to_contain_text("secretariat.interface@exemple.invalid")
    expect(zone.get_by_role("button", name=re.compile("Confirmer"))).to_be_visible()
    demande.refresh_from_db()
    assert demande.envoi is not None and demande.envoi.statut == "a_confirmer"
    assert Envoi.objects.filter(statut="envoye").count() == envois_partis


def test_camera_accordee_la_photo_part_au_serveur(nouvelle_page, url):
    page = nouvelle_page(permissions=["camera"])
    _choisir_patient(page, url)
    page.get_by_role("button", name=re.compile("Photographier avec la caméra")).tap()
    video = page.locator("[data-camera-video]")
    expect(video).to_be_visible()
    page.wait_for_function("() => document.querySelector('[data-camera-video]').videoWidth > 0")
    page.get_by_role("button", name="Prendre la photo").tap()
    expect(page.locator("[data-capture-message]")).to_contain_text("Photo prise")
    expect(video).to_be_hidden()
    expect(page.locator("[data-capture-nom]")).to_contain_text("photo-ordonnance.jpg")
    assert page.locator("[data-capture] input[type=file]").evaluate(
        "e => e.files.length && e.files[0].type") == "image/jpeg"
    ordonnance = _enregistrer(page)
    contenu = ordonnance.document.chemin_absolu.read_bytes()
    assert contenu[:2] == b"\xff\xd8", "La photo prise doit arriver en JPEG."
    largeur, hauteur = _dimensions_jpeg(contenu)
    assert largeur > 0 and hauteur > 0


FENETRES = {"paysage": (1440, 960), "portrait": (960, 1440)}


def _ordonnance_lue_par_l_assistant():
    """Ordonnance photographiée (image fictive) pour un acte en attente du jeu de
    démonstration, lue par l'assistant avec une réponse simulée cohérente avec le
    dossier. Rend (ordonnance, acte)."""
    from datetime import timedelta

    from apps.actes.models import Acte, BasePriseEnCharge, CircuitFacturation, Realisation
    from apps.assistant import essais
    from apps.assistant import services as assistant
    from apps.ordonnances import ia, services
    from apps.referentiels.models import ALD

    essais.allumer()
    acte = (Acte.objects.filter(realisation=Realisation.REALISE,
                                base_prise_en_charge=BasePriseEnCharge.ORDONNANCE,
                                circuit=CircuitFacturation.E, fige_le__isnull=True,
                                ordonnances__isnull=True)
            .select_related("patient", "prescripteur").order_by("pk").first())
    if acte is None:
        pytest.skip("Le jeu de démonstration n'a plus d'acte en attente sans ordonnance.")
    patient = acte.patient
    medecin = acte.prescripteur or patient.prescripteur_habituel or patient.medecin_traitant
    ordonnance = services.importer_ordonnance(
        png_fictif(600, 800), nom="ordonnance-fictive-assistant.png", patient=patient,
        actes=[acte])
    demande = assistant.demande_en_cours(ordonnance, ia.CODE)
    assert demande is not None, "L'import doit mettre la lecture en file."
    lecture = {
        "date_ordonnance": (acte.date - timedelta(days=10)).strftime("%d/%m/%Y"),
        "medecin_nom": f"{medecin.prenom} {medecin.nom.upper()}" if medecin else None,
        "medecin_prenom": None, "rpps": None,
        "patient_nom": patient.nom.upper(), "patient_prenom": patient.prenom,
        "patient_naissance": None,
        "texte_prescription": services.intitules_actes(ordonnance)[0] + ", à domicile",
        "signature_presente": True, "mention_a_domicile": True,
        "zone_ald": "ald" if patient.ald == ALD.OUI else "hors_ald", "lisible": True,
    }
    with essais.reponses_simulees({ia.CODE: lecture}):
        demande = assistant.traiter(demande)
    assert demande.statut == "terminee", demande.message_erreur
    return ordonnance, acte


@pytest.mark.parametrize("orientation", list(FENETRES))
def test_assistant_tout_accepter_et_controler(nouvelle_page, url, orientation):
    import os

    from apps.ordonnances.models import Ordonnance

    largeur, hauteur = FENETRES[orientation]
    page = nouvelle_page(viewport={"width": largeur, "height": hauteur})
    ordonnance, acte = _ordonnance_lue_par_l_assistant()
    empreinte = ordonnance.document.empreinte
    page.goto(url(f"/ordonnances/{ordonnance.pk}/"))
    bloc = page.locator("#assistant-ordonnance")
    expect(bloc.locator(".assistant-proposition").first).to_be_visible()
    expect(bloc.get_by_role("button", name="Tout accepter et contrôler")).to_be_visible()
    # Image chargée : sinon la page se décale pendant un toucher (portrait).
    page.wait_for_function("() => { const i = document.querySelector('img.scan');"
                           " return i && i.complete && i.naturalWidth > 0; }")
    assert champs_sans_libelle(page) == []
    if os.environ.get("ORTHO_MESURE_CIBLES") == "1":
        assert cibles_trop_petites(page) == []

    # Le bloc est à côté de l'image : à droite en paysage, juste dessous en portrait.
    image = page.locator("img.scan").bounding_box()
    boite = bloc.bounding_box()
    if orientation == "paysage":
        assert boite["x"] >= image["x"] + image["width"] - 1
        assert boite["y"] < image["y"] + image["height"]
    else:
        assert boite["y"] >= image["y"] + image["height"] - 1
    if os.environ.get("ORTHO_CAPTURES_ASSISTANT"):
        from .conftest import RACINE

        sortie = RACINE / "sorties" / f"assistant-ordonnance-{orientation}.png"
        sortie.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(sortie), full_page=False)

    # Une proposition acceptée seule : la case de la liste de contrôle se met à jour.
    signature = bloc.locator(".assistant-proposition",
                             has_text="Signature du prescripteur présente")
    with page.expect_response(lambda r: "/liste-de-controle/" in r.url):
        with attendre_reponse(page, "/accepter/"):
            signature.get_by_role("button", name="Accepter", exact=True).tap()
    case = page.locator(f"#case-{ordonnance.pk}-signature_presente")
    expect(case.locator("input[value=true]")).to_be_checked()
    expect(bloc.locator(".assistant-proposition",
                        has_text="Signature du prescripteur présente")).to_have_count(0)

    # Un seul geste pour le reste : tout accepter, puis le contrôle existant.
    with page.expect_navigation():
        page.get_by_role("button", name="Tout accepter et contrôler").tap()
    expect(page).to_have_url(re.compile(r"#resultat$"))
    ordonnance = Ordonnance.objects.get(pk=ordonnance.pk)
    assert ordonnance.cases_renseignees and ordonnance.verdict != "a_controler"
    attendu = "Non conforme" if ordonnance.verdict == "non_conforme" else "Conforme"
    expect(page.locator("#resultat .verdict")).to_contain_text(attendu)
    for champ in ("signature_presente", "prescripteur_identifie", "patient_identifie",
                  "libelle_conforme", "mention_a_domicile"):
        expect(page.locator(f"#case-{ordonnance.pk}-{champ} input[value=true]")).to_be_checked()
    expect(page.locator(f"#case-{ordonnance.pk}-zone_ald input[value={ordonnance.zone_ald}]")
           ).to_be_checked()
    expect(page.locator("body")).to_contain_text("puis contrôle lancé")
    assert ordonnance.document.empreinte == empreinte
    assert ordonnance.document.verifier_empreinte(), "Le fichier d'origine est intact."
    assert defilement_horizontal(page) == 0, "Débordement horizontal"


def test_camera_refusee_message_clair_et_repli_sur_le_fichier(page, url):
    _choisir_patient(page, url)
    page.get_by_role("button", name=re.compile("Photographier avec la caméra")).tap()
    message = page.locator("[data-capture-message]")
    expect(message).to_contain_text(re.compile("caméra refusé|Aucune caméra"))
    expect(message).to_have_class(re.compile("erreur"))
    expect(page.locator("[data-camera-video]")).to_be_hidden()
    expect(page.get_by_role("button", name=re.compile("Photographier"))).to_be_visible()
    # Repli : le choix de fichier reste disponible et fonctionne.
    expect(page.locator("label", has_text="Choisir un fichier")).to_be_visible()
    page.locator("[data-capture] input[type=file]").set_input_files(
        {"name": "ordonnance-fictive.png", "mimeType": "image/png", "buffer": png_fictif()})
    expect(message).to_contain_text("Fichier prêt")
    _enregistrer(page)
