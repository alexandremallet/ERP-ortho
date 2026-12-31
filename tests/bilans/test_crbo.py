"""Compte rendu de bilan (CRBO) : contenu, finalisation, révision, cotation, renouvellement
(brief §6.9, §12 lot 7 « le PDF reprend toutes les rubriques de l'annexe B ») — fictif.

Depuis la décision D50, le compte rendu reproduit la mise en page du modèle de
l'orthophoniste : chaque rubrique à choix liste TOUS ses choix, une case cochée devant
ceux retenus (repères ``data-rubrique``, ``data-choix``, ``data-retenu``). Deux exceptions,
comme dans le modèle : le diagnostic n'écrit que le trouble retenu et sa sévérité (décision
D104) ; les stratégies d'adaptation écrivent les choix retenus à la suite de leur libellé
(le modèle laisse « Texture : » à compléter). Décision D133 : deux pages A4 au plus, aux
tailles du modèle (vrais PDF : test_deux_pages.py) ; D134 : le trouble est exigé."""
import html as html_mod
import re

import pytest
from django.core.exceptions import ValidationError

from apps.actes.models import Acte, Nomenclature, TypeActe
from apps.bilans import rendu
from apps.bilans import schema as sch
from apps.bilans import services
from apps.bilans.models import Bilan, BilanDeglutition, ContenuFige, RevisionBilan, StatutBilan
from apps.documents.models import Document, TypeDocument
from apps.documents.stockage import ouvrir
from apps.socle.models import Journal, Tache

from .conftest import DIAGNOSTIC_COMPLET, choisir_le_trouble, valeur_complete
from apps.actes.reglages import regler_acces_direct

pytestmark = pytest.mark.django_db

SCHEMA = sch.schema()
REPAS = {r.code for r in SCHEMA.bloc_de("mastication").rubriques}
# Rubriques dont le compte rendu n'écrit que les choix retenus (D104, stratégies du modèle).
ECRITES = {"nature_trouble", "severite_dysphagie"} | {
    r.code for r in SCHEMA.bloc_de("texture").rubriques}

# Intitulés du modèle de compte rendu (templates/bilans/crbo.docx), recopiés à la main,
# dans l'ordre du document ; AUCUNE coordonnée ni nom réel (ceux-ci viennent des
# paramètres du cabinet). Le titre est en capitales, comme dans le modèle.
INTITULES_DU_MODELE = [
    "BILAN DES FONCTIONS ORO-MYO-FACIALES ET DE L'ORALITÉ / DÉGLUTITION",
    "Informations & Contexte", "Patient", "Naissance", "Type de bilan", "Date du bilan",
    "Facturation", "Indications :",
    "Observations générales et clinique",
    "Installation", "Allongé", "Assis au lit", "Assis au fauteuil", "Assis sur chaise",
    "Posture", "Droite", "Penchée", "En extension", "Flexion", "Voûtée",
    "Type d’alimentation",
    "Mode d’alimentation", "Orale", "Per-os", "SNG", "Gastrostomie / Jéjunostomie",
    "Respiration", "Normale", "Encombrements",
    "Vigilance", "Somnolence",
    "Paralysie faciale", "Gauche", "Totale", "⅓ inférieur", "Non observé",
    "Dissociation auto-volontaire", "Présence", "Non observée",
    "Canule", "Absence",
    "Toux volontaire", "Efficace", "Non efficace", "Non obtenue",
    "Toux réflexe", "Diminuée",
    "Dentition", "Correcte", "Edentement", "Absente", "App Dentaire haut+bas",
    "Motricité bucco-faciale", "Zone", "Praxies évaluées", "Perturbations",
    "Lèvres", "Pincement / arrondir / protrusion (baiser) / étirement (sourire) / siffler / /papapa/",
    "Mandibule", "Ouverture / fermeture / mouvements diduction / mouvements mastication",
    "Langue", "Tirer / vers le haut / vers le bas / droite / gauche / reculer / balayage palais "
              "/ claquer / lécher lèvres",
    "Joues", "Gonfler / creuser",
    "Tonicité", "Amplitude", "Précision", "Vitesse",
    "Commentaires spécifiques",
    "Observations au repas", "SOLIDES", "LIQUIDES",
    "Mise en bouche", "Altérée", "Difficultés motrices d’un membre supérieur",
    "Difficultés d’ouverture / fermeture de bouche", "Trop grosses quantités en bouche",
    "Autre :",
    "Mastication", "Ralentie", "Asymétrique", "Inefficace / peu efficace / efficacité altérée",
    "Autres :",
    "Déglutition", "Le patient garde en bouche", "Le patient fait un effort pour avaler",
    "Déglutitions multiples", "Elévation laryngée : absente / réduite / ralentie",
    "Toux directe", "Toux secondaire", "Hemmage / Voix mouillée",
    "Stases buccales après déglutition", "Incontinence labiale", "Reflux nasal",
    "Retard de déclenchement pharyngé",
    # Décision D104 : « Sévérité de la dysphagie : … » devient le trouble retenu suivi de
    # sa sévérité (« Dysphagie légère à modérée », « Presbyphagie modérée »).
    "Diagnostic Orthophonique",
    "Défaut de transport laryngé (ascension laryngée)", "Défaut de vidange buccale",
    "Défaut de protection des voies aériennes", "Défaut de mastication",
    "Défaut de mécanisme d’expulsion", "Défaut de motricité bucco-faciale impactant",
    "Défaut de mise en bouche", "Défaut d’installation / posture",
    "Pathologie à risques de fausses routes", "Troubles cognitifs",
    "Antécédents de fausses routes / pneumopathies",
    "Stratégies d’adaptation", "Adaptation des textures/de l’hydratation :",
    "Si accord médical, je propose les adaptations suivantes",
    "Texture :", "Hydratation :", "Pain :", "Médicaments :", "Aliments à éviter :",
    "Postures :", "Manœuvres :", "Autres stratégies :",
    "Remis à l’équipe soignante pour servir et faire valoir ce que de droit (copie au "
    "médecin prescripteur).",
    "Orthophoniste conventionnée", "ADELI :", "Téléphone :", "Email :",
]


