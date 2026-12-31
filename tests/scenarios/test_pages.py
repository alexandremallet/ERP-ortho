"""Parcours de TOUTES les pages sur la base de démonstration (brief §3, §12).

Chaque URL de l'application est appelée en GET : sans paramètre telle quelle, avec
paramètres pour chaque objet du jeu de démonstration du type voulu (lieu, patient,
contact, visite, acte, ordonnance, demande au médecin, facture brouillon, émise,
d'établissement, reprise, avoir, bilan, saisie Soins 2000…).

- connecté : aucune réponse 5xx ni exception ; aucune trace d'erreur de gabarit dans le
  HTML ; chaque page qui se consulte en GET répond 200 pour au moins un objet ; une
  redirection ne renvoie jamais vers la connexion ; les URL d'action répondent 405 ;
- sans session : chaque URL renvoie vers la connexion ;
- le menu de navigation mène à chaque module, et chaque lien répond.

Les refus « hors sujet » (PDF d'un brouillon, fiche Soins 2000 d'un acte facturé au
payeur…) sont tolérés s'ils restent des 4xx propres ; ils sont listés dans le rapport
affiché par ``-s``.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, timezone as tz

import pytest
from django.urls import URLResolver, get_resolver, resolve, reverse

from apps.socle import demonstration

from .conftest import MOT_DE_PASSE, FauxPDF

pytestmark = pytest.mark.django_db

AUJOURD_HUI = date(2026, 11, 12)
TRACES = ("{{", "{%", "Traceback", "DoesNotExist", "TemplateSyntaxError", "NoReverseMatch",
          "VariableDoesNotExist", "Server Error")
ESPACES_IGNORES = {"admin"}
# Pages qui, par conception, redirigent toujours une session ouverte.
REDIRECTION_SEULE = {"socle:connexion", "socle:verrouille", "socle:premier_compte"}
# Pages qu'un jeu de six semaines ne peut pas montrer : une mise en demeure arrive à J+75.
HORS_JEU = {"relances:mise_en_demeure"}
# Paramètres de requête nécessaires à un fragment (sinon 404 « sans destination »).
REQUETES = {"referentiels:chercher_contacts": "?pour=patient&cible={patient}&q=a",
            # Recherche d'un établissement pour un texte personnalisé (D100).
            "documents:message_chercher": "?type=lieu&q=a"}
MODULES = {"socle", "referentiels", "actes", "bilans", "ordonnances", "facturation",
           "paiements", "relances", "soins2000", "sauvegarde"}


def motifs():
    """(nom complet, motif, paramètres) de chaque URL nommée de l'application."""
    def parcourir(resolver, prefixe, espace):
        for motif in resolver.url_patterns:
            if isinstance(motif, URLResolver):
                yield from parcourir(motif, prefixe + str(motif.pattern),
                                     motif.namespace or espace)
            elif motif.name and espace not in ESPACES_IGNORES:
                yield (f"{espace}:{motif.name}" if espace else motif.name,
                       prefixe + str(motif.pattern), list(motif.pattern.converters))
    yield from parcourir(get_resolver(), "", None)


# --- Objets du jeu de démonstration, par famille -------------------------------------------


def _un_par(qs, *champs):
    vus, resultat = set(), []
    for objet in qs:
        cle = tuple(getattr(objet, c) for c in champs)
        if cle not in vus:
            vus.add(cle)
            resultat.append(objet)
    return resultat


