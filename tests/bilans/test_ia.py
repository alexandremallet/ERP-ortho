"""Assistant du compte rendu (décision D60) : dictée bloc par bloc et rédaction des textes.

Aucun appel réseau : réponses simulées (``apps.assistant.essais``) ou exemples du mode
simulé. Données fictives seulement (patients, notes et textes inventés).
"""
import json
import logging

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.assistant import essais
from apps.assistant import services as assistant
from apps.assistant.models import DemandeIA, Proposition, StatutDemande, StatutProposition
from apps.bilans import ia, services
from apps.bilans import schema as sch
from apps.bilans.models import Bilan, BilanDeglutition
from apps.documents.models import CanalEnvoi
from apps.socle.edition import url_edition
from apps.socle.models import Journal
from connecteurs.ia import ReponseIA, valider_schema
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import FauxPDF, choisir_le_trouble

pytestmark = pytest.mark.django_db

NOTES = ("assise au fauteuil, vigilance normale, toux aux liquides, je propose eau "
         "gélifiée et texture hachée")
TEMOIN_NOTES = "TEMOIN-NOTES-fictives-7731"
TEMOIN_TEXTE = "TEMOIN-TEXTE-propose-5519"
HX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture(autouse=True)
def _reseau_interdit(monkeypatch):
    """Garde-fou : aucune connexion sortante pendant ces tests."""
    import socket

    def refuser(adresse, *args, **kwargs):
        raise AssertionError(f"Connexion réseau interdite pendant les tests : {adresse!r}")

    monkeypatch.setattr(socket, "create_connection", refuser)


@pytest.fixture(autouse=True)
def generateur(settings):
    faux = FauxPDF()
    settings.BILANS_GENERATEUR_PDF = faux
    return faux


@pytest.fixture
def allume(db):
    """Assistant allumé ET dictée des notes proposée (décision D82 : réglage des comptes
    rendus, désactivé par défaut)."""
    from apps.bilans.models import ParametresBilans

    parametres = ParametresBilans.charger()
    parametres.proposer_dictee = True
    parametres.save()
    return essais.allumer()


@pytest.fixture
def brouillon(acte, utilisateur, cabinet):  # noqa: F811
    bilan = services.creer_pour_acte(acte, utilisateur)
    bilan.indications = "Indication fictive"
    bilan.notes_dictees = NOTES
    bilan.save()
    return bilan


def _bloc(code):
    return ia.bloc_de(sch.schema(), code)


def _donnees(bilan):
    return BilanDeglutition.objects.get(bilan=bilan).donnees


# Passage présent dans toutes les notes fictives de ce fichier : la citation par défaut.
CITATION = "assise au fauteuil"


def _vide(bloc_code, **valeurs):
    """Réponse conforme au schéma du bloc : tout vide sauf `valeurs`.

    Chaque rubrique remplie cite les notes (`CITATION` par défaut, ou `mots={…}`) : une
    case sans citation vraie n'est jamais proposée."""
    bloc = _bloc(bloc_code)
    rubriques = {r.code: ia.valeur_vide(r) for r in ia.rubriques_dictee(bloc)}
    donnes = valeurs.pop("mots", {})
    mots = {code: None for code in rubriques}
    mots.update({code: CITATION for code in valeurs if code in rubriques})
    mots.update(donnes)
    rubriques.update(valeurs)
    reponse = {"mots": mots, "rubriques": rubriques}
    if set(rubriques) == {r.code for r in ia.rubriques_dictee(bloc)}:
        assert valider_schema(reponse, ia.schema_reponse(bloc)) == []
    return reponse


def _traiter(bilan, utilisateur, reponses, blocs=None):  # noqa: F811
    with essais.reponses_simulees(reponses) as client:
        for code in blocs or ia.BLOCS_DICTEE:
            demande = assistant.demander(ia.code_dictee(code), objet=bilan,
                                         utilisateur=utilisateur,
                                         cle=ia.cle_dictee(bilan.pk, code))
            assistant.traiter(demande)
    return client


def _ouvertes(bilan, prefixe=ia.PREFIXE_DICTEE):
    return list(Proposition.objects.filter(objet_type="bilans.bilan", objet_id=bilan.pk,
                                           statut=StatutProposition.PROPOSEE,
                                           demande__competence__startswith=prefixe)
                .order_by("id"))


# --- Description compacte et schéma de réponse ------------------------------------------------


@pytest.mark.parametrize("version", sorted(sch.SCHEMAS))
def test_chaque_rubrique_du_formulaire_appartient_a_un_bloc(version):
    """Une rubrique ajoutée au formulaire sans bloc d'assistant fait échouer ce test."""
    schema = sch.schema(version)
    couvertes = set(ia.RUBRIQUES_REDACTION)
    for code in ia.BLOCS_DICTEE:
        couvertes |= {r.code for r in ia.rubriques_dictee(ia.bloc_de(schema, code))}
    stockees = {r.code for r in schema.rubriques_stockees}
    assert stockees - couvertes == set(), "rubrique sans bloc d'assistant"
    assert couvertes - stockees == set()
    # Les données communes (cotation, destinataire…) ne sont JAMAIS dictées.
    for code in ia.BLOCS_DICTEE:
        for r in ia.rubriques_dictee(ia.bloc_de(schema, code)):
            assert r.type in sch.TYPES_STOCKES