def _texte(html: str) -> str:
    """Texte lisible : balises retirées, entités décodées."""
    return html_mod.unescape(re.sub(r"<[^>]+>", "", html))


def _segment(html: str, code: str) -> str:
    """Morceau du CRBO propre à une rubrique : de son repère ``data-rubrique`` au repère
    suivant."""
    debut = html.index(f'data-rubrique="{code}"')
    fins = [i for i in (html.find("data-rubrique=", debut + 15),
                        html.find("data-difficultes=", debut)) if i != -1]
    return html[debut: min(fins) if fins else len(html)]


def _difficultes(html: str, code: str) -> str:
    """Colonne des difficultés de la ligne du tableau des repas qui contient la rubrique."""
    for trouve in re.finditer(r'data-difficultes="([^"]*)">(.*?)</td>', html, re.S):
        if code in trouve.group(1).split():
            return trouve.group(2)
    raise AssertionError(f"ligne des repas absente pour {code}")


def _valeur(html: str, code: str) -> str:
    trouve = re.search(rf'data-valeur="{code}"[^>]*>(.*?)</(?:span|div|td)>', html, re.S)
    if not trouve:
        raise AssertionError(f"valeur de {code} absente du CRBO")
    return html_mod.unescape(trouve.group(1))


def _retenus(morceau: str) -> set[str]:
    return set(re.findall(r'data-choix="([^"]+)" data-retenu="oui"', morceau))


def _listes(morceau: str) -> set[str]:
    return set(re.findall(r'data-choix="([^"]+)" data-retenu="(?:oui|non)"', morceau))


@pytest.fixture
def complet(bilan, remplir, cabinet):
    """Bilan entièrement rempli, copie à l'équipe soignante, cabinet fictif complet."""
    cabinet.numero_adeli = "000000000"
    cabinet.email = "cabinet.fictif@exemple.invalid"
    cabinet.save()
    bilan.observations_generales = "Observations générales fictives"
    bilan.conclusion = "Conclusion fictive"
    bilan.projet_therapeutique = "Projet thérapeutique fictif"
    bilan.copie_equipe_soignante = True
    bilan.save()
    return bilan, remplir(bilan)


@pytest.mark.parametrize("rubrique", SCHEMA.rubriques, ids=lambda r: r.code)
def test_critere_lot7_chaque_rubrique_du_schema_dans_le_crbo(rubrique, complet):
    """Test généré depuis le schéma : libellé, TOUS les choix listés, cases cochées
    exactement devant les choix retenus, textes saisis présents."""
    bilan, valeurs = complet
    html = rendu.html_crbo(bilan)
    texte = _texte(html)
    assert rubrique.libelle in texte, rubrique.code
    morceau = _segment(html, rubrique.code)
    if not rubrique.stockee:
        assert _valeur(html, rubrique.code).strip(), rubrique.code
        return
    valeur = valeurs[rubrique.code]
    if rubrique.type == sch.TEXTE:
        assert valeur in _texte(morceau)
        return
    retenus = set(sch.choix_retenus(rubrique, valeur))
    if rubrique.code in REPAS:
        # État (correcte / altérée) dans la colonne SOLIDES ou LIQUIDES ; difficultés
        # dans la dernière colonne de la ligne.
        assert _retenus(morceau) == {valeur["etat"]}
        assert _listes(morceau) == set(rubrique.codes_etat)
        colonne = _difficultes(html, rubrique.code)
        assert retenus <= _retenus(colonne)
        assert set(rubrique.codes_proposes) <= _listes(colonne)
    elif rubrique.code in ECRITES:
        # Seuls les choix retenus sont écrits ; les autres n'apparaissent pas.
        assert _retenus(morceau) == retenus, rubrique.code
        assert _listes(morceau) == retenus, rubrique.code
        for code in set(rubrique.codes_proposes) - retenus:
            assert rubrique.libelle_choix(code) not in _texte(morceau), (rubrique.code, code)
    else:
        assert _retenus(morceau) == retenus, rubrique.code
        assert _listes(morceau) == set(rubrique.codes_proposes), rubrique.code
    for cle in ("autre", "commentaire"):
        if valeur.get(cle):
            assert valeur[cle] in texte, (rubrique.code, cle)
    for precision in (valeur.get("precisions") or {}).values():
        assert precision in _texte(morceau)