def familles() -> dict[str, list]:
    from apps.actes import models as actes
    from apps.bilans.models import Bilan
    from apps.facturation.models import Avoir, DemandeAttestation, Facture, StatutFacture
    from apps.ordonnances.models import DemandeMedecin, Ordonnance, PointDemande
    from apps.paiements.models import LigneReleve, Paiement, RemiseCheques, TropPercu
    from apps.referentiels.models import Contact, ContactPatient, Lieu, Patient, TypeContact
    from apps.relances.models import Relance
    from apps.soins2000.models import SaisieSoins2000
    from apps.socle.models import Tache

    patients = _un_par(Patient.objects.order_by("pk"), "lieu_de_vie_id")
    patients += list(Patient.objects.exclude(mesure_protection="")[:1])
    patients += list(Patient.objects.filter(date_deces__isnull=False)[:1])
    actes_bilan = list(actes.Acte.objects.filter(bilan__isnull=False)[:2])
    actes_bilan += list(actes.Acte.objects.filter(bilan__isnull=True,
                                                  type__startswith="bilan")[:1])
    saisies = [s.acte for s in _un_par(SaisieSoins2000.objects.order_by("pk"), "statut")]
    saisies += list(actes.Acte.objects.filter(circuit="F")[:1])  # hors sujet : 404 attendu
    demandes_bilan = []
    if hasattr(actes, "Demande"):
        demandes_bilan = list(actes.Demande.objects.all()[:3])
    return {
        "visite": list(actes.Visite.objects.order_by("pk")),
        "acte": _un_par(actes.Acte.objects.order_by("pk"), "circuit", "realisation"),
        "acte_bilan": actes_bilan,
        "note": list(actes.NoteSeance.objects.order_by("pk")[:1]),
        "grille": list(actes.GrilleTarifaire.objects.all()),
        "demande_bilan": demandes_bilan,
        "facture": _un_par(Facture.objects.order_by("pk"), "type", "statut", "origine"),
        "facture_suivie": list(Facture.objects.filter(statut=StatutFacture.ENVOYEE)
                               .order_by("pk")[:3]),
        "avoir": list(Avoir.objects.all()),
        "attestation": list(DemandeAttestation.objects.all()),
        "ordonnance": _un_par(Ordonnance.objects.order_by("pk"), "verdict"),
        "demande_medecin": list(DemandeMedecin.objects.order_by("pk")),
        "point": list(PointDemande.objects.filter(actif=True).order_by("pk")[:2]),
        "medecin": list(Contact.objects.filter(type=TypeContact.MEDECIN, adeli="")[:1]),
        "paiement": list(Paiement.objects.order_by("pk")),
        "trop_percu": list(TropPercu.objects.all()[:1]),
        "ligne": _un_par(LigneReleve.objects.order_by("pk"), "statut"),
        "remise": list(RemiseCheques.objects.all()),
        "lieu": list(Lieu.objects.order_by("pk")),
        "patient": patients,
        "lien": list(ContactPatient.objects.order_by("pk")[:1]),
        "contact": _un_par(Contact.objects.order_by("pk"), "type"),
        "relance": _un_par(Relance.objects.order_by("pk"), "etape", "statut"),
        "tache": list(Tache.objects.filter(statut=Tache.Statut.A_FAIRE).order_by("pk")[:1]),
        "tache_appel": list(Tache.objects.filter(type=Tache.Type.APPEL,
                                                 statut=Tache.Statut.A_FAIRE)[:1]),
        "bilan": list(Bilan.objects.order_by("pk")),
        "saisie_acte": saisies,
    }