@pytest.mark.parametrize("code", ia.BLOCS_DICTEE)
def test_description_et_schema_generes_depuis_le_formulaire(code):
    bloc = _bloc(code)
    description = ia.description_bloc(bloc)
    schema = ia.schema_reponse(bloc)
    proprietes = schema["properties"]["rubriques"]["properties"]
    assert set(proprietes) == {r.code for r in ia.rubriques_dictee(bloc)}
    assert schema["properties"]["rubriques"]["required"] == list(proprietes)
    lignes = {l.split(" ", 1)[0].rstrip(":"): l for l in description.splitlines()[1:]}
    for r in ia.rubriques_dictee(bloc):
        assert r.code in lignes
        ligne = lignes[r.code]
        if " comme " in ligne:  # même forme qu'une rubrique précédente du bloc
            ligne = lignes[ligne.split(" comme ")[1]]
        for choix in r.codes_proposes:
            assert choix in ligne, (r.code, choix)
        texte = json.dumps(proprietes[r.code])
        for choix in (*r.codes_proposes, *r.codes_etat):
            assert f'"{choix}"' in texte
        # Un choix ancien (remplacé, décision D84) n'est jamais proposé à l'assistant.
        for choix in set(r.codes_choix) - set(r.codes_proposes):
            assert f'"{choix}"' not in texte, (r.code, choix)
    # Aucune phrase de libellé : des codes seulement.
    for r in ia.rubriques_dictee(bloc):
        for c in r.choix:
            if c.libelle.lower() != c.code and " " in c.libelle:
                assert c.libelle not in description
    for interdit in ("cotation", "destinataire", "indications"):
        assert interdit not in json.dumps(schema)


def test_taille_des_consignes_par_bloc():
    """Chaque jeton lu coûte ~0,15 s : consigne système + description bornées."""
    tailles = {}
    for code in ia.BLOCS_DICTEE:
        bloc = _bloc(code)
        systeme, message = ia.consigne(bloc, "")
        tailles[code] = len(systeme) + len(ia.description_bloc(bloc))
        assert tailles[code] <= 1400, (code, tailles[code])
        assert 150 <= ia.jetons_max(bloc) <= 900
    assert len(ia.SYSTEME_DICTEE) <= 600
    # Même consigne système pour tous les blocs, notes en tête du message : le serveur
    # réutilise ce début déjà lu.
    messages = [ia.consigne(_bloc(c), NOTES)[1] for c in ia.BLOCS_DICTEE]
    assert all(m.startswith(f"Notes :\n{NOTES}\n\n") for m in messages)
    print("Taille des consignes (caractères) :", tailles)


def test_schema_de_reponse_refuse_un_choix_hors_liste():
    schema = ia.schema_reponse(_bloc("observations_generales"))
    reponse = _vide("observations_generales")
    reponse["rubriques"]["installation"] = "debout"
    assert valider_schema(reponse, schema)
    reponse = _vide("observations_generales")
    reponse["rubriques"]["cotation"] = "AMO"
    assert valider_schema(reponse, schema)


# --- Le bloc est-il concerné ? ------------------------------------------------------------------


def test_un_bloc_dont_les_notes_ne_disent_rien_n_est_pas_envoye():
    concernes = {c for c in ia.BLOCS_DICTEE
                 if ia.bloc_concerne("assise au fauteuil, vigilance normale", _bloc(c))}
    assert concernes == {"observations_generales"}
    concernes = {c for c in ia.BLOCS_DICTEE if ia.bloc_concerne(NOTES, _bloc(c))}
    assert {"observations_generales", "observations_repas", "strategies"} <= concernes
    assert "motricite_bucco_faciale" not in concernes
    assert ia.bloc_concerne("la langue manque de tonicité", _bloc("motricite_bucco_faciale"))
    assert ia.bloc_concerne("dysphagie modérée", _bloc("diagnostic"))
    assert not ia.bloc_concerne("", _bloc("strategies"))


@pytest.mark.parametrize("code", ia.BLOCS_DICTEE)
def test_chaque_choix_dit_dans_les_notes_declenche_son_bloc(code):
    """Prudence : le libellé de n'importe quel choix du bloc suffit à l'envoyer."""
    bloc = _bloc(code)
    for r in ia.rubriques_dictee(bloc):
        assert ia.bloc_concerne(r.libelle, bloc), r.code
        for c in r.choix:
            assert ia.bloc_concerne(f"{r.libelle} {c.libelle}", bloc), (r.code, c.code)


# --- Mise en file --------------------------------------------------------------------------------


def test_une_demande_par_bloc_utile_et_idempotence(brouillon, utilisateur, allume):  # noqa: F811
    demandes, ecartes = ia.demander_dictee(brouillon, utilisateur)
    blocs = sorted(d.entree["bloc"] for d in demandes)
    assert set(blocs) | set(ecartes) == set(ia.BLOCS_DICTEE)
    assert "motricite_bucco_faciale" in ecartes
    for d in demandes:
        assert d.cle == ia.cle_dictee(brouillon.pk, d.entree["bloc"])
        assert d.competence == ia.code_dictee(d.entree["bloc"])
        assert d.entree == {"bloc": d.entree["bloc"]}  # jamais les notes dans la file
    encore, _ = ia.demander_dictee(brouillon, utilisateur)
    assert sorted(d.pk for d in encore) == sorted(d.pk for d in demandes)
    assert DemandeIA.objects.count() == len(demandes)
    # Un bloc demandé « quand même » malgré les notes.
    seul, ecartes = ia.demander_dictee(brouillon, utilisateur, bloc="motricite_bucco_faciale")
    assert [d.entree["bloc"] for d in seul] == ["motricite_bucco_faciale"] and not ecartes


def test_relancer_perime_les_propositions_ouvertes(brouillon, utilisateur, allume):  # noqa: F811
    reponse = _vide("observations_generales", installation="assis_fauteuil")
    _traiter(brouillon, utilisateur, {ia.code_dictee("observations_generales"): reponse},
             blocs=["observations_generales"])
    premiere = _ouvertes(brouillon)
    assert [p.champ for p in premiere] == ["installation"]
    demandes, _ = ia.demander_dictee(brouillon, utilisateur)
    premiere[0].refresh_from_db()
    assert premiere[0].statut == StatutProposition.PERIMEE
    assert _ouvertes(brouillon) == []
    assert any(d.statut == StatutDemande.EN_ATTENTE for d in demandes)