def test_d50_intitules_du_modele_dans_le_crbo(complet):
    bilan, _ = complet
    texte = _texte(rendu.html_crbo(bilan))
    manquants = [i for i in INTITULES_DU_MODELE if i not in texte]
    assert manquants == []
    # Ordre des blocs du modèle.
    positions = [texte.index(i) for i in (
        "Informations & Contexte", "Observations générales et clinique",
        "Motricité bucco-faciale", "Commentaires spécifiques", "Observations au repas",
        "Diagnostic Orthophonique", "Stratégies d’adaptation", "Remis à l’équipe soignante")]
    assert positions == sorted(positions)


def test_d50_coordonnees_du_cabinet_viennent_des_parametres(complet, cabinet):
    bilan, _ = complet
    texte = _texte(rendu.html_crbo(bilan))
    assert "Camille ORTHOFICTIVE" in texte  # bandeau et pied de page
    assert "ADELI : 000000000" in texte
    assert "Téléphone : 01 00 00 00 00" in texte
    assert "Email : cabinet.fictif@exemple.invalid" in texte
    assert cabinet.mention_confidentialite in texte
    assert cabinet.signature_comptes_rendus in texte
    assert "http://" not in texte and "https://" not in texte


def test_valeurs_communes_dans_le_crbo(bilan, medecin, cabinet):
    bilan.conclusion = "Conclusion fictive"
    bilan.save()
    html = rendu.html_crbo(bilan)
    patient = bilan.acte.patient
    assert patient.reference in _valeur(html, "patient")
    assert f"{patient.date_naissance:%d/%m/%Y}" in _valeur(html, "naissance")
    assert "Bilan initial" in _valeur(html, "type_bilan")
    assert "01/03/2026" in _valeur(html, "date_bilan")
    assert "AMO 33,99" in _valeur(html, "cotation")
    assert medecin.nom.upper() in _valeur(html, "destinataire")
    assert "Conclusion fictive" in _valeur(html, "conclusion")
    assert cabinet.mention_confidentialite in _valeur(html, "confidentialite")
    assert cabinet.signature_comptes_rendus in _valeur(html, "signature")
    assert "Ville-Essai".upper() in _texte(html)  # bloc destinataire : adresse du médecin
    assert sch.TITRE_DEGLUTITION.upper() in _texte(html)


def test_aucune_rubrique_omise_dans_un_bilan_vide(bilan_vide):
    bilan = bilan_vide
    html = rendu.html_crbo(bilan)
    for rubrique in SCHEMA.rubriques:
        if rubrique.code in ("observations_generales", "conclusion", "projet_therapeutique"):
            continue  # données communes : affichées quand elles sont remplies
        assert f'data-rubrique="{rubrique.code}"' in html, rubrique.code
        if rubrique.stockee:
            assert f'data-valeur="{rubrique.code}" data-renseignee="non"' in html, rubrique.code
    assert 'data-retenu="oui"' not in html  # aucune case cochée
    assert html.index('data-rubrique="installation"') < html.index('data-rubrique="motricite_levres"') \
        < html.index('data-rubrique="mastication"') < html.index('data-rubrique="texture"') \
        < html.index('data-rubrique="signature"')


def test_ancienne_version_du_schema_toujours_lue_et_rendue(bilan, utilisateur):
    """Un bilan saisi avec la version 1 garde sa version et se rend avec ses libellés."""
    deglutition = bilan.deglutition
    deglutition.version_schema = 1
    deglutition.donnees = {}
    deglutition.save()
    services.enregistrer_rubrique(bilan, "mode_alimentation",
                                  {"choix": ["gastrostomie_jejunostomie"]}, utilisateur)
    services.enregistrer_rubrique(bilan, "mise_en_bouche_liquides",
                                  {"etat": "alteree", "choix": ["grosses_quantites"]},
                                  utilisateur)
    bilan = Bilan.objects.get(pk=bilan.pk)
    assert bilan.deglutition.version_schema == 1
    html = rendu.html_crbo(bilan)
    texte = _texte(html)
    assert 'data-version-schema="1"' in html
    assert "Gastrostomie ou jéjunostomie" in texte  # libellé de la version 1
    assert _retenus(_segment(html, "mode_alimentation")) == {"gastrostomie_jejunostomie"}
    assert _retenus(_segment(html, "mise_en_bouche_liquides")) == {"alteree"}
    assert "grosses_quantites" in _retenus(_difficultes(html, "mise_en_bouche_liquides"))
    assert "Trop grosses quantités (liquides)" in texte
    assert "Praxies évaluées" in texte  # même mise en page, praxies vides en version 1


# --- Création ------------------------------------------------------------------------------


