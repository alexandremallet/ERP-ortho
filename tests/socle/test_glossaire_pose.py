"""Pose des bulles « ? » dans les écrans des applications (balise {% terme %}).

1. La balise n'entre dans AUCUN document qui sort du poste : gabarits de PDF (dossiers
   ``pdf/``), gabarits rendus par les compositions de messages et de courriers, et ce
   qu'ils étendent ou incluent. Vérifié sur les fichiers, puis sur le rendu réel : le HTML
   de chaque PDF du jeu de démonstration et le texte de chaque envoi.
2. Une fois par écran et par terme : sur des écrans représentatifs, ouverts avec le jeu de
   démonstration, un même terme n'a jamais plus de deux bulles (un gabarit partiel inclus
   plusieurs fois les multiplierait).
3. Les bulles posées dans les écrans y sont bien rendues.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, timezone as tz
from pathlib import Path

import pytest
from django.urls import reverse

from apps.socle import demonstration
from tests.scenarios.conftest import FauxPDF
from tests.scenarios.test_pages import familles, jeux_de_parametres, motifs

RACINE = Path(__file__).resolve().parents[2]
DOSSIERS_GABARITS = [RACINE / "templates", *sorted((RACINE / "apps").glob("*/templates"))]
BALISE = re.compile(r"\{%\s*terme\b")
CHARGE = re.compile(r"\{%\s*load\b[^%]*\bglossaire\b")
LIEN = re.compile(r"""\{%\s*(?:extends|include)\s+["']([^"']+)["']""")
NOM_GABARIT = re.compile(r"""["']([\w./-]+\.html)["']""")
# Modules qui composent les messages, courriers et PDF envoyés.
COMPOSITIONS = (
    "apps/facturation/messages.py", "apps/facturation/services.py",
    "apps/relances/messages.py", "apps/ordonnances/demandes.py", "apps/bilans/rendu.py",
    "apps/documents/messagerie.py", "apps/documents/envois.py",
    "apps/documents/modeles_messages.py", "apps/documents/pdf.py",
)
TRACES_BULLE = ('class="terme', "terme-bouton", "Explication :", 'class="bulle')
AUJOURD_HUI = date(2026, 11, 12)
MAX_PAR_ECRAN = 2


# --- 1. Rien dans ce qui sort du poste -----------------------------------------------------


def _fichier(nom: str) -> Path | None:
    for dossier in DOSSIERS_GABARITS:
        if (dossier / nom).is_file():
            return dossier / nom
    return None


def _avec_dependances(noms) -> dict[str, Path]:
    """Les gabarits nommés, plus tout ce qu'ils étendent ou incluent."""
    vus, a_voir = {}, list(noms)
    while a_voir:
        nom = a_voir.pop()
        if nom in vus:
            continue
        chemin = _fichier(nom)
        if chemin is None:
            continue
        vus[nom] = chemin
        a_voir.extend(LIEN.findall(chemin.read_text(encoding="utf-8")))
    return vus


def gabarits_sortants() -> dict[str, Path]:
    noms = set()
    for dossier in DOSSIERS_GABARITS:
        for chemin in dossier.rglob("*.html"):
            if "pdf" in chemin.relative_to(dossier).parts[:-1]:
                noms.add(chemin.relative_to(dossier).as_posix())
    for module in COMPOSITIONS:
        chemin = RACINE / module
        if chemin.is_file():
            noms.update(NOM_GABARIT.findall(chemin.read_text(encoding="utf-8")))
    return _avec_dependances(noms)


def test_les_gabarits_sortants_sont_bien_trouves():
    sortants = gabarits_sortants()
    for attendu in ("facturation/pdf/facture.html", "facturation/pdf/_base.html",
                    "relances/pdf/mise_en_demeure.html", "relances/pdf/_lettre.html",
                    "ordonnances/pdf/courrier.html", "bilans/pdf/crbo.html",
                    "bilans/pdf/_strategie.html", "bilans/pdf/fiche_patient.html"):
        assert attendu in sortants, attendu


def test_aucune_bulle_dans_un_pdf_un_courrier_ou_un_message():
    fautifs = [f"{nom} ({chemin.relative_to(RACINE)})"
               for nom, chemin in sorted(gabarits_sortants().items())
               if BALISE.search(texte := chemin.read_text(encoding="utf-8"))
               or CHARGE.search(texte)]
    assert not fautifs, "Bulle « ? » dans un document qui sort du poste :\n" + "\n".join(fautifs)


# --- Jeu de démonstration -------------------------------------------------------------------


@pytest.fixture
def donnees(settings, tmp_path):
    """Dossier de données du test : jamais le dossier réel ; connecteurs simulés."""
    settings.DATA_DIR = tmp_path / "donnees"
    settings.DOCUMENTS_DIR = tmp_path / "donnees" / "documents"
    settings.CONNECTEURS_MODE_SIMULATION = True
    Path(settings.DOCUMENTS_DIR).mkdir(parents=True)


@pytest.fixture
def demo(donnees, monkeypatch, utilisateur):
    import keyring
    from keyring.backends.fail import Keyring as TrousseauRefus

    precedent = keyring.get_keyring()
    keyring.set_keyring(TrousseauRefus())
    instant = datetime(AUJOURD_HUI.year, AUJOURD_HUI.month, AUJOURD_HUI.day, 9, 0, tzinfo=tz.utc)
    monkeypatch.setattr("apps.socle.horloge.maintenant", lambda: instant)
    monkeypatch.setattr("apps.soins2000.services._lanceur_systeme", lambda arguments: None)
    pdf = FauxPDF()
    demonstration.peupler(graine=1, aujourd_hui=AUJOURD_HUI, generer_pdf=pdf,
                          utilisateur=utilisateur)
    yield pdf
    keyring.set_keyring(precedent)


@pytest.mark.django_db
def test_aucune_bulle_dans_les_pdf_et_envois_produits(demo):
    from apps.documents.models import Envoi

    assert demo.html, "le jeu de démonstration produit des PDF"
    for html in demo.html:
        assert not [t for t in TRACES_BULLE if t in html]
    envois = list(Envoi.objects.all())
    assert envois
    for envoi in envois:
        texte = f"{envoi.objet}\n{envoi.corps}"
        assert not [t for t in TRACES_BULLE if t in texte], envoi.pk


# --- 2. Une fois par écran et par terme -----------------------------------------------------

# Écrans représentatifs des applications où les bulles sont posées.
ECRANS = (
    "actes:visites", "actes:visite", "actes:acte", "actes:tarifs", "actes:grille",
    "ordonnances:liste", "ordonnances:fiche", "ordonnances:demandes", "ordonnances:demande",
    "ordonnances:basculer",
    "bilans:liste", "bilans:acte", "bilans:bilan",
    "referentiels:lieu", "referentiels:patient", "referentiels:contact",
    "referentiels:medecins_a_appeler",
    "soins2000:liste", "soins2000:fiche",
    "facturation:tableau", "facturation:facture", "facturation:etablissements",
    "facturation:attestations", "facturation:creances",
    "paiements:creances", "paiements:cpam", "paiements:trop_percus", "paiements:parametres",
    "relances:revue", "relances:parametres", "relances:mise_en_demeure",
    "socle:accueil",
)
# Aperçus des documents envoyés : le rendu du PDF, sans aucune bulle.
APERCUS = ("bilans:apercu", "bilans:apercu_fiche")
DATA_TERME = re.compile(r'data-terme="([a-z0-9_]+)"')


def _urls(noms):
    objets = familles()
    for nom, _motif, parametres in motifs():
        if nom not in noms:
            continue
        for valeurs in jeux_de_parametres(nom, parametres, objets):
            yield nom, reverse(nom, kwargs=valeurs)


def _journees():
    from apps.actes.models import Visite

    jours = sorted(set(Visite.objects.values_list("date", flat=True)))
    return [reverse("actes:journee", kwargs={"jour": j}) for j in jours[-4:]]


def _revue():
    return [f"{reverse('relances:revue')}?etape={n}" for n in range(1, 6)]


@pytest.mark.django_db
def test_un_terme_au_plus_deux_fois_par_ecran(demo, connecte):
    trop, vus, pages = [], Counter(), 0
    urls = list(_urls(ECRANS))
    urls += [("actes:journee", u) for u in _journees()]
    urls += [("relances:revue", u) for u in _revue()]
    for nom, url in urls:
        reponse = connecte.get(url)
        if reponse.status_code != 200 or "text/html" not in reponse.get("Content-Type", ""):
            continue
        pages += 1
        codes = Counter(DATA_TERME.findall(reponse.content.decode("utf-8")))
        vus.update(codes.keys())
        trop += [f"{url} ({nom}) : « {code} » × {n}" for code, n in codes.items()
                 if n > MAX_PAR_ECRAN]
    assert pages > 40, f"trop peu d'écrans ouverts : {pages}"
    assert not trop, "Bulle répétée sur un même écran :\n" + "\n".join(trop)
    # Les bulles posées s'affichent bien dans les écrans parcourus.
    attendus = {"ticket_moderateur", "part_obligatoire", "payeur", "deplacement", "amo", "ifd",
                "ik", "bilan_renouvellement", "a_domicile", "ald", "ordonnance_conforme",
                "soins2000", "apicrypt", "adeli", "cotation", "dotation_globale",
                "entite_facturation", "mesure_protection", "rpps", "circuit", "creance",
                "anciennete", "cpam", "trop_percu", "rapprochement", "relance",
                "mise_en_demeure", "revue_hebdomadaire", "attestation_droits",
                "carte_vitale"}
    assert attendus <= set(vus), attendus - set(vus)


@pytest.mark.django_db
def test_aucune_bulle_dans_les_apercus_de_documents(demo, connecte):
    vus = 0
    for nom, url in _urls(APERCUS):
        reponse = connecte.get(url)
        if reponse.status_code != 200:
            continue
        vus += 1
        html = reponse.content.decode("utf-8")
        assert not [t for t in TRACES_BULLE if t in html], url
    assert vus


# --- 3. Rendu des bulles dans les écrans ------------------------------------------------------


@pytest.mark.django_db
def test_visite_une_seule_serie_de_bulles_pour_plusieurs_actes(demo, connecte):
    """Le calcul de chaque acte est un gabarit partiel répété : ses bulles ne sont posées
    que sur l'acte qui porte le déplacement (et toujours sur la fiche d'un acte)."""
    from django.db.models import Count

    from apps.actes.models import Acte, Visite

    visite = (Visite.objects.annotate(n=Count("actes")).filter(n__gte=2,
                                                               actes__porte_deplacement=True)
              .order_by("pk").first())
    assert visite is not None, "le jeu de démonstration a une visite à plusieurs actes"
    html = connecte.get(reverse("actes:visite", args=[visite.pk])).content.decode()
    codes = Counter(DATA_TERME.findall(html))
    assert codes["ticket_moderateur"] == 1 and codes["payeur"] == 1
    assert codes["deplacement"] == 1  # en-tête de la visite seulement
    autre = Acte.objects.filter(visite=visite, porte_deplacement=False).first()
    fiche = connecte.get(reverse("actes:acte", args=[autre.pk])).content.decode()
    if "acte-resultats" in fiche and 'class="montants"' in fiche:
        assert {"ticket_moderateur", "payeur", "deplacement"} <= set(DATA_TERME.findall(fiche))