def test_rien_si_l_assistant_est_eteint(brouillon, utilisateur):  # noqa: F811
    assert ia.demander_dictee(brouillon, utilisateur) is None
    assert ia.demander_redaction(brouillon, utilisateur) is None
    assert DemandeIA.objects.count() == 0


def test_rien_sur_un_compte_rendu_finalise(brouillon, utilisateur, allume, faux_pdf):  # noqa: F811
    _traiter(brouillon, utilisateur, {ia.code_dictee("observations_generales"):
                                      _vide("observations_generales", vigilance="normale")},
             blocs=["observations_generales"])
    en_file, _ = ia.demander_dictee(brouillon, utilisateur, bloc="strategies")
    assert len(_ouvertes(brouillon)) == 1
    choisir_le_trouble(brouillon, utilisateur)  # décision D134 : exigé pour finaliser
    bilan = services.finaliser(brouillon, utilisateur, generer_pdf=faux_pdf)
    # Propositions périmées, demandes en file annulées.
    assert _ouvertes(bilan) == []
    en_file[0].refresh_from_db()
    assert en_file[0].statut == StatutDemande.ANNULEE
    with pytest.raises(services.BilanFige):
        ia.demander_dictee(bilan, utilisateur)
    with pytest.raises(services.BilanFige):
        ia.demander_redaction(bilan, utilisateur)
    # Une réponse arrivée trop tard ne propose rien.
    assert ia.projets_dictee(bilan, _bloc("observations_generales"),
                             _vide("observations_generales", vigilance="somnolence")) == []


def test_notes_vides_refusees(brouillon, utilisateur, allume):  # noqa: F811
    brouillon.notes_dictees = "   "
    brouillon.save()
    with pytest.raises(services.ErreurBilan, match="notes"):
        ia.demander_dictee(brouillon, utilisateur)


# --- Interprétation (table de cas) -----------------------------------------------------------------


CAS = [
    # (bloc, valeurs lues, rubriques déjà saisies, champs attendus, valeur de la 1re)
    ("observations_generales", {"installation": "assis_fauteuil"}, {},
     ["installation"], {"choix": "assis_fauteuil"}),
    ("observations_generales", {"posture": ["flexion", "droite"]}, {},
     ["posture"], {"choix": ["droite", "flexion"]}),
    ("observations_generales", {"type_alimentation": "  mixé lisse  "}, {},
     ["type_alimentation"], "mixé lisse"),
    ("observations_repas", {"deglutition_liquides": {"etat": "alteree",
                                                     "choix": ["toux_directe"]}},
     {}, ["deglutition_liquides"], {"etat": "alteree", "choix": ["toux_directe"]}),
    # Décision D84 : toux directe et secondaire, chacune pour les solides et les liquides.
    ("observations_repas", {"deglutition_solides": {"etat": "alteree", "choix": [
        "toux_secondaire", "toux_directe"]}},
     {}, ["deglutition_solides"], {"etat": "alteree",
                                   "choix": ["toux_directe", "toux_secondaire"]}),
    ("observations_repas", {"mastication": {"etat": "alteree", "choix": [],
                                            "autre": "fatigable"}},
     {}, ["mastication"], {"etat": "alteree", "autre": "fatigable"}),
    ("observations_repas", {"deglutition_solides": {"etat": "correcte", "choix": []}},
     {"deglutition_solides": {"etat": "alteree", "choix": ["toux"]}},
     ["deglutition_solides"], {"etat": "correcte", "choix": []}),
    ("diagnostic", {"defauts_retenus": [{"code": "mastication", "precision": "lente"},
                                        {"code": "antecedents", "precision": None}]},
     {}, ["defauts_retenus"], {"choix": ["mastication", "antecedents"],
                               "precisions": {"mastication": "lente"}}),
    # Déjà saisi à l'identique : rien.
    ("observations_generales", {"vigilance": "normale"}, {"vigilance": {"choix": "normale"}},
     [], None),
    # Déjà saisi autrement : proposition.
    ("observations_generales", {"vigilance": "somnolence"},
     {"vigilance": {"choix": "normale", "commentaire": "Commentaire fictif"}},
     ["vigilance"], {"choix": "somnolence"}),
    # Réponse vide : rien.
    ("strategies", {}, {}, [], None),
]


@pytest.mark.parametrize("bloc_code, lues, saisies, champs, premiere", CAS)
def test_interpreter_table_de_cas(brouillon, utilisateur, bloc_code, lues, saisies, champs,  # noqa: F811
                                  premiere):
    for code, valeur in saisies.items():
        services.enregistrer_rubrique(brouillon, code, valeur, utilisateur)
    bilan = Bilan.objects.get(pk=brouillon.pk)
    projets = ia.projets_dictee(bilan, _bloc(bloc_code), _vide(bloc_code, **lues))
    assert [p.champ for p in projets] == champs
    if projets:
        assert projets[0].valeur == premiere
        assert projets[0].valeur_affichee
        if saisies:
            assert "Déjà saisi" in projets[0].explication


@pytest.mark.parametrize("donnees", [
    None, {}, {"rubriques": "n'importe quoi"},
    {"rubriques": {"installation": "debout"}},                    # choix hors liste
    {"rubriques": {"cotation": "AMO 33,99"}},                       # rubrique inconnue
    {"rubriques": {"posture": ["droite", "debout"]}},              # un code hors liste
    {"rubriques": {"deglutition_liquides": {"etat": "moyenne", "choix": []}}},
    {"rubriques": {"deglutition_liquides": ["toux"]}},             # mauvaise forme
    # Ancien choix « Toux : directe / secondaire » (D84) : plus jamais proposé.
    {"rubriques": {"deglutition_liquides": {"etat": "alteree", "choix": ["toux"]}}},
    {"rubriques": {"defauts_retenus": [{"code": "inconnu", "precision": "x"}]}},
])
def test_interpreter_rejette_ce_qui_sort_du_formulaire(brouillon, donnees):
    bilan = Bilan.objects.get(pk=brouillon.pk)
    for code in ia.BLOCS_DICTEE:
        assert ia.projets_dictee(bilan, _bloc(code), donnees) == []