def test_creation_depuis_l_acte(acte, utilisateur, medecin):
    bilan = services.creer_pour_acte(acte, utilisateur)
    assert bilan.titre == "Bilan des fonctions oro-myo-faciales et de l'oralité / déglutition"
    assert bilan.destinataire == medecin
    assert bilan.statut == StatutBilan.BROUILLON
    assert bilan.deglutition.version_schema == sch.VERSION_COURANTE
    assert services.creer_pour_acte(acte, utilisateur).pk == bilan.pk  # idempotent


def test_destinataire_par_defaut(lieu, creer_patient, creer_acte, creer_contact, utilisateur):
    traitant, habituel, prescripteur = creer_contact(), creer_contact(), creer_contact()
    patient = creer_patient(lieu, medecin_traitant=traitant, prescripteur_habituel=habituel)
    assert services.creer_pour_acte(creer_acte(patient, prescripteur=prescripteur),
                                    utilisateur).destinataire == prescripteur
    assert services.destinataire_par_defaut(creer_acte(patient)) == habituel
    seul = creer_patient(lieu, medecin_traitant=traitant)
    assert services.destinataire_par_defaut(creer_acte(seul)) == traitant
    # Accès direct (réglage activé) : le compte rendu va au médecin traitant.
    regler_acces_direct(True)
    direct = creer_acte(patient, prescripteur=prescripteur, base_prise_en_charge="acces_direct")
    assert services.destinataire_par_defaut(direct) == traitant


def test_seance_sans_compte_rendu(patient, creer_acte, utilisateur):
    code = Nomenclature.objects.filter(type="seance").values_list("code", flat=True).first()
    seance = creer_acte(patient, type=TypeActe.SEANCE, code=code)
    assert not Tache.objects.filter(cle=services.cle_tache_rediger(seance.pk)).exists()
    with pytest.raises(services.ErreurBilan):
        services.creer_pour_acte(seance, utilisateur)


# --- Finalisation --------------------------------------------------------------------------


def test_finalisation_refusee_si_en_tete_incomplet(acte, utilisateur, faux_pdf, cabinet):
    bilan = services.creer_pour_acte(acte, utilisateur)  # indications vides
    with pytest.raises(services.EnTeteIncomplete) as erreur:
        services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    # Décision D134 : le trouble manque aussi (il est exigé, jamais déduit).
    assert [c for c, _ in erreur.value.manquants] == ["indications", "nature_trouble"]
    bilan.refresh_from_db()
    assert bilan.statut == StatutBilan.BROUILLON and bilan.document_id is None
    assert faux_pdf.html == []


def test_finalisation_refusee_sans_naissance_ni_destinataire(lieu, creer_patient, creer_acte,
                                                             utilisateur, faux_pdf, cabinet):
    patient = creer_patient(lieu, naissance=False)
    bilan = services.creer_pour_acte(creer_acte(patient), utilisateur)
    with pytest.raises(services.EnTeteIncomplete) as erreur:
        services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    assert {c for c, _ in erreur.value.manquants} == {"naissance", "indications", "destinataire",
                                                      "nature_trouble"}


def test_finalisation_fige_le_compte_rendu(bilan, remplir, utilisateur, faux_pdf):
    remplir(bilan)
    bilan = services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    assert bilan.statut == StatutBilan.FINALISE and bilan.finalise_le is not None
    document = bilan.document
    assert document.type == TypeDocument.CRBO and document.patient_id == bilan.acte.patient_id
    assert bilan.empreinte_pdf == document.empreinte
    assert ouvrir(document).read_bytes().startswith(b"%PDF-")
    assert document.nom_fichier.startswith("CRBO-Déglutition-")
    assert "Aperçu" not in faux_pdf.html[-1]
    # Figé : ni les rubriques, ni les données communes, ni une seconde finalisation.
    with pytest.raises(services.BilanFige):
        services.enregistrer_rubrique(bilan, "installation", {"choix": "allonge"}, utilisateur)
    bilan.conclusion = "Modification interdite"
    with pytest.raises(ContenuFige):
        bilan.save()
    deglutition = BilanDeglutition.objects.get(bilan=bilan)
    deglutition.donnees = {}
    with pytest.raises(ContenuFige):
        deglutition.save()
    with pytest.raises(services.BilanFige):
        services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    assert Journal.objects.filter(action="bilan_finalise", objet_id=bilan.pk).count() == 1


def test_echec_du_pdf_ne_change_rien(bilan, utilisateur, settings):
    from .conftest import FauxPDF

    avant = Document.objects.count()
    with pytest.raises(RuntimeError):
        services.finaliser(bilan, utilisateur, generer_pdf=FauxPDF(echouer=True))
    bilan.refresh_from_db()
    assert bilan.statut == StatutBilan.BROUILLON and Document.objects.count() == avant