# Famille de l'objet désigné par « pk », par URL.
FAMILLE_PK = {
    **{f"actes:{n}": "visite" for n in ("visite", "ajouter_acte", "patients_visite",
                                        "annonce_visite", "preparer_annonce",
                                        "confirmer_annonce", "annuler_annonce")},
    **{f"actes:{n}": "acte" for n in ("acte", "champ_acte", "nouvelle_note")},
    "actes:note": "note", "actes:grille": "grille", "actes:valider_grille": "grille",
    **{f"actes:{n}": "demande_bilan" for n in ("demande", "demande_ordonnance",
                                               "demande_identifier", "deplacer_demande",
                                               "annuler_demande", "creer_acte_demande",
                                               "journee_scanner")},
    "bilans:acte": "acte_bilan",
    **{f"bilans:{n}": "bilan" for n in ("bilan", "rubrique", "cotation", "copier", "apercu",
                                        "finaliser", "rouvrir", "pdf", "pdf_revision",
                                        "apercu_fiche", "generer_fiche", "pdf_fiche",
                                        "preparer_envoi", "envoi", "confirmer_envoi",
                                        "envoi_manuel", "annuler_envoi", "assistant_dictee",
                                        "assistant_redaction", "assistant_remplir",
                                        "assistant_textes", "assistant_tout_accepter",
                                        "envoi_coordonnee", "apercu_envois")},
    **{f"facturation:{n}": "facture" for n in ("facture", "emettre", "abandonner", "pdf",
                                               "preparer_envoi", "envoi", "confirmer_envoi",
                                               "annuler_envoi", "avoir", "feuille_soins")},
    "facturation:pdf_avoir": "avoir",
    **{f"facturation:{n}": "attestation" for n in ("attestation_relancee",
                                                   "attestation_obtenue",
                                                   "attestation_non_obtenue", "bascule")},
    **{f"ordonnances:{n}": "ordonnance" for n in ("fiche", "scan", "image_export", "exporter",
                                                  "case", "controler", "lier_acte", "cases",
                                                  "actions_assistant",
                                                  "tout_accepter_et_controler", "ald_fiche")},
    **{f"ordonnances:{n}": "demande_medecin" for n in ("demande", "zone_envoi",
                                                       "preparer_envoi", "confirmer_envoi",
                                                       "envoi_manuel")},
    "paiements:annuler_paiement": "paiement", "paiements:traiter_trop_percu": "trop_percu",
    "paiements:cpam_verifiee": "tache", "paiements:rapprocher_remise": "remise",
    **{f"paiements:{n}": "ligne" for n in ("valider", "rapprocher", "a_expliquer", "ignorer",
                                           "remettre")},
    **{f"referentiels:{n}": "lieu" for n in ("lieu", "ajouter_entite", "rattacher_contact",
                                             "creer_contact_rattache")},
    **{f"referentiels:{n}": "patient" for n in ("patient", "exporter_patient", "lier_contact",
                                                "creer_contact_lie", "archiver",
                                                "desarchiver", "edition")},
    "referentiels:payeur_par_defaut": "lien", "referentiels:retirer_lien": "lien",
    "referentiels:contact": "contact",
    **{f"relances:{n}": "relance" for n in ("annuler", "document", "mise_en_demeure",
                                            "valider_mise_en_demeure", "avis_reception")},
    **{f"relances:{n}": "facture_suivie" for n in ("preparer_mise_en_demeure", "contester",
                                                   "lever_contestation", "decider",
                                                   "exporter_dossier")},
    "relances:appel_fait": "tache_appel",
    "socle:statut_tache": "tache", "socle:edition": "patient",
    **{f"soins2000:{n}": "saisie_acte" for n in ("fiche", "marquer_facture", "marquer_rejete",
                                                 "ouvrir_dossier")},
}


def _envois_de(objet):
    from apps.documents.models import Envoi

    return list(Envoi.objects.filter(objet_type=objet._meta.label_lower, objet_id=objet.pk)
                .order_by("pk"))