def test_les_mots_des_notes_ne_s_affichent_que_s_ils_y_sont(brouillon):
    bilan = Bilan.objects.get(pk=brouillon.pk)
    reponse = _vide("observations_generales", installation="assis_fauteuil",
                    vigilance="normale",
                    mots={"installation": "assise au fauteuil", "vigilance": "très éveillée"})
    projets = {p.champ: p for p in ia.projets_dictee(bilan, _bloc("observations_generales"),
                                                     reponse)}
    assert projets["installation"].explication == "Dans vos notes : « assise au fauteuil »"
    assert projets["installation"].valeur_affichee == "Assis au fauteuil"
    assert "vigilance" not in projets  # citation absente des notes : la case est écartée


@pytest.mark.parametrize("citation, attendu", [
    ("assise au fauteuil", "assise au fauteuil"),
    ("« Assise au fauteuil. »", "Assise au fauteuil."),                  # ponctuation, casse
    # Deux passages qui se suivent dans les notes : la citation entière est trouvée.
    ("vigilance normale / toux aux liquides", "vigilance normale / toux aux liquides"),
    ("toux aux liquides / assise au fauteuil", "toux aux liquides … assise au fauteuil"),
    ("vigilance normale, très éveillée, toux aux liquides",                # un morceau inventé
     "vigilance normale … toux aux liquides"),
    ("très éveillée", ""), ("fauteuil", "fauteuil"), ("", ""), (None, ""),
    ("sise au fauteu", ""),                                                # pas des mots entiers
    ("normale", "normale"), ("éveillée, normale", ""),                    # morceau d'un seul mot
])
def test_citation_verifiee_mot_pour_mot(citation, attendu):
    assert ia.mots_dans_notes(citation, NOTES) == attendu


def test_sans_citation_des_notes_rien_n_est_propose(brouillon):
    """Constat sur le vrai modèle (14/11/2026) : sans rien dans les notes, il cochait tout.
    Une case sans citation, ou dont la citation n'est pas dans les notes, est écartée."""
    bilan = Bilan.objects.get(pk=brouillon.pk)
    tout = ["tonicite", "amplitude", "precision", "vitesse"]
    bloc = _bloc("motricite_bucco_faciale")
    for mots in ({}, {"motricite_levres": None, "motricite_langue": ""},
                 {"motricite_levres": "lèvres hypotoniques", "motricite_langue": "langue lente"}):
        reponse = _vide("motricite_bucco_faciale", motricite_levres=tout, motricite_langue=tout,
                        mots={"motricite_levres": None, "motricite_langue": None, **mots})
        assert ia.projets_dictee(bilan, bloc, reponse) == []


def test_correcte_ne_coche_aucune_difficulte(brouillon):
    """Le vrai modèle a rendu « correcte » avec une difficulté cochée : on garde « correcte »."""
    bilan = Bilan.objects.get(pk=brouillon.pk)
    reponse = _vide("observations_repas", deglutition_solides={
        "etat": "correcte", "choix": ["deglutitions_multiples"]})
    (projet,) = ia.projets_dictee(bilan, _bloc("observations_repas"), reponse)
    assert projet.valeur == {"etat": "correcte", "choix": []}


def test_la_cotation_n_est_jamais_proposee(brouillon, utilisateur, allume):  # noqa: F811
    client = _traiter(brouillon, utilisateur, {
        ia.code_dictee(c): _vide(c) for c in ia.BLOCS_DICTEE})
    for requete in client.requetes:
        assert "cotation" not in json.dumps(requete.schema)
        assert "cotation" not in requete.utilisateur
    assert not Proposition.objects.filter(champ="cotation").exists()


# --- Acceptation -------------------------------------------------------------------------------------


def test_accepter_enregistre_par_le_metier_et_garde_le_commentaire(brouillon, utilisateur,  # noqa: F811
                                                                   allume):
    services.enregistrer_rubrique(brouillon, "deglutition_liquides", {
        "etat": "correcte", "commentaire": "Commentaire fictif gardé"}, utilisateur)
    _traiter(brouillon, utilisateur, {ia.code_dictee("observations_repas"): _vide(
        "observations_repas", deglutition_liquides={"etat": "alteree",
                                                    "choix": ["toux_directe"]})},
        blocs=["observations_repas"])
    proposition = _ouvertes(brouillon)[0]
    assert "Déjà saisi : Correcte" in proposition.explication
    assert _donnees(brouillon)["deglutition_liquides"]["etat"] == "correcte"  # rien d'écrit
    assistant.accepter(proposition, utilisateur)
    assert _donnees(brouillon)["deglutition_liquides"] == {
        "etat": "alteree", "choix": ["toux_directe"], "commentaire": "Commentaire fictif gardé"}
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.ACCEPTEE


def test_erreur_du_metier_la_proposition_reste_ouverte(brouillon, utilisateur, allume):  # noqa: F811
    _traiter(brouillon, utilisateur, {ia.code_dictee("observations_generales"): _vide(
        "observations_generales", installation="assis_fauteuil")},
        blocs=["observations_generales"])
    proposition = _ouvertes(brouillon)[0]
    # Valeur abîmée : le schéma du bilan la refuse au moment d'enregistrer.
    Proposition.objects.filter(pk=proposition.pk).update(valeur={"choix": "debout"})
    with pytest.raises(ValidationError):
        assistant.accepter(proposition, utilisateur)
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.PROPOSEE
    assert "installation" not in _donnees(brouillon)
    # Une « correction » en texte libre d'une case n'a pas de sens : message clair.
    with pytest.raises(ValidationError, match="touchez directement"):
        assistant.accepter(proposition, utilisateur, "assis au lit")
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.PROPOSEE