def test_rouvrir_trace_et_archive(bilan, remplir, utilisateur, faux_pdf):
    remplir(bilan)
    bilan = services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    premier = bilan.document_id
    with pytest.raises(services.ErreurBilan):
        services.rouvrir(bilan, "   ", utilisateur)
    motif = "Motif fictif : erreur de saisie"
    bilan = services.rouvrir(bilan, motif, utilisateur)
    assert bilan.statut == StatutBilan.BROUILLON and bilan.revision == 2
    assert bilan.document_id is None
    revision = RevisionBilan.objects.get(bilan=bilan)
    assert (revision.numero, revision.document_id, revision.motif) == (1, premier, motif)
    entree = Journal.objects.get(action="bilan_rouvert", objet_id=bilan.pk)
    assert entree.detail["revision"] == 2 and motif not in str(entree.detail)
    assert Document.objects.filter(pk=premier).exists()  # l'ancien PDF reste archivé
    services.enregistrer_rubrique(bilan, "installation", {"choix": "allonge"}, utilisateur)
    bilan = services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    assert bilan.revision == 2 and bilan.document_id != premier


# --- Cotation ------------------------------------------------------------------------------


def test_cotation_modifiee_depuis_le_bilan_met_a_jour_l_acte(bilan, utilisateur):
    acte = services.modifier_cotation(bilan, utilisateur, type_acte=TypeActe.BILAN_RENOUVELLEMENT)
    assert acte.type == TypeActe.BILAN_RENOUVELLEMENT
    assert str(acte.coefficient) == "23.79" and str(acte.montant_acte) == "61.85"
    assert "AMO 23,79" in rendu.html_crbo(bilan)
    autre = Nomenclature.objects.filter(type="bilan").exclude(pk=acte.nomenclature_id) \
        .filter(tarifs__renouvellement=False).first()
    acte = services.modifier_cotation(bilan, utilisateur, nomenclature=autre,
                                      type_acte=TypeActe.BILAN_INITIAL)
    assert acte.nomenclature == autre
    assert Journal.objects.filter(action="bilan_cotation", objet_id=bilan.pk).count() == 2


def test_cotation_refusee_par_un_acte_fige(bilan, utilisateur, horloge):
    Acte.objects.filter(pk=bilan.acte_id).update(fige_le=horloge())
    with pytest.raises(services.CotationRefusee):
        services.modifier_cotation(bilan, utilisateur, type_acte=TypeActe.BILAN_RENOUVELLEMENT)
    assert Acte.objects.get(pk=bilan.acte_id).type == TypeActe.BILAN_INITIAL


def test_cotation_refusee_sur_bilan_finalise(bilan, utilisateur, faux_pdf):
    services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    with pytest.raises(services.BilanFige):
        services.modifier_cotation(bilan, utilisateur, type_acte=TypeActe.BILAN_RENOUVELLEMENT)


# --- Renouvellement ------------------------------------------------------------------------


def test_renouvellement_part_d_une_copie(bilan, remplir, utilisateur, faux_pdf, patient,
                                         creer_acte, medecin):
    bilan.conclusion = "Conclusion fictive initiale"
    bilan.save()
    valeurs = remplir(bilan, {"installation": {"choix": "allonge"},
                              "hydratation": {"choix": ["eau_gelifiee"]}})
    precedent = services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    from datetime import date

    acte2 = creer_acte(patient, date=date(2026, 9, 1), type=TypeActe.BILAN_RENOUVELLEMENT,
                       prescripteur=medecin)
    nouveau = services.creer_pour_acte(acte2, utilisateur)
    assert list(services.precedents_possibles(nouveau)) == [precedent]
    nouveau = services.copier_pour_renouvellement(precedent, acte2, utilisateur)
    assert nouveau.precedent_id == precedent.pk and nouveau.pk != precedent.pk
    assert nouveau.deglutition.donnees == {k: sch.normaliser(SCHEMA.rubrique(k), v)
                                           for k, v in {**DIAGNOSTIC_COMPLET, **valeurs}.items()}
    assert nouveau.conclusion == "Conclusion fictive initiale"
    assert nouveau.statut == StatutBilan.BROUILLON
    # Modifiable sans toucher l'original.
    services.enregistrer_rubrique(nouveau, "installation", {"choix": "assis_lit"}, utilisateur)
    precedent = Bilan.objects.get(pk=precedent.pk)
    assert precedent.deglutition.donnees["installation"] == {"choix": "allonge"}
    assert precedent.statut == StatutBilan.FINALISE


def test_renouvellement_refuse_un_brouillon_ou_un_autre_patient(bilan, utilisateur, lieu,
                                                                 creer_patient, creer_acte):
    autre = creer_acte(creer_patient(lieu), type=TypeActe.BILAN_RENOUVELLEMENT)
    with pytest.raises(services.ErreurBilan):
        services.copier_pour_renouvellement(bilan, autre, utilisateur)  # brouillon


# --- Tâches ---------------------------------------------------------------------------------