def jeux_de_parametres(nom: str, parametres: list[str], objets: dict):
    """Chaque jeu de paramètres à essayer pour l'URL, ou [] si le jeu de démonstration
    n'a aucun objet du type voulu."""
    if not parametres:
        return [{}]
    autres = [p for p in parametres if p != "pk"]
    candidats = objets.get(FAMILLE_PK.get(nom, ""), []) if "pk" in parametres else [None]
    jeux = []
    for objet in candidats:
        valeurs = {"pk": objet.pk} if objet is not None else {}
        possible = True
        for p in autres:
            if p == "envoi_pk":
                envois = _envois_de(objet)
                if not envois:
                    possible = False
                    break
                valeurs[p] = envois[0].pk
            elif p == "document_pk":
                envois = [e for e in objet.envois.order_by("pk")] if hasattr(objet, "envois") \
                    else []
                pieces = [d for e in envois for d in e.pieces.order_by("pk")]
                if objet.document_id:
                    pieces.insert(0, objet.document)
                if not pieces:
                    possible = False
                    break
                valeurs[p] = pieces[0].pk
            elif p == "numero":
                revision = objet.revisions.order_by("numero").first()
                if revision is None:
                    possible = False
                    break
                valeurs[p] = revision.numero
            elif p == "medecin_pk":
                if not objets["medecin"]:
                    possible = False
                    break
                valeurs[p] = objets["medecin"][0].pk
            elif p == "point_pk":
                if not objets["point"]:
                    possible = False
                    break
                valeurs[p] = objets["point"][0].pk
            elif p == "modele":
                valeurs[p] = "patient"
            elif p == "app_label":
                valeurs[p] = "referentiels"
            elif p == "code" and nom.startswith("documents:message"):
                valeurs[p] = "relances.relance_1"  # un modèle de message déclaré
            elif p in ("champ", "code"):
                valeurs[p] = "nom" if p == "champ" else "texture"
            elif p == "genre":
                valeurs[p] = "patient"  # fenêtre d'ajout rapide (D101)
            elif p == "jour":
                valeurs[p] = "2026-03-02"
            elif p == "patient_pk":
                from apps.referentiels.models import Patient

                valeurs[p] = Patient.objects.order_by("pk").values_list("pk", flat=True)[0]
            else:
                raise AssertionError(f"paramètre inconnu {p!r} pour {nom}")
        if possible:
            jeux.append(valeurs)
    return jeux


# --- Fixtures ------------------------------------------------------------------------------


@pytest.fixture
def horloge_fixe(monkeypatch):
    instant = datetime(AUJOURD_HUI.year, AUJOURD_HUI.month, AUJOURD_HUI.day, 9, 0, tzinfo=tz.utc)
    monkeypatch.setattr("apps.socle.horloge.maintenant", lambda: instant)
    return instant


@pytest.fixture
def base_demo(horloge_fixe, utilisateur):
    resume = demonstration.peupler(graine=1, aujourd_hui=AUJOURD_HUI, generer_pdf=FauxPDF(),
                                   utilisateur=utilisateur)
    assert not resume.deja_present
    return resume


def _demande_de_bilan() -> None:
    """Le jeu de démonstration ne crée pas encore de demande de bilan (module « Demandes »
    en cours d'écriture) : une demande fictive minimale, pour parcourir ses pages."""
    from apps.actes import models as actes
    from apps.referentiels.models import Patient

    if hasattr(actes, "Demande") and not actes.Demande.objects.exists():
        patient = Patient.objects.order_by("pk").first()
        actes.Demande.objects.create(patient=patient, lieu=patient.lieu_de_vie,
                                     motif="Bilan de déglutition", date=AUJOURD_HUI)


def _connecter(client, utilisateur):
    assert client.login(username=utilisateur.username, password=MOT_DE_PASSE)
    return client


def _html_sans_trace(reponse) -> list[str]:
    if "text/html" not in reponse.get("Content-Type", ""):
        return []
    html = reponse.content.decode("utf-8", errors="replace")
    return [t for t in TRACES if t in html]


# --- Les tests -----------------------------------------------------------------------------