def test_mode_simule_les_exemples_sont_sensés(brouillon, utilisateur, allume):  # noqa: F811
    """Sans réponse imposée, le mode simulé répond avec l'exemple de la compétence."""
    demandes, _ = ia.demander_dictee(brouillon, utilisateur)
    for demande in demandes:
        assistant.traiter(demande)
    valeurs = {p.champ: p.valeur for p in _ouvertes(brouillon)}
    # « toux aux liquides » ne dit pas si la toux est directe ou secondaire (décision
    # D84) : rien n'est coché pour elle, l'orthophoniste choisit.
    assert valeurs == {
        "installation": {"choix": "assis_fauteuil"},
        "vigilance": {"choix": "normale"},
        "texture": {"choix": "texture_hachee"},
        "hydratation": {"choix": ["eau_gelifiee"]},
    }
    for p in _ouvertes(brouillon):
        assert p.explication.startswith("Dans vos notes : « ")
    assistant.tout_accepter(Bilan.objects.get(pk=brouillon.pk), utilisateur)
    donnees = _donnees(brouillon)
    assert donnees["texture"] == {"choix": "texture_hachee"}
    # La fiche-patient se déduit toujours des stratégies cochées.
    from apps.bilans import fiche
    assert {"texture_hachee", "eau_gelifiee"} <= set(fiche.pictogrammes_retenus(
        Bilan.objects.get(pk=brouillon.pk)))
    # Textes : exemple sobre, construit avec les seules cases cochées.
    demande = ia.demander_redaction(brouillon, utilisateur)
    assistant.traiter(demande)
    textes = {p.champ: p.valeur for p in _ouvertes(brouillon, ia.CODE_REDACTION)}
    assert textes == {"projet_therapeutique": "Adaptations proposées, si accord médical : "
                                              "texture hachée, eau gélifiée."}


# --- Renouvellement : seulement les différences ------------------------------------------------------


def test_renouvellement_seulement_les_differences(brouillon, utilisateur, allume, faux_pdf,  # noqa: F811
                                                  creer_acte, medecin):
    services.enregistrer_rubrique(brouillon, "installation", {"choix": "assis_fauteuil"},
                                  utilisateur)
    services.enregistrer_rubrique(brouillon, "vigilance", {"choix": "normale"}, utilisateur)
    choisir_le_trouble(brouillon, utilisateur)  # décision D134 : exigé pour finaliser
    precedent = services.finaliser(brouillon, utilisateur, generer_pdf=faux_pdf)
    from datetime import date
    acte2 = creer_acte(precedent.acte.patient, prescripteur=medecin, date=date(2026, 3, 20),
                       type="bilan_renouvellement")
    nouveau = services.copier_pour_renouvellement(precedent, acte2, utilisateur)
    nouveau.notes_dictees = "toujours assise au fauteuil, somnolente aujourd'hui"
    nouveau.save()
    _traiter(nouveau, utilisateur, {ia.code_dictee("observations_generales"): _vide(
        "observations_generales", installation="assis_fauteuil", vigilance="somnolence")},
        blocs=["observations_generales"])
    ouvertes = _ouvertes(nouveau)
    assert [p.champ for p in ouvertes] == ["vigilance"]
    assert "Déjà saisi : Normale" in ouvertes[0].explication


# --- Rédaction ------------------------------------------------------------------------------------------


def test_redaction_requete_compacte_et_propositions(brouillon, utilisateur, allume):  # noqa: F811
    services.enregistrer_rubrique(brouillon, "installation", {"choix": "assis_fauteuil"},
                                  utilisateur)
    choisir_le_trouble(brouillon, utilisateur, {"nature_trouble": {"choix": "dysphagie"},
                                                "severite_dysphagie": {"choix": "moderee"}})
    bilan = Bilan.objects.get(pk=brouillon.pk)
    bilan.conclusion = "Conclusion fictive déjà écrite"
    bilan.save()
    reponse = {"commentaire_specifique": "Toux aux liquides fins.",
               "conclusion": "Dysphagie modérée.",
               "projet_therapeutique": None}
    with essais.reponses_simulees({ia.CODE_REDACTION: reponse}) as client:
        assistant.traiter(ia.demander_redaction(bilan, utilisateur))
    requete = client.requetes[0]
    assert "Installation : Assis au fauteuil" in requete.utilisateur
    # Décision D104 : une seule ligne, le trouble retenu et sa sévérité.
    assert "Diagnostic : Dysphagie modérée" in requete.utilisateur
    assert NOTES in requete.utilisateur
    # Compacte : ni les choix non retenus, ni les codes, ni les rubriques vides.
    for absent in ("Assis sur chaise", "assis_chaise", "Posture", "Légère", "Conclusion fictive"):
        assert absent not in requete.utilisateur
    assert len(requete.utilisateur) < 600
    propositions = {p.champ: p for p in _ouvertes(bilan, ia.CODE_REDACTION)}
    assert set(propositions) == {"commentaire_specifique", "conclusion"}
    assert "Déjà saisi : Conclusion fictive" in propositions["conclusion"].explication
    # Rien n'est écrit sans acceptation.
    bilan.refresh_from_db()
    assert bilan.conclusion == "Conclusion fictive déjà écrite"
    assert "commentaire_specifique" not in _donnees(bilan)
    # Acceptation avec un texte corrigé.
    assistant.accepter(propositions["conclusion"], utilisateur, "Dysphagie modérée corrigée.")
    assistant.accepter(propositions["commentaire_specifique"], utilisateur)
    bilan.refresh_from_db()
    assert bilan.conclusion == "Dysphagie modérée corrigée."
    assert _donnees(bilan)["commentaire_specifique"] == "Toux aux liquides fins."
    propositions["conclusion"].refresh_from_db()
    assert propositions["conclusion"].statut == StatutProposition.CORRIGEE