def test_taches_rediger_puis_envoyer(acte, utilisateur, faux_pdf, cabinet):
    cle = services.cle_tache_rediger(acte.pk)
    tache = Tache.objects.get(cle=cle)
    assert tache.ouverte and tache.type == Tache.Type.CRBO
    assert tache.libelle.startswith("CRBO à rédiger")
    bilan = services.creer_pour_acte(acte, utilisateur)
    assert Tache.objects.get(cle=cle).ouverte  # pas encore rédigé
    bilan.indications = "Indication fictive"
    bilan.save()
    choisir_le_trouble(bilan, utilisateur)
    services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    assert Tache.objects.get(cle=cle).statut == Tache.Statut.FAITE
    envoyer = Tache.objects.get(cle=services.cle_tache_envoyer(bilan.pk))
    assert envoyer.ouverte and envoyer.libelle.startswith("CRBO à envoyer")
    services.rouvrir(bilan, "Motif fictif", utilisateur)
    assert Tache.objects.filter(cle=cle, statut=Tache.Statut.A_FAIRE).count() == 1
    assert Tache.objects.get(pk=envoyer.pk).statut == Tache.Statut.ANNULEE
    # Idempotent : réenregistrer l'acte ne crée aucun doublon.
    Acte.objects.get(pk=acte.pk).save()
    assert Tache.objects.filter(cle=cle, statut=Tache.Statut.A_FAIRE).count() == 1


def test_acte_annule_annule_la_tache(acte):
    from apps.actes.services import enregistrer_acte

    acte.realisation = "annule"
    enregistrer_acte(acte)
    assert Tache.objects.get(cle=services.cle_tache_rediger(acte.pk)).statut == \
        Tache.Statut.ANNULEE
    acte.realisation = "realise"
    enregistrer_acte(acte)
    assert Tache.objects.filter(cle=services.cle_tache_rediger(acte.pk),
                                statut=Tache.Statut.A_FAIRE).count() == 1


def test_aucune_suppression(bilan):
    with pytest.raises(ValidationError):
        bilan.delete()
    with pytest.raises(ValidationError):
        Bilan.objects.all().delete()
    with pytest.raises(ValidationError):
        BilanDeglutition.objects.get(bilan=bilan).delete()


def test_historique_patient_sans_contenu_clinique(bilan, remplir):
    from apps.referentiels.views import historique_patient

    remplir(bilan)
    elements = [e for e in historique_patient(bilan.acte.patient) if "/bilans/" in e[2]]
    assert elements == [(bilan.acte.date, "Bilan de déglutition — brouillon",
                         f"/bilans/{bilan.pk}/")]


def test_valeur_complete_couvre_tout():
    for rubrique in SCHEMA.rubriques_stockees:
        assert sch.valider_rubrique(rubrique, valeur_complete(rubrique)) == []


# --- Décision D84 : toux directe et toux secondaire, solides et liquides ------------------


def test_d84_toux_distinguees_dans_le_crbo(bilan, utilisateur):
    services.enregistrer_rubrique(bilan, "deglutition_solides", {
        "etat": "alteree", "choix": ["toux_directe"]}, utilisateur)
    services.enregistrer_rubrique(bilan, "deglutition_liquides", {
        "etat": "alteree", "choix": ["toux_directe", "toux_secondaire"]}, utilisateur)
    html = rendu.html_crbo(Bilan.objects.get(pk=bilan.pk))
    colonne = _difficultes(html, "deglutition_liquides")
    assert _retenus(colonne) == {"toux_directe", "toux_secondaire"}
    texte = _texte(colonne)
    # Retenue des deux côtés : sans précision ; d'un seul côté : précisé.
    assert "Toux directe" in texte and "Toux directe (" not in texte
    assert "Toux secondaire (liquides)" in texte
    assert "Toux : directe / secondaire" not in texte  # ancien choix non retenu : absent


def test_d84_ancien_choix_lisible_et_remplacable(bilan, utilisateur):
    """Un compte rendu en cours qui portait « Toux : directe / secondaire » le garde, avec
    son libellé d'origine ; l'orthophoniste le remplace (écran : test_ecrans.py)."""
    services.enregistrer_rubrique(bilan, "deglutition_liquides", {
        "etat": "alteree", "choix": ["toux"]}, utilisateur)
    html = rendu.html_crbo(Bilan.objects.get(pk=bilan.pk))
    assert "Toux : directe / secondaire (liquides)" in _texte(_difficultes(
        html, "deglutition_liquides"))
    services.enregistrer_rubrique(bilan, "deglutition_liquides", {
        "etat": "alteree", "choix": ["toux_secondaire"]}, utilisateur)
    html = rendu.html_crbo(Bilan.objects.get(pk=bilan.pk))
    assert "Toux : directe / secondaire" not in _texte(html)
    assert "Toux secondaire (liquides)" in _texte(html)


def test_d84_compte_rendu_finalise_inchange(bilan, utilisateur, faux_pdf):
    """Un compte rendu finalisé saisi en version 2 garde sa version et son ancien choix."""
    deglutition = bilan.deglutition
    deglutition.version_schema = 2
    deglutition.donnees = {"deglutition_liquides": {"etat": "alteree", "choix": ["toux"]}}
    deglutition.save()
    finalise = services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    assert finalise.deglutition.version_schema == 2
    html = rendu.html_crbo(finalise)
    assert 'data-version-schema="2"' in html
    assert "Toux : directe / secondaire" in _texte(html)
    assert "Toux directe" not in _texte(html)


# --- Décision D82 : en-tête pré-rempli avec ce que le logiciel sait déjà --------------------


