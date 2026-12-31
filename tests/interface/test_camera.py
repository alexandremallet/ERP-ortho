"""Caméra arrière par défaut (décision D97, retours des essais sur la Surface du 22/11/2026 :
« la caméra sélectionnée est celle du selfie ; on veut celle qui est au dos »).

Sur Windows, Chrome ne renseigne pas « facingMode » : le choix se fait d'après le nom des
caméras (static/js/ordonnances.js, ``window.OrthoCamera``).

- Fonction de choix : table de cas (noms de caméras d'une Surface, d'un téléphone, d'un
  portable ; caméras infrarouges ; caméra mémorisée sur le poste).
- De bout en bout : Chrome avec DEUX caméras fictives (``device-count=2``), renommées comme
  celles d'une Surface Pro (« Front », « Rear ») plus une caméra infrarouge fictive : la
  caméra arrière est prise d'office ; « Changer de caméra » passe à l'autre et le choix est
  repris à la visite suivante.

Ce qui ne peut pas se vérifier ici : les vrais noms des caméras de la Surface et la
qualité de l'image (à essayer sur la tablette).
"""
import re

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.interface

PATIENT = "Inventelin"

SURFACE = [
    {"deviceId": "avant", "kind": "videoinput", "label": "Microsoft Camera Front"},
    {"deviceId": "ir", "kind": "videoinput", "label": "Microsoft IR Camera Front"},
    {"deviceId": "arriere", "kind": "videoinput", "label": "Microsoft Camera Rear"},
]

CAS = [
    ("Surface Pro : la caméra arrière", SURFACE, None, "arriere"),
    ("Surface : caméra infrarouge seule écartée", SURFACE[:2], None, "avant"),
    ("Téléphone en anglais", [
        {"deviceId": "a", "kind": "videoinput", "label": "camera2 1, facing front"},
        {"deviceId": "b", "kind": "videoinput", "label": "camera2 0, facing back"}], None, "b"),
    ("Caméra en français", [
        {"deviceId": "a", "kind": "videoinput", "label": "Caméra avant"},
        {"deviceId": "b", "kind": "videoinput", "label": "Caméra arrière"}], None, "b"),
    ("Libellé « environment »", [
        {"deviceId": "a", "kind": "videoinput", "label": "Front Camera (user)"},
        {"deviceId": "b", "kind": "videoinput", "label": "Back Camera (environment)"}], None, "b"),
    ("Sans caméra arrière : celle qui n'est pas de face", [
        {"deviceId": "a", "kind": "videoinput", "label": "Microsoft Camera Front"},
        {"deviceId": "b", "kind": "videoinput", "label": "Webcam USB"}], None, "b"),
    ("Une seule caméra", [
        {"deviceId": "a", "kind": "videoinput", "label": "Integrated Camera"}], None, "a"),
    ("Noms vides (accès pas encore autorisé)", [
        {"deviceId": "a", "kind": "videoinput", "label": ""},
        {"deviceId": "b", "kind": "videoinput", "label": ""}], None, "a"),
    ("Aucune caméra", [], None, None),
    ("Infrarouge seule", [SURFACE[1]], None, None),
    ("Micro écarté", [
        {"deviceId": "m", "kind": "audioinput", "label": "Microphone Rear"},
        {"deviceId": "a", "kind": "videoinput", "label": "Microsoft Camera Front"}], None, "a"),
    ("Caméra mémorisée (même identifiant)", SURFACE, {"id": "avant", "libelle": ""}, "avant"),
    ("Caméra mémorisée (identifiant changé, même nom)", SURFACE,
     {"id": "disparu", "libelle": "Microsoft Camera Front"}, "avant"),
    ("Caméra mémorisée débranchée : règle habituelle", SURFACE,
     {"id": "disparu", "libelle": "Webcam débranchée"}, "arriere"),
    ("Mémoire infrarouge ignorée", SURFACE, {"id": "ir", "libelle": ""}, "arriere"),
]


def _page_capture(page, url):
    from apps.referentiels.models import Patient

    patient = Patient.objects.get(nom__iexact=PATIENT)
    page.goto(url(f"/ordonnances/nouvelle/?patient={patient.pk}"))
    page.wait_for_function("() => !!window.OrthoCamera")


def test_choix_de_la_camera_table_de_cas(page, url):
    _page_capture(page, url)
    for nom, cameras, memoire, attendu in CAS:
        obtenu = page.evaluate("([c, m]) => window.OrthoCamera.choisir(c, m)", [cameras, memoire])
        assert obtenu == attendu, f"{nom} : attendu {attendu!r}, obtenu {obtenu!r}"