def test_redaction_texte_vide_refuse(brouillon, utilisateur, allume):  # noqa: F811
    with essais.reponses_simulees({ia.CODE_REDACTION: {
            "commentaire_specifique": None, "conclusion": "Texte fictif.",
            "projet_therapeutique": None}}):
        assistant.traiter(ia.demander_redaction(brouillon, utilisateur))
    proposition = _ouvertes(brouillon, ia.CODE_REDACTION)[0]
    with pytest.raises(ValidationError):
        assistant.accepter(proposition, utilisateur, "   ")
    proposition.refresh_from_db()
    assert proposition.statut == StatutProposition.PROPOSEE


# --- Écrans ---------------------------------------------------------------------------------------------


def test_ecran_du_bilan_notes_et_boutons(connecte, brouillon, utilisateur, allume):  # noqa: F811
    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    assert "Remplir le compte rendu avec l'assistant" in page
    assert "Proposer les textes" in page
    assert "Windows + H" in page and 'name="notes_dictees"' in page


def test_ecran_du_bilan_sans_les_aides_a_la_demande(connecte, brouillon, utilisateur,  # noqa: F811
                                                    allume):
    """Décision D74 : les boutons qui appellent l'assistant sont masqués par défaut ; les
    notes restent, comme ce que l'assistant a déjà préparé."""
    essais.allumer(aides_a_la_demande=False)
    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    assert "Remplir le compte rendu avec l'assistant" not in page
    assert "Proposer les textes" not in page
    assert 'name="notes_dictees"' in page and 'id="assistant-dictee"' in page


def test_ecran_sans_assistant_ni_sur_finalise(connecte, brouillon, utilisateur, faux_pdf):  # noqa: F811
    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    assert "Remplir le compte rendu" not in page  # assistant éteint
    assert 'name="notes_dictees"' in page          # mais les notes saisies restent visibles
    essais.allumer()
    choisir_le_trouble(brouillon, utilisateur)  # décision D134 : exigé pour finaliser
    bilan = services.finaliser(brouillon, utilisateur, generer_pdf=faux_pdf)
    page = connecte.get(reverse("bilans:bilan", args=[bilan.pk])).content.decode()
    assert "Remplir le compte rendu" not in page and "assistant-dictee" not in page
    assert 'name="notes_dictees"' not in page
    reponse = connecte.post(reverse("bilans:assistant_remplir", args=[bilan.pk]), **HX)
    assert reponse.status_code == 409
    assert DemandeIA.objects.count() == 0


def test_bouton_remplir_enregistre_les_notes_puis_met_en_file(connecte, brouillon, allume):  # noqa: F811
    notes = "la langue manque de tonicité, dysphagie modérée"
    reponse = connecte.post(reverse("bilans:assistant_remplir", args=[brouillon.pk]),
                            {"notes_dictees": notes}, **HX)
    assert reponse.status_code == 200
    brouillon.refresh_from_db()
    assert brouillon.notes_dictees == notes
    blocs = set(DemandeIA.objects.values_list("entree__bloc", flat=True))
    assert {"motricite_bucco_faciale", "diagnostic"} <= blocs
    assert "strategies" not in blocs
    html = reponse.content.decode()
    assert "rien dans vos notes" in html and "en file d&#x27;attente" in html
    assert "every 3s" in html  # suivi tant que des blocs attendent


def test_accepter_par_l_ecran_met_a_jour_la_rubrique(connecte, brouillon, utilisateur,  # noqa: F811
                                                     allume):
    _traiter(brouillon, utilisateur, {ia.code_dictee("observations_generales"): _vide(
        "observations_generales", installation="assis_fauteuil", vigilance="normale")},
        blocs=["observations_generales"])
    premiere, seconde = _ouvertes(brouillon)
    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    assert "Assis au fauteuil" in page and "Tout accepter (2 cases)" in page
    reponse = connecte.post(reverse("bilans:assistant_accepter",
                                    args=[brouillon.pk, premiere.pk]), **HX)
    assert reponse.status_code == 200
    html = reponse.content.decode()
    assert 'id="rubrique-installation" data-rubrique="installation" hx-swap-oob="true"' in html
    assert _donnees(brouillon)["installation"] == {"choix": "assis_fauteuil"}
    reponse = connecte.post(reverse("bilans:assistant_ignorer",
                                    args=[brouillon.pk, seconde.pk]), **HX)
    assert reponse.status_code == 200
    assert "vigilance" not in _donnees(brouillon)
    assert _ouvertes(brouillon) == []


def test_tout_accepter_ne_prend_que_les_cases(connecte, brouillon, utilisateur, allume):  # noqa: F811
    _traiter(brouillon, utilisateur, {ia.code_dictee("observations_generales"): _vide(
        "observations_generales", installation="assis_fauteuil", vigilance="normale")},
        blocs=["observations_generales"])
    with essais.reponses_simulees({ia.CODE_REDACTION: {
            "commentaire_specifique": None, "conclusion": "Conclusion fictive.",
            "projet_therapeutique": None}}):
        assistant.traiter(ia.demander_redaction(brouillon, utilisateur))
    reponse = connecte.post(reverse("bilans:assistant_tout_accepter", args=[brouillon.pk]),
                            **HX)
    assert reponse.status_code == 200
    assert reponse.content.decode().count('hx-swap-oob="true"') == 2
    assert _donnees(brouillon)["vigilance"] == {"choix": "normale"}
    assert len(_ouvertes(brouillon, ia.CODE_REDACTION)) == 1  # le texte attend sa relecture
    brouillon.refresh_from_db()
    assert brouillon.conclusion == ""