def test_d82_indications_reprises_de_la_demande_a_defaut_d_ordonnance(acte, utilisateur):
    from apps.actes.models import Demande

    Demande.objects.create(patient=acte.patient, lieu=acte.patient.lieu_de_vie,
                           motif="Bilan de déglutition (motif fictif)", date=acte.date,
                           acte=acte)
    bilan = services.creer_pour_acte(acte, utilisateur)
    assert bilan.indications == "Bilan de déglutition (motif fictif)"
    assert bilan.destinataire_id == acte.prescripteur_id
    html = rendu.html_crbo(bilan)
    assert "Bilan initial" in _valeur(html, "type_bilan")
    assert "AMO 33,99" in _valeur(html, "cotation")


# --- Décision D104 : un seul trouble, dysphagie OU presbyphagie, cinq degrés ------------------


@pytest.mark.parametrize("nature, severite, attendu, absent", [
    ("dysphagie", "legere_a_moderee", "Dysphagie légère à modérée", "resbyphagie"),
    ("dysphagie", "moderee_a_severe", "Dysphagie modérée à sévère", "resbyphagie"),
])
def test_d104_le_compte_rendu_n_ecrit_que_le_trouble_retenu(bilan, utilisateur, nature,
                                                             severite, attendu, absent):
    services.enregistrer_rubrique(bilan, "nature_trouble", {"choix": nature}, utilisateur)
    services.enregistrer_rubrique(bilan, "severite_dysphagie", {"choix": severite},
                                  utilisateur)
    html = rendu.html_crbo(Bilan.objects.get(pk=bilan.pk))
    texte = re.sub(r"\s+", " ", _texte(html))
    assert attendu in texte
    assert absent not in texte  # jamais la mention de l'autre trouble
    # Ni les autres degrés.
    for libelle in ("Légère", "Modérée", "Sévère", "Légère à modérée", "Modérée à sévère"):
        assert f"{nature.capitalize()} {libelle.lower()}" == attendu or \
            f"{nature.capitalize()} {libelle.lower()}" not in texte.replace(attendu, "")


def test_d134_presbyphagie_sans_degre(bilan, utilisateur):
    """« La presbyphagie n'a pas d'échelle » : la choisir efface le degré déjà coché (le
    commentaire du diagnostic reste), un degré est ensuite refusé, et le compte rendu écrit
    « Presbyphagie » seule."""
    services.enregistrer_rubrique(bilan, "severite_dysphagie",
                                  {"choix": "moderee", "commentaire": "Commentaire fictif"},
                                  utilisateur)
    services.enregistrer_rubrique(bilan, "nature_trouble", {"choix": "presbyphagie"},
                                  utilisateur)
    donnees = BilanDeglutition.objects.get(bilan=bilan).donnees
    assert donnees["nature_trouble"] == {"choix": "presbyphagie"}
    assert donnees["severite_dysphagie"] == {"commentaire": "Commentaire fictif"}
    with pytest.raises(services.RubriqueInvalide) as erreur:
        services.enregistrer_rubrique(bilan, "severite_dysphagie", {"choix": "legere"},
                                      utilisateur)
    assert "presbyphagie n'a pas de degré" in str(erreur.value)
    html = rendu.html_crbo(Bilan.objects.get(pk=bilan.pk))
    trouble = re.search(r'<div class="trouble"[^>]*>(.*?)</div>', html, re.S).group(1)
    assert re.sub(r"<[^>]+>|\s", "", trouble) == "Presbyphagie"
    assert "ysphagie" not in _texte(trouble) and "Commentaire fictif" in _texte(html)
    assert services.manquants_entete(bilan) == []  # pas de degré à demander


def test_d134_trouble_exige_jamais_deduit(bilan_vide, utilisateur, faux_pdf):
    """Un degré coché sans trouble : rien n'est déduit, le compte rendu n'écrit aucun
    trouble et ne peut pas être finalisé (donc pas envoyé) ; une dysphagie sans degré non
    plus. La saisie, elle, est enregistrée."""
    bilan = bilan_vide
    services.enregistrer_rubrique(bilan, "severite_dysphagie", {"choix": "severe"},
                                  utilisateur)
    assert re.search(r'<div class="trouble"[^>]*hidden>', rendu.html_crbo(bilan))
    with pytest.raises(services.EnTeteIncomplete) as erreur:
        services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    assert erreur.value.manquants == [("nature_trouble", sch.MANQUE_TROUBLE)]
    assert "Trouble (dysphagie ou presbyphagie)" in str(erreur.value)
    services.enregistrer_rubrique(bilan, "severite_dysphagie", {"choix": None}, utilisateur)
    services.enregistrer_rubrique(bilan, "nature_trouble", {"choix": "dysphagie"}, utilisateur)
    assert services.manquants_entete(bilan) == [("severite_dysphagie", sch.MANQUE_SEVERITE)]
    with pytest.raises(services.EnTeteIncomplete):
        services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    assert faux_pdf.html == [] and Bilan.objects.get(pk=bilan.pk).statut == StatutBilan.BROUILLON
    services.enregistrer_rubrique(bilan, "severite_dysphagie", {"choix": "legere"}, utilisateur)
    finalise = services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    assert "Dysphagie légère" in re.sub(r"\s+", " ", _texte(faux_pdf.html[-1]))
    assert finalise.statut == StatutBilan.FINALISE


