"""Micro de dictée sur les champs de texte (décision D105), dans un vrai Chrome.

La reconnaissance vocale de Chrome est remplacée par un FAUX objet injecté avant tout
script de la page (``add_init_script``) : aucune voix, aucun micro, aucun réseau. Le faux
note chaque reconnaissance créée et lancée (avec son réglage « sur l'appareil »), chaque
question de disponibilité et chaque téléchargement ; le test lui fait « entendre » des
résultats provisoires puis définitifs.

Vérifié : micro présent sur le bilan, la fiche contact, un champ arrivé par HTMX ; absent
sur la recherche, les téléphones, l'e-mail et un champ marqué ``data-sans-dictee`` ;
texte inséré sans doublon, enregistré, relu après rechargement ; mode « sur la tablette »
indisponible : message et AUCUNE reconnaissance lancée ; téléchargement du français ;
mode « en ligne » ; mode « éteinte » : aucun micro ; erreurs en français ; mise en page
(paysage, portrait, sombre, clair) ; captures dans ``sorties/retours-2211/``."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from playwright.sync_api import expect

from .outils import attendre_htmx, attendre_reponse

pytestmark = pytest.mark.interface

SORTIES = Path(__file__).resolve().parents[2] / "sorties" / "retours-2211"

FAUSSE_RECONNAISSANCE = """
(() => {
  const config = Object.assign({disponibilite: "available", installe: true,
                                avecLocal: true, avecDisponibilite: true}, %s);
  const journal = {creees: 0, demarrees: [], arretees: 0, abandonnees: 0,
                   disponibilites: [], installations: []};
  let active = null;
  class FausseReconnaissance extends EventTarget {
    constructor() {
      super();
      this.lang = ""; this.continuous = false; this.interimResults = false;
      this.maxAlternatives = 1; this._local = false;
      this.onresult = null; this.onerror = null; this.onend = null;
      journal.creees += 1;
    }
    start() {
      journal.demarrees.push({lang: this.lang, continuous: this.continuous,
        interimResults: this.interimResults,
        processLocally: config.avecLocal ? this._local : null});
      active = this;
    }
    stop() { journal.arretees += 1; this._terminer(); }
    abort() { journal.abandonnees += 1; this._terminer(); }
    _terminer() {
      const moi = this;
      setTimeout(() => { if (active === moi) { active = null; } moi._emettre("end"); }, 20);
    }
    _emettre(type, proprietes) {
      const evenement = new Event(type);
      Object.assign(evenement, proprietes || {});
      if (typeof this["on" + type] === "function") { this["on" + type](evenement); }
      this.dispatchEvent(evenement);
    }
  }
  if (config.avecLocal) {
    Object.defineProperty(FausseReconnaissance.prototype, "processLocally", {
      get() { return this._local; }, set(v) { this._local = !!v; }, configurable: true});
  }
  if (config.avecDisponibilite) {
    FausseReconnaissance.available = (options) => {
      journal.disponibilites.push(options);
      return Promise.resolve(config.disponibilite);
    };
    FausseReconnaissance.install = (options) => {
      journal.installations.push(options);
      return Promise.resolve(config.installe);
    };
  }
  for (const nom of ["SpeechRecognition", "webkitSpeechRecognition"]) {
    Object.defineProperty(window, nom, {value: FausseReconnaissance, configurable: true,
                                        writable: true});
  }
  window.__dictee = journal;
  // morceaux : [[texte, définitif], …], liste COMPLÈTE des résultats de la séance.
  window.__dicteeEntendre = (morceaux) => {
    const resultats = morceaux.map(([texte, definitif]) => {
      const r = [{transcript: texte, confidence: 0.9}];
      r.isFinal = definitif; r.item = (i) => r[i];
      return r;
    });
    resultats.item = (i) => resultats[i];
    active._emettre("result", {results: resultats, resultIndex: 0});
  };
  window.__dicteeErreur = (code) => {
    const a = active; active = null;
    a._emettre("error", {error: code});
    a._emettre("end");
  };
  window.__dicteeActive = () => active !== null;
})();
"""


def _avec_fausse_reconnaissance(page, **config):
    page.add_init_script(FAUSSE_RECONNAISSANCE % json.dumps(config))
    return page


def _mode(valeur):
    from apps.socle.models import ParametresCabinet

    parametres = ParametresCabinet.charger()
    parametres.mode_dictee = valeur
    parametres.save()


def _bilan():
    from apps.bilans.models import Bilan

    return Bilan.objects.filter(statut="brouillon").order_by("pk").first()


def _contact():
    from apps.referentiels.models import Contact

    return Contact.objects.filter(type="medecin", archive_le__isnull=True).order_by("pk").first()


def _micro(champ):
    """Micro posé juste après le champ."""
    return champ.locator("xpath=following-sibling::button[contains(@class,'dictee-micro')][1]")


def _journal(page):
    return page.evaluate("window.__dictee")


def _attendre_ecoute(page):
    page.wait_for_function("window.__dicteeActive()")


def _dans_le_champ(page, champ, micro):
    """Le micro est une cible de 44 px au moins, logée dans le coin droit du champ."""
    b = micro.bounding_box()
    c = champ.bounding_box()
    assert b["width"] >= 44 and b["height"] >= 44, b
    assert c["x"] <= b["x"] and b["x"] + b["width"] <= c["x"] + c["width"] + 0.5, (b, c)
    assert c["y"] - 0.5 <= b["y"] and b["y"] + b["height"] <= c["y"] + c["height"] + 1, (b, c)


# --- Présence et absence du micro ---------------------------------------------------------------


def test_micro_sur_le_bilan_la_fiche_contact_et_les_champs_htmx(page, url):
    _avec_fausse_reconnaissance(page)
    bilan = _bilan()
    page.goto(url(f"/bilans/{bilan.pk}/"))
    commentaire = page.locator("#rubrique-posture textarea[name=commentaire]")
    micro = _micro(commentaire)
    expect(micro).to_be_visible()
    expect(micro).to_have_attribute("aria-pressed", "false")
    expect(micro).to_have_attribute("aria-label", re.compile(r"^Dicter à la voix : Commentaire"))
    _dans_le_champ(page, commentaire, micro)
    # Recherche : jamais de micro.
    expect(page.locator("#recherche-unique .dictee-micro")).to_have_count(0)
    expect(page.locator("input[type=search] + .dictee-micro")).to_have_count(0)

    # Fiche contact : nom et notes oui ; téléphones, e-mail, RPPS, ADELI, code postal non.
    contact = _contact()
    page.goto(url(f"/dossiers/contacts/{contact.pk}/"))
    fiche = page.locator(f"#contact-champs-{contact.pk}")
    for nom in ("nom", "notes"):
        expect(_micro(fiche.locator(f"[name={nom}]"))).to_have_count(1)
    for nom in ("telephone_portable", "telephone_fixe", "email", "adresse_apicrypt", "rpps",
                "adeli", "code_postal"):
        expect(_micro(fiche.locator(f"[name={nom}]"))).to_have_count(0)

    # Champ remplacé par HTMX (édition en ligne) : le nouveau champ a son micro.
    ville = fiche.locator("input[name=ville]")
    ancien = ville.element_handle()
    ville.fill("Ville-Fictive")
    with attendre_reponse(page, f"/edition/contact/{contact.pk}/ville/"):
        ville.press("Tab")
    assert page.evaluate("(e) => !e.isConnected", ancien)
    expect(_micro(fiche.locator("input[name=ville]"))).to_have_count(1)
    expect(fiche.locator(".dictee-micro")).to_have_count(
        fiche.locator(".dictee-champ").count())

    # Champs ajoutés plus tard : micro, sauf s'ils sont marqués data-sans-dictee.
    page.evaluate("""() => {
        const zone = document.createElement('div');
        zone.innerHTML = '<label>Essai <input type="text" id="essai-libre"></label>'
          + '<label>Exclu <input type="text" id="essai-exclu" data-sans-dictee></label>'
          + '<label>Montant <input type="text" id="essai-montant" inputmode="decimal"></label>'
          + '<label>Lecture <textarea id="essai-lecture" readonly></textarea></label>';
        document.getElementById('detail').appendChild(zone);
    }""")
    expect(_micro(page.locator("#essai-libre"))).to_have_count(1)
    for exclu in ("#essai-exclu", "#essai-montant", "#essai-lecture"):
        expect(_micro(page.locator(exclu))).to_have_count(0)


def test_dictee_sur_le_bilan_inseree_sans_doublon_puis_enregistree(page, url):
    _avec_fausse_reconnaissance(page)
    bilan = _bilan()
    page.goto(url(f"/bilans/{bilan.pk}/"))
    commentaire = page.locator("#rubrique-posture textarea[name=commentaire]")
    micro = _micro(commentaire)
    micro.tap()
    _attendre_ecoute(page)
    expect(micro).to_have_attribute("aria-pressed", "true")
    expect(micro).to_have_class(re.compile("dictee-ecoute"))
    expect(page.locator("#rubrique-posture .dictee-message")).to_contain_text("J'écoute")
    demarree = _journal(page)["demarrees"][0]
    assert demarree == {"lang": "fr-FR", "continuous": True, "interimResults": True,
                        "processLocally": True}

    # Résultats provisoires remplacés, jamais ajoutés.
    page.evaluate("window.__dicteeEntendre([['tête', false]])")
    expect(commentaire).to_have_value("Tête")
    page.evaluate("window.__dicteeEntendre([['tête fléchie', false]])")
    expect(commentaire).to_have_value("Tête fléchie")
    page.evaluate("window.__dicteeEntendre([['tête fléchie au repas', true]])")
    page.evaluate("window.__dicteeEntendre([['tête fléchie au repas', true], "
                  "['bonne tenue', false]])")
    expect(commentaire).to_have_value("Tête fléchie au repas bonne tenue")
    page.evaluate("window.__dicteeEntendre([['tête fléchie au repas.', true], "
                  "['bonne tenue du tronc', true]])")
    expect(commentaire).to_have_value("Tête fléchie au repas. Bonne tenue du tronc")

    # Toucher de nouveau : arrêt, puis enregistrement comme une saisie.
    with attendre_reponse(page, f"/bilans/{bilan.pk}/rubrique/posture/"):
        _micro(commentaire).tap()
    expect(page.locator("#rubrique-posture")).to_have_class(re.compile("rubrique-ok"))
    from apps.bilans.models import BilanDeglutition
    donnees = BilanDeglutition.objects.get(bilan=bilan).donnees
    assert donnees["posture"]["commentaire"] == "Tête fléchie au repas. Bonne tenue du tronc"
    page.reload()
    expect(page.locator("#rubrique-posture textarea[name=commentaire]")).to_have_value(
        "Tête fléchie au repas. Bonne tenue du tronc")


def test_dictee_au_curseur_sur_la_fiche_contact_enregistree_par_l_edition_en_ligne(page, url):
    from apps.referentiels.models import Contact

    _avec_fausse_reconnaissance(page)
    contact = _contact()
    Contact.objects.filter(pk=contact.pk).update(notes="Appeler le matin.")
    page.goto(url(f"/dossiers/contacts/{contact.pk}/"))
    notes = page.locator(f"#contact-champs-{contact.pk} textarea[name=notes]")
    expect(notes).to_have_value("Appeler le matin.")
    # Curseur au début du texte, champ actif : la dictée s'écrit là, le focus reste.
    notes.tap()
    notes.evaluate("(e) => e.setSelectionRange(0, 0)")
    _micro(notes).tap()
    _attendre_ecoute(page)
    assert page.evaluate("document.activeElement.name") == "notes"
    page.evaluate("window.__dicteeEntendre([['secrétariat fermé le mercredi.', true]])")
    expect(notes).to_have_value("Secrétariat fermé le mercredi. Appeler le matin.")
    # Aller dans un autre champ arrête la dictée ; le texte est enregistré.
    with attendre_reponse(page, f"/edition/contact/{contact.pk}/notes/"):
        page.locator(f"#contact-champs-{contact.pk} input[name=ville]").focus()
    attendre_htmx(page)
    assert _journal(page)["arretees"] == 1
    contact.refresh_from_db()
    assert contact.notes == "Secrétariat fermé le mercredi. Appeler le matin."
    page.reload()
    expect(page.locator(f"#contact-champs-{contact.pk} textarea[name=notes]")).to_have_value(
        "Secrétariat fermé le mercredi. Appeler le matin.")


def test_une_seule_dictee_a_la_fois(page, url):
    _avec_fausse_reconnaissance(page)
    contact = _contact()
    page.goto(url(f"/dossiers/contacts/{contact.pk}/"))
    fiche = page.locator(f"#contact-champs-{contact.pk}")
    premier, second = _micro(fiche.locator("[name=notes]")), _micro(fiche.locator("[name=ville]"))
    premier.tap()
    _attendre_ecoute(page)
    second.tap()
    expect(premier).to_have_attribute("aria-pressed", "false")
    expect(second).to_have_attribute("aria-pressed", "true")
    expect(fiche.locator(".dictee-micro[aria-pressed=true]")).to_have_count(1)
    journal = _journal(page)
    assert len(journal["demarrees"]) == 2
    assert journal["arretees"] + journal["abandonnees"] == 1


# --- « Sur la tablette » : jamais de bascule en ligne ------------------------------------------


@pytest.mark.parametrize("config", [
    {"disponibilite": "unavailable"},
    {"avecDisponibilite": False},          # Chrome sans reconnaissance sur l'appareil
    {"avecLocal": False},                  # pas de réglage processLocally
], ids=["francais-indisponible", "sans-available", "sans-processLocally"])
def test_sur_la_tablette_indisponible_message_et_rien_en_ligne(page, url, config):
    _avec_fausse_reconnaissance(page, **config)
    contact = _contact()
    page.goto(url(f"/dossiers/contacts/{contact.pk}/"))
    notes = page.locator(f"#contact-champs-{contact.pk} textarea[name=notes]")
    _micro(notes).tap()
    message = page.locator(f"#contact-champs-{contact.pk} .dictee-message-erreur")
    expect(message).to_have_text(
        "La dictée sur la tablette n'est pas disponible dans ce Chrome. Vous pouvez utiliser "
        "la dictée de Windows (touche Windows + H) ou autoriser la dictée en ligne dans les "
        "Paramètres.")
    expect(message).to_have_attribute("role", "alert")
    journal = _journal(page)
    assert journal["creees"] == 0 and journal["demarrees"] == []
    expect(_micro(notes)).to_have_attribute("aria-pressed", "false")


def test_sur_la_tablette_telechargement_du_francais_puis_dictee(page, url):
    _avec_fausse_reconnaissance(page, disponibilite="downloadable")
    contact = _contact()
    page.goto(url(f"/dossiers/contacts/{contact.pk}/"))
    notes = page.locator(f"#contact-champs-{contact.pk} textarea[name=notes]")
    _micro(notes).tap()
    _attendre_ecoute(page)
    journal = _journal(page)
    attendu = {"langs": ["fr-FR"], "processLocally": True}
    assert journal["disponibilites"] == [attendu] and journal["installations"] == [attendu]
    assert journal["demarrees"][0]["processLocally"] is True


def test_sur_la_tablette_telechargement_refuse(page, url):
    _avec_fausse_reconnaissance(page, disponibilite="downloadable", installe=False)
    contact = _contact()
    page.goto(url(f"/dossiers/contacts/{contact.pk}/"))
    notes = page.locator(f"#contact-champs-{contact.pk} textarea[name=notes]")
    _micro(notes).tap()
    expect(page.locator(".dictee-message-erreur")).to_contain_text(
        "La dictée sur la tablette n'est pas disponible")
    assert _journal(page)["creees"] == 0


@pytest.mark.parametrize("code, texte", [
    ("not-allowed", "Le micro est refusé"),
    ("audio-capture", "Aucun micro n'a été trouvé"),
    ("no-speech", "Je n'ai rien entendu"),
    ("service-not-allowed", "La dictée sur la tablette n'est pas disponible"),
    ("language-not-supported", "La dictée sur la tablette n'est pas disponible"),
])
def test_erreurs_en_francais_pres_du_champ(page, url, code, texte):
    _avec_fausse_reconnaissance(page)
    contact = _contact()
    page.goto(url(f"/dossiers/contacts/{contact.pk}/"))
    notes = page.locator(f"#contact-champs-{contact.pk} textarea[name=notes]")
    _micro(notes).tap()
    _attendre_ecoute(page)
    page.evaluate(f"window.__dicteeErreur({json.dumps(code)})")
    message = page.locator(f"#contact-champs-{contact.pk} .dictee-message-erreur")
    expect(message).to_contain_text(texte)
    expect(_micro(notes)).to_have_attribute("aria-pressed", "false")
    # Taper dans le champ efface le message.
    notes.press("End")
    notes.type("x")
    expect(message).to_have_count(0)


# --- Autres modes -----------------------------------------------------------------------------------


def test_mode_en_ligne_reconnaissance_ordinaire(page, url):
    _mode("en_ligne")
    _avec_fausse_reconnaissance(page)
    contact = _contact()
    page.goto(url(f"/dossiers/contacts/{contact.pk}/"))
    notes = page.locator(f"#contact-champs-{contact.pk} textarea[name=notes]")
    expect(_micro(notes)).to_have_attribute("title", re.compile("en ligne"))
    _micro(notes).tap()
    _attendre_ecoute(page)
    journal = _journal(page)
    assert journal["disponibilites"] == []
    assert journal["demarrees"][0]["processLocally"] is False


def test_mode_eteinte_aucun_micro(page, url):
    _mode("eteinte")
    _avec_fausse_reconnaissance(page)
    page.goto(url(f"/bilans/{_bilan().pk}/"))
    expect(page.locator("#rubrique-posture textarea[name=commentaire]")).to_be_visible()
    expect(page.locator(".dictee-micro")).to_have_count(0)
    contact = _contact()
    page.goto(url(f"/dossiers/contacts/{contact.pk}/"))
    expect(page.locator(f"#contact-champs-{contact.pk} textarea[name=notes]")).to_be_visible()
    expect(page.locator(".dictee-micro")).to_have_count(0)


def test_reglage_dans_les_parametres_applique_sans_recharger(page, url):
    from apps.socle.models import Journal, ParametresCabinet

    _avec_fausse_reconnaissance(page)
    page.goto(url("/parametres/"))
    reglage = page.locator("#reglage-dictee")
    expect(reglage.locator("input[value=appareil]")).to_be_checked()
    expect(page.locator(".dictee-micro").first).to_be_visible()
    with attendre_reponse(page, "/parametres/dictee/"):
        reglage.locator("label.dictee-choix", has=page.locator("input[value=eteinte]")).tap()
    expect(page.locator("#reglage-dictee .etat")).to_have_text("Enregistré ✓")
    expect(page.locator("body")).to_have_attribute("data-dictee", "eteinte")
    expect(page.locator(".dictee-micro")).to_have_count(0)
    with attendre_reponse(page, "/parametres/dictee/"):
        page.locator("#reglage-dictee label.dictee-choix",
                     has=page.locator("input[value=en_ligne]")).tap()
    expect(page.locator("body")).to_have_attribute("data-dictee", "en_ligne")
    expect(page.locator(".dictee-micro").first).to_be_visible()
    assert ParametresCabinet.charger().mode_dictee == "en_ligne"
    assert [e.detail["nouveau"] for e in Journal.objects.filter(action="reglage_dictee")
            .order_by("horodatage", "id")] == ["eteinte", "en_ligne"]


# --- Mise en page et captures -------------------------------------------------------------------


@pytest.mark.parametrize("largeur, hauteur", [(1440, 960), (960, 1440)])
@pytest.mark.parametrize("theme", ["sombre", "clair"])
def test_mise_en_page_et_captures(nouvelle_page, url, largeur, hauteur, theme):
    from .tactile import cibles_trop_petites, defilement_horizontal

    page = nouvelle_page(viewport={"width": largeur, "height": hauteur})
    _avec_fausse_reconnaissance(page)
    page.add_init_script(f"localStorage.setItem('ortho-theme', '{theme}')")
    SORTIES.mkdir(parents=True, exist_ok=True)
    suffixe = f"{largeur}x{hauteur}-{theme}"
    contact = _contact()
    ecrans = [
        ("bilan", f"/bilans/{_bilan().pk}/", "#rubrique-posture textarea[name=commentaire]"),
        ("fiche-contact", f"/dossiers/contacts/{contact.pk}/",
         f"#contact-champs-{contact.pk} textarea[name=notes]"),
        ("messages", "/envois/messages/relances.relance_1/", "#msg-corps_relance_1"),
    ]
    for nom, chemin, selecteur in ecrans:
        page.goto(url(chemin))
        champ = page.locator(selecteur)
        expect(_micro(champ)).to_be_visible()
        _dans_le_champ(page, champ, _micro(champ))
        assert defilement_horizontal(page) == 0, nom
        petits = [c for c in cibles_trop_petites(page, 44)
                  if "dictee-micro" in c]
        assert petits == [], petits
        # Chaque micro visible reste dans son champ (aucun ne déborde sur la mise en page).
        hors = page.evaluate("""() => Array.from(document.querySelectorAll('.dictee-micro'))
            .filter((b) => b.getClientRects().length && b._dicteeChamp.getClientRects().length)
            .filter((b) => {
              const m = b.getBoundingClientRect(), c = b._dicteeChamp.getBoundingClientRect();
              return m.left < c.left - 1 || m.right > c.right + 1
                || m.top < c.top - 1 || m.bottom > c.bottom + 1;
            }).map((b) => b.getAttribute('aria-label'))""")
        assert hors == [], (nom, hors)
        champ.scroll_into_view_if_needed()
        if nom == "fiche-contact":
            _micro(champ).tap()
            _attendre_ecoute(page)
            page.evaluate("window.__dicteeEntendre([['rappeler après quatorze heures', false]])")
            expect(_micro(champ)).to_have_class(re.compile("dictee-ecoute"))
            page.wait_for_timeout(300)  # fin des transitions de couleur (0,12 s) avant la capture
        page.screenshot(path=str(SORTIES / f"dictee-{nom}-{suffixe}.png"))
        if nom == "fiche-contact":
            with attendre_reponse(page, f"/edition/contact/{contact.pk}/notes/"):
                _micro(champ).tap()