def test_camera_suivante_tour_a_tour(page, url):
    _page_capture(page, url)
    suivante = "([c, a]) => window.OrthoCamera.suivante(c, a)"
    assert page.evaluate(suivante, [SURFACE, "arriere"]) == "avant"
    assert page.evaluate(suivante, [SURFACE, "avant"]) == "arriere"  # l'infrarouge est sautée
    assert page.evaluate(suivante, [SURFACE[:2], "avant"]) is None   # une seule utile


# --- De bout en bout, avec deux caméras fictives --------------------------------------------

RENOMMER = """(() => {
  const vrai = navigator.mediaDevices.enumerateDevices.bind(navigator.mediaDevices);
  const noms = {"fake_device_0": "Microsoft Camera Front", "fake_device_1": "Microsoft Camera Rear"};
  navigator.mediaDevices.enumerateDevices = () => vrai().then((liste) => {
    const sortie = liste.map((d) => ({deviceId: d.deviceId, groupId: d.groupId, kind: d.kind,
                                      label: noms[d.label] || d.label}));
    if (sortie.some((d) => d.kind === "videoinput" && d.label)) {
      sortie.push({deviceId: "ir-fictive", groupId: "", kind: "videoinput",
                   label: "Microsoft IR Camera Front"});
    }
    return sortie;
  });
})();"""


@pytest.fixture
def page_deux_cameras(playwright_session, navigateur, jeu, request):
    from .conftest import DELAI_MS, HAUTEUR, LARGEUR, Surveillance

    nav = playwright_session.chromium.launch(
        channel=navigateur.canal, headless=True,
        args=["--use-fake-device-for-media-stream=device-count=2",
              "--use-fake-ui-for-media-stream"])
    contexte = nav.new_context(viewport={"width": LARGEUR, "height": HAUTEUR}, has_touch=True,
                               locale="fr-FR", storage_state=jeu["etat"],
                               permissions=["camera"])
    contexte.set_default_timeout(DELAI_MS)
    contexte.add_init_script(RENOMMER)
    page = contexte.new_page()
    surveillance = Surveillance()
    surveillance.brancher(page)
    yield page
    contexte.close()
    nav.close()
    assert surveillance.erreurs == []


def _camera_du_flux(page) -> str:
    return page.evaluate("""async () => {
        const v = document.querySelector('[data-camera-video]');
        const id = v.srcObject.getVideoTracks()[0].getSettings().deviceId;
        const liste = await navigator.mediaDevices.enumerateDevices();
        return (liste.find((d) => d.deviceId === id) || {}).label || id;
    }""")


def _ouvrir_camera(page):
    page.get_by_role("button", name=re.compile("Photographier avec la caméra")).tap()
    expect(page.locator("[data-capture-message]")).to_contain_text("Cadrez l'ordonnance")
    page.wait_for_function("() => document.querySelector('[data-camera-video]').videoWidth > 0")


def test_camera_arriere_prise_d_office_puis_choix_memorise(page_deux_cameras, url):
    page = page_deux_cameras
    _page_capture(page, url)
    page.evaluate("() => localStorage.removeItem('ordonnances.camera')")
    _ouvrir_camera(page)
    assert _camera_du_flux(page) == "Microsoft Camera Rear"
    message = page.locator("[data-capture-message]")
    expect(message).to_contain_text("Caméra utilisée : Microsoft Camera Rear")
    changer = page.get_by_role("button", name="Changer de caméra")
    expect(changer).to_be_visible()
    assert changer.bounding_box()["height"] >= 44

    # « Changer de caméra » : la caméra de face (l'infrarouge n'est jamais proposée).
    changer.tap()
    expect(message).to_contain_text("Caméra utilisée : Microsoft Camera Front")
    assert _camera_du_flux(page) == "Microsoft Camera Front"
    memoire = page.evaluate("() => JSON.parse(localStorage.getItem('ordonnances.camera'))")
    assert memoire["libelle"] == "Microsoft Camera Front"
    changer.tap()
    expect(message).to_contain_text("Caméra utilisée : Microsoft Camera Rear")
    changer.tap()
    expect(message).to_contain_text("Caméra utilisée : Microsoft Camera Front")

    # Visite suivante : le choix mémorisé sur le poste est repris.
    page.reload()
    page.wait_for_function("() => !!window.OrthoCamera")
    _ouvrir_camera(page)
    assert _camera_du_flux(page) == "Microsoft Camera Front"

    # La photo part toujours, et « Fermer la caméra » remet l'écran comme avant.
    page.get_by_role("button", name="Prendre la photo").tap()
    expect(message).to_contain_text("Photo prise")
    expect(changer).to_be_hidden()
    expect(page.locator("[data-camera-video]")).to_be_hidden()