def test_d104_un_bilan_d_avant_se_lit_dysphagie(bilan, utilisateur, faux_pdf):
    deglutition = bilan.deglutition
    deglutition.version_schema = 3
    deglutition.donnees = {"severite_dysphagie": {"choix": "moderee"}}
    deglutition.save()
    finalise = services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    texte = re.sub(r"\s+", " ", _texte(rendu.html_crbo(finalise)))
    assert "Dysphagie modérée" in texte and "resbyphagie" not in texte


def test_d104_rien_d_ecrit_sans_diagnostic(bilan_vide):
    bilan = bilan_vide
    html = rendu.html_crbo(bilan)
    assert re.search(r'<div class="trouble"[^>]*hidden>', html)
    # Aucun trouble écrit (le libellé masqué « Sévérité de la dysphagie » sert aux tests).
    assert "Dysphagie" not in _texte(html) and "Presbyphagie" not in _texte(html)


# --- Structure du modèle (D50), document autonome mis en page en deux pages au plus (D133) ---


def test_d133_document_autonome_et_mis_en_page(bilan):
    """Le document imprimé ne charge rien : polices et script intégrés, aucun lien."""
    html = rendu.html_crbo(bilan)
    assert "<link" not in html and 'src="http' not in html and "url(http" not in html
    assert "<script src=" not in html and "crbo-mesure" in html
    assert 'class="page-crbo"' in html
    assert "size: A4" in html
    assert "{#" not in html and "#}" not in html  # aucun commentaire de gabarit imprimé


def test_d50_strategies_ecrivent_les_choix_retenus_a_la_suite(bilan, utilisateur):
    services.enregistrer_rubrique(bilan, "texture", {"choix": "texture_hachee"}, utilisateur)
    services.enregistrer_rubrique(bilan, "hydratation",
                                  {"choix": ["eau_gelifiee", "liquides_epaissis"]}, utilisateur)
    html = rendu.html_crbo(Bilan.objects.get(pk=bilan.pk))
    texte = re.sub(r"\s+", " ", _texte(html))
    assert "Texture : Texture hachée" in texte
    assert "Hydratation : Eau gélifiée, Tout liquide à épaissir" in texte
    assert "Eau plate" not in texte and "Texture mixée" not in texte
    # Une rubrique sans choix garde son libellé, comme dans le modèle (« Pain : »).
    assert "Pain : " in texte


def test_d50_ordre_et_disposition_du_modele(complet):
    """Blocs du modèle dans l'ordre ; tableau des observations (libellé puis cinq colonnes) ;
    motricité (Zone, Praxies évaluées, Perturbations) ; repas (SOLIDES / LIQUIDES) ;
    diagnostic puis stratégies ; mentions et signature côte à côte."""
    bilan, _ = complet
    html = rendu.html_crbo(bilan)
    blocs = re.findall(r'data-bloc="([a-z_]+)"', html)
    assert blocs[:9] == ["entete", "destinataire", "observations_generales",
                         "motricite_bucco_faciale", "commentaires_specifiques",
                         "observations_repas", "diagnostic", "strategies", "pied"]
    observations = html[html.index('class="grille observations"'):]
    assert observations.index("<colgroup>") < observations.index("</colgroup>")
    assert observations[:observations.index("</colgroup>")].count("<col ") == 6
    texte = _texte(html)
    assert texte.index("Zone") < texte.index("Praxies évaluées") < texte.index("Perturbations")
    assert texte.index("SOLIDES") < texte.index("LIQUIDES")
    # Conclusion et projet (données communes) sous le diagnostic, avant les stratégies.
    assert texte.index("Diagnostic Orthophonique") < texte.index("Conclusion fictive") \
        < texte.index("Stratégies d’adaptation")


def test_d133_tailles_et_dispositions_du_modele(complet):
    """Aux tailles du modèle : texte de 10 pt, marges de 5 mm ; une case par ligne pour les
    difficultés au repas, les défauts et les stratégies (plus de colonnes ni de « à la
    suite ») ; cadre de 5 cm des commentaires ; case grise à droite du diagnostic."""
    bilan, _ = complet
    html = rendu.html_crbo(bilan)
    assert "font-size: calc(10pt * var(--e))" in html
    assert "margin: 5mm 5mm 14mm 5mm" in html
    assert "column-count" not in html and "en-ligne" not in html
    assert "height: calc(50mm * var(--e))" in html
    assert 'class="cadre case-grise"' in html
    # Morceaux insécables : titres collés à ce qui suit, signature à ce qui précède.
    assert html.count('<h2 class="titre-bloc" data-insecable="titre">') == 4
    assert re.search(r'<tr class="pied"[^>]*data-insecable="suite"', html)
    assert html.count('<li data-insecable="">') == 12  # un défaut par ligne