def test_texte_corrige_par_l_ecran(connecte, brouillon, utilisateur, allume):  # noqa: F811
    with essais.reponses_simulees({ia.CODE_REDACTION: {
            "commentaire_specifique": None, "conclusion": "Conclusion fictive.",
            "projet_therapeutique": None}}):
        assistant.traiter(ia.demander_redaction(brouillon, utilisateur))
    proposition = _ouvertes(brouillon, ia.CODE_REDACTION)[0]
    page = connecte.get(reverse("bilans:assistant_redaction", args=[brouillon.pk])).content
    assert b"Conclusion fictive." in page and b'name="valeur"' in page
    url = reverse("bilans:assistant_accepter", args=[brouillon.pk, proposition.pk])
    reponse = connecte.post(url, {"valeur": ""}, **HX)
    assert reponse.status_code == 422 and "Texte vide" in reponse.content.decode()
    reponse = connecte.post(url, {"valeur": "Conclusion fictive relue."}, **HX)
    assert reponse.status_code == 200
    assert f'id="champ-bilans-bilan-{brouillon.pk}-conclusion"' in reponse.content.decode()
    brouillon.refresh_from_db()
    assert brouillon.conclusion == "Conclusion fictive relue."


def test_proposition_d_un_autre_bilan_refusee(connecte, brouillon, utilisateur, allume,  # noqa: F811
                                              creer_patient, lieu, creer_acte):
    _traiter(brouillon, utilisateur, {ia.code_dictee("observations_generales"): _vide(
        "observations_generales", vigilance="normale")}, blocs=["observations_generales"])
    proposition = _ouvertes(brouillon)[0]
    autre = services.creer_pour_acte(creer_acte(creer_patient(lieu)), utilisateur)
    reponse = connecte.post(reverse("bilans:assistant_accepter",
                                    args=[autre.pk, proposition.pk]), **HX)
    assert reponse.status_code == 404


# --- Confidentialité des notes et des textes -----------------------------------------------------------


