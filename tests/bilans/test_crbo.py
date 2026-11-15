"""Compte rendu de bilan (CRBO) : contenu, finalisation, révision, cotation, renouvellement
(brief §6.9, §12 lot 7 « le PDF reprend toutes les rubriques de l'annexe B ») — fictif.

Depuis la décision D50, le compte rendu reproduit la mise en page du modèle de
l'orthophoniste : chaque rubrique à choix liste TOUS ses choix, une case cochée devant
ceux retenus (repères ``data-rubrique``, ``data-choix``, ``data-retenu``)."""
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

from .conftest import valeur_complete
from apps.actes.reglages import regler_acces_direct

pytestmark = pytest.mark.django_db

SCHEMA = sch.schema()
REPAS = {r.code for r in SCHEMA.bloc_de("mastication").rubriques}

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
    "Diagnostic Orthophonique", "Sévérité de la dysphagie :",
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


def test_aucune_rubrique_omise_dans_un_bilan_vide(bilan):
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
    assert [c for c, _ in erreur.value.manquants] == ["indications"]
    bilan.refresh_from_db()
    assert bilan.statut == StatutBilan.BROUILLON and bilan.document_id is None
    assert faux_pdf.html == []


def test_finalisation_refusee_sans_naissance_ni_destinataire(lieu, creer_patient, creer_acte,
                                                             utilisateur, faux_pdf, cabinet):
    patient = creer_patient(lieu, naissance=False)
    bilan = services.creer_pour_acte(creer_acte(patient), utilisateur)
    with pytest.raises(services.EnTeteIncomplete) as erreur:
        services.finaliser(bilan, utilisateur, generer_pdf=faux_pdf)
    assert {c for c, _ in erreur.value.manquants} == {"naissance", "indications", "destinataire"}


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
                                           for k, v in valeurs.items()}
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