def test_toutes_les_pages(base_demo, utilisateur, client, settings):
    from django.test import Client

    _demande_de_bilan()
    objets = familles()
    connecte = _connecter(client, utilisateur)
    anonyme = Client()
    connexion = reverse("socle:connexion")
    erreurs, non_couvertes, refus, actions, redirections = [], [], [], [], []
    ok_par_url = defaultdict(int)
    consultables = set()
    essais = 0

    for nom, motif, parametres in motifs():
        jeux = jeux_de_parametres(nom, parametres, objets)
        if not jeux:
            non_couvertes.append(nom)
            continue
        for valeurs in jeux:
            url = reverse(nom, kwargs=valeurs)
            if nom in REQUETES:
                url += REQUETES[nom].format(patient=objets["patient"][0].pk)
            essais += 1
            try:
                reponse = connecte.get(url)
            except Exception as erreur:  # gabarit cassé, vue en échec : listé, pas masqué
                erreurs.append(f"{url} ({nom}) : exception {type(erreur).__name__}: {erreur}")
                continue
            code = reponse.status_code
            if code >= 500:
                erreurs.append(f"{url} ({nom}) : {code}")
            elif code == 405:
                actions.append(nom)
            elif code in (301, 302, 303):
                cible = reponse["Location"]
                if cible.startswith(connexion) and nom not in REDIRECTION_SEULE:
                    erreurs.append(f"{url} ({nom}) : renvoie vers la connexion")
                else:
                    redirections.append(f"{nom} -> {cible}")
                    consultables.add(nom)
            elif code == 200:
                consultables.add(nom)
                traces = _html_sans_trace(reponse)
                if traces:
                    erreurs.append(f"{url} ({nom}) : traces {traces}")
                ok_par_url[nom] += 1
            else:
                consultables.add(nom)
                refus.append(f"{url} ({nom}) : {code}")
        # Sans session : retour à la connexion (sauf la connexion elle-même).
        url = reverse(nom, kwargs=jeux[0])
        reponse = anonyme.get(url)
        if nom == "socle:connexion":
            if reponse.status_code != 200:
                erreurs.append(f"{url} : connexion inaccessible sans session")
        elif reponse.status_code not in (301, 302) or \
                not reponse["Location"].startswith(connexion):
            erreurs.append(f"{url} ({nom}) : sans session, {reponse.status_code} "
                           f"{reponse.get('Location', '')}")

    pages_sans_succes = sorted(consultables - set(ok_par_url) - REDIRECTION_SEULE - HORS_JEU)
    print(f"\n{essais} appels ; {len(ok_par_url)} pages ; {len(set(actions))} URL d'action (405)")
    for titre, lignes in (("Refus 4xx tolérés", refus), ("Redirections", redirections),
                          ("URL sans objet dans le jeu", non_couvertes),
                          ("Pages jamais en 200", pages_sans_succes)):
        print(f"{titre} ({len(lignes)}) :")
        for ligne in lignes:
            print(f"  {ligne}")
    assert not erreurs, "\n".join(erreurs)
    assert not pages_sans_succes, f"pages jamais en 200 : {pages_sans_succes}"
    assert essais > 150


def test_menu_mene_a_chaque_module(utilisateur, client, horloge_fixe):
    """Le menu de base.html a un lien vers chaque module, et chaque lien répond."""
    connecte = _connecter(client, utilisateur)
    html = connecte.get(reverse("socle:accueil")).content.decode()
    nav = re.search(r'<nav class="navigation".*?</nav>', html, re.DOTALL).group(0)
    liens = re.findall(r'href="([^"]+)"', nav)
    assert liens
    for lien in liens:
        assert connecte.get(lien).status_code == 200, lien
    modules = {resolve(lien).namespace for lien in liens}
    assert modules >= MODULES, MODULES - modules


def test_menu_a_un_lien_vers_les_paiements(utilisateur, client, horloge_fixe):
    connecte = _connecter(client, utilisateur)
    html = connecte.get(reverse("socle:accueil")).content.decode()
    nav = re.search(r'<nav class="navigation".*?</nav>', html, re.DOTALL).group(0)
    modules = {resolve(lien).namespace for lien in re.findall(r'href="([^"]+)"', nav)}
    assert "paiements" in modules