def test_notes_et_textes_jamais_au_journal(connecte, brouillon, utilisateur, allume, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    notes = f"{TEMOIN_NOTES} assise au fauteuil, toux aux liquides"
    reponse = connecte.post(url_edition(brouillon, "notes_dictees"),
                            {"notes_dictees": notes}, **HX)
    assert reponse.status_code == 200
    connecte.post(reverse("bilans:assistant_remplir", args=[brouillon.pk]),
                  {"notes_dictees": notes}, **HX)
    assistant.traiter_file()
    connecte.post(reverse("bilans:assistant_tout_accepter", args=[brouillon.pk]), **HX)
    with essais.reponses_simulees({ia.CODE_REDACTION: {
            "commentaire_specifique": TEMOIN_TEXTE, "conclusion": None,
            "projet_therapeutique": None}}):
        connecte.post(reverse("bilans:assistant_textes", args=[brouillon.pk]), **HX)
        assistant.traiter_file()
    proposition = _ouvertes(brouillon, ia.CODE_REDACTION)[0]
    connecte.post(reverse("bilans:assistant_accepter", args=[brouillon.pk, proposition.pk]),
                  {"valeur": TEMOIN_TEXTE + " relu"}, **HX)
    assert _donnees(brouillon)["commentaire_specifique"] == TEMOIN_TEXTE + " relu"
    assert _donnees(brouillon)["installation"] == {"choix": "assis_fauteuil"}
    patient = brouillon.acte.patient
    interdits = [TEMOIN_NOTES, TEMOIN_TEXTE, "assise au fauteuil", patient.nom, patient.prenom]
    for entree in Journal.objects.all():
        texte = f"{entree.action} {json.dumps(entree.detail, default=str)}"
        for interdit in interdits:
            assert interdit not in texte, (entree.action, interdit)
    for enregistrement in caplog.records:
        for interdit in interdits:
            assert interdit not in enregistrement.getMessage(), (enregistrement.name, interdit)
    # La file ne garde jamais les notes (relues au traitement).
    for demande in DemandeIA.objects.all():
        assert TEMOIN_NOTES not in json.dumps(demande.entree)


def test_notes_absentes_du_pdf_de_la_fiche_et_des_messages(connecte, brouillon, utilisateur,  # noqa: F811
                                                           remplir, faux_pdf):
    brouillon.notes_dictees = f"{TEMOIN_NOTES} notes fictives de la visite"
    brouillon.save()
    remplir(brouillon)
    apercu = connecte.get(reverse("bilans:apercu", args=[brouillon.pk])).content.decode()
    assert TEMOIN_NOTES not in apercu
    bilan = services.finaliser(brouillon, utilisateur, generer_pdf=faux_pdf)
    services.generer_fiche(bilan, utilisateur, generer_pdf=faux_pdf)
    assert len(faux_pdf.html) == 2
    for html in faux_pdf.html:
        assert TEMOIN_NOTES not in html
    for canal in (CanalEnvoi.EMAIL, CanalEnvoi.APICRYPT):
        envoi = services.preparer_envoi(bilan, canal)
        assert TEMOIN_NOTES not in envoi.corps and TEMOIN_NOTES not in envoi.objet
    fiche = connecte.get(reverse("bilans:apercu_fiche", args=[bilan.pk])).content.decode()
    assert TEMOIN_NOTES not in fiche
    # Notes figées avec le compte rendu (lecture seule).
    bilan.notes_dictees = "modifiées"
    with pytest.raises(ValidationError):
        bilan.save()


# --- Décision D84 : la dictée distingue toux directe et toux secondaire ----------------------


def test_d84_mode_simule_toux_directe_seulement_si_dite(brouillon, utilisateur, allume):  # noqa: F811
    brouillon.notes_dictees = "toux directe aux liquides, toux secondaire aux solides"
    brouillon.save()
    demandes, _ = ia.demander_dictee(brouillon, utilisateur, bloc="observations_repas")
    for demande in demandes:
        assistant.traiter(demande)
    valeurs = {p.champ: p.valeur for p in _ouvertes(brouillon)}
    assert valeurs == {
        "deglutition_liquides": {"etat": "alteree", "choix": ["toux_directe"]},
        "deglutition_solides": {"etat": "alteree", "choix": ["toux_secondaire"]},
    }


def test_d84_consigne_du_repas_cite_les_deux_toux():
    systeme, message = ia.consigne(_bloc("observations_repas"), NOTES)
    assert "toux_directe" in message and "toux_secondaire" in message
    assert '"toux"' not in json.dumps(ia.schema_reponse(_bloc("observations_repas")))


# --- Décision D104 : dysphagie ou presbyphagie, cinq degrés -----------------------------------


def test_d104_dictee_connait_la_presbyphagie_et_les_cinq_degres():
    bloc = _bloc("diagnostic")
    description = ia.description_bloc(bloc)
    assert "nature_trouble 1: dysphagie, presbyphagie" in description
    assert ("severite_dysphagie 1: legere, legere_a_moderee, moderee, moderee_a_severe, "
            "severe") in description
    reponse = ia.schema_reponse(bloc)["properties"]["rubriques"]["properties"]
    assert reponse["nature_trouble"]["enum"] == ["dysphagie", "presbyphagie", None]
    assert len(reponse["severite_dysphagie"]["enum"]) == 6  # cinq degrés et null
    assert ia.bloc_concerne("presbyphagie modérée", bloc)
    _, message = ia.consigne(bloc, NOTES)
    assert "presbyphagie" in message


def test_d104_redaction_ne_cite_que_le_trouble_retenu(brouillon, utilisateur, allume):  # noqa: F811
    services.enregistrer_rubrique(brouillon, "nature_trouble", {"choix": "presbyphagie"},
                                  utilisateur)
    bilan = Bilan.objects.get(pk=brouillon.pk)
    resume = ia.resume_cases(bilan)
    # Décision D134 : la presbyphagie n'a pas de degré.
    assert "Diagnostic : Presbyphagie" in resume and "Presbyphagie " not in resume
    assert "ysphagie" not in resume  # jamais l'autre trouble
    assistant.traiter(ia.demander_redaction(bilan, utilisateur))
    textes = {p.champ: p.valeur for p in _ouvertes(bilan, ia.CODE_REDACTION)}
    assert textes["conclusion"] == "Presbyphagie."


# --- Décision D82 : la dictée n'est pas le mode normal ----------------------------------------


def test_d82_zone_des_notes_masquee_par_defaut(connecte, acte, utilisateur, cabinet):  # noqa: F811
    from apps.bilans.models import ParametresBilans

    essais.allumer()
    bilan = services.creer_pour_acte(acte, utilisateur)
    url = reverse("bilans:bilan", args=[bilan.pk])
    page = connecte.get(url).content.decode()
    assert 'name="notes_dictees"' not in page and "Remplir le compte rendu" not in page
    reponse = connecte.post(reverse("bilans:assistant_remplir", args=[bilan.pk]),
                            {"notes_dictees": "assise au fauteuil"}, **HX)
    assert reponse.status_code == 409 and DemandeIA.objects.count() == 0
    parametres = ParametresBilans.charger()
    parametres.proposer_dictee = True
    parametres.save()
    page = connecte.get(url).content.decode()
    assert 'name="notes_dictees"' in page and "Remplir le compte rendu avec l'assistant" in page


# --- Décision D134 : trouble jamais déduit, presbyphagie sans degré -----------------------------


def test_d134_consigne_du_diagnostic():
    _, message = ia.consigne(_bloc("diagnostic"), NOTES)
    assert "jamais pour une presbyphagie" in message
    assert "dysphagie ou presbyphagie seulement si les notes le disent" in message


def test_d134_aucun_degre_propose_pour_une_presbyphagie(brouillon, utilisateur, allume):  # noqa: F811
    """Les notes parlent d'une presbyphagie : l'assistant ne propose aucun degré (même si
    le modèle en renvoie un) ; le degré déjà coché sera effacé, et la proposition le dit."""
    choisir_le_trouble(brouillon, utilisateur)  # dysphagie légère déjà cochée
    brouillon.notes_dictees = "presbyphagie modérée, assise au fauteuil"
    brouillon.save()
    _traiter(brouillon, utilisateur, {ia.code_dictee("diagnostic"): _vide(
        "diagnostic", nature_trouble="presbyphagie", severite_dysphagie="moderee",
        mots={"nature_trouble": "presbyphagie modérée",
              "severite_dysphagie": "presbyphagie modérée"})}, blocs=["diagnostic"])
    ouvertes = _ouvertes(brouillon)
    assert [p.champ for p in ouvertes] == ["nature_trouble"]
    assert ia.EFFACE_DEGRE in ouvertes[0].explication
    assistant.accepter(ouvertes[0], utilisateur)
    assert _donnees(brouillon) == {"nature_trouble": {"choix": "presbyphagie"}}


def test_d134_redaction_simulee_ne_deduit_pas_le_trouble(brouillon, utilisateur, allume):  # noqa: F811
    """Sans trouble coché, le texte simulé ne nomme aucun trouble (plus de « Dysphagie »
    par défaut) : il cite seulement les défauts retenus."""
    services.enregistrer_rubrique(brouillon, "severite_dysphagie", {"choix": "moderee"},
                                  utilisateur)
    services.enregistrer_rubrique(brouillon, "defauts_retenus", {"choix": ["mastication"]},
                                  utilisateur)
    bilan = Bilan.objects.get(pk=brouillon.pk)
    assert "Diagnostic :" not in ia.resume_cases(bilan)  # aucun trouble cité
    assistant.traiter(ia.demander_redaction(bilan, utilisateur))
    textes = {p.champ: p.valeur for p in _ouvertes(bilan, ia.CODE_REDACTION)}
    assert textes["conclusion"] == "Défauts retenus : défaut de mastication."
    assert "ysphagie" not in textes["conclusion"]
