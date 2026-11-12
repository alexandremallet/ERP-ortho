"""Compte rendu de bilan (CRBO) : contenu, finalisation, révision, cotation, renouvellement
(brief §6.9, §12 lot 7 « le PDF reprend toutes les rubriques de l'annexe B ») — fictif."""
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

pytestmark = pytest.mark.django_db

SCHEMA = sch.schema(1)


def _dd(html: str, code: str) -> str:
    """Contenu de la valeur d'une rubrique dans le CRBO (dd du corps, td de l'en-tête,
    div du pied)."""
    for motif in (rf'<dd data-valeur="{code}">(.*?)</dd>',
                  rf'<tr data-rubrique="{code}">\s*<th>.*?</th>\s*<td>(.*?)</td>',
                  rf'data-rubrique="{code}">(.*?)</div>'):
        trouve = re.search(motif, html, re.S)
        if trouve:
            return html_mod.unescape(trouve.group(1))
    raise AssertionError(f"rubrique {code} absente du CRBO")


def _libelles_attendus(rubrique, valeur) -> list[str]:
    if rubrique.type == sch.TEXTE:
        return [valeur]
    attendus = [rubrique.libelle_choix(c) for c in sch.choix_retenus(rubrique, valeur)]
    if valeur.get("etat"):
        attendus.append(rubrique.libelle_etat(valeur["etat"]))
    for cle in ("autre", "commentaire"):
        if valeur.get(cle):
            attendus.append(valeur[cle])
    attendus += list((valeur.get("precisions") or {}).values())
    return attendus


@pytest.mark.parametrize("rubrique", SCHEMA.rubriques, ids=lambda r: r.code)
def test_critere_lot7_chaque_rubrique_du_schema_dans_le_crbo(rubrique, bilan, remplir):
    """Test généré depuis le schéma : libellé ET valeur choisie de chaque rubrique."""
    bilan.observations_generales = "Observations générales fictives"
    bilan.conclusion = "Conclusion fictive"
    bilan.projet_therapeutique = "Projet thérapeutique fictif"
    bilan.copie_equipe_soignante = True
    bilan.save()
    valeurs = remplir(bilan)
    html = rendu.html_crbo(bilan)
    assert html_mod.escape(rubrique.libelle) in html
    contenu = _dd(html, rubrique.code)
    assert rendu.NON_RENSEIGNE not in contenu, rubrique.code
    if rubrique.stockee:
        for attendu in _libelles_attendus(rubrique, valeurs[rubrique.code]):
            assert attendu in contenu, (rubrique.code, attendu)


def test_valeurs_communes_dans_le_crbo(bilan, medecin, cabinet):
    bilan.conclusion = "Conclusion fictive"
    bilan.save()
    html = html_mod.unescape(rendu.html_crbo(bilan))
    patient = bilan.acte.patient
    assert patient.reference in _dd(html, "patient")
    assert f"{patient.date_naissance:%d/%m/%Y}" in _dd(html, "naissance")
    assert "Bilan initial" in _dd(html, "type_bilan")
    assert "01/03/2026" in _dd(html, "date_bilan")
    assert "AMO 33,99" in _dd(html, "cotation")
    assert medecin.nom.upper() in _dd(html, "destinataire")
    assert "Conclusion fictive" in _dd(html, "conclusion")
    assert cabinet.mention_confidentialite in _dd(html, "confidentialite")
    assert cabinet.signature_comptes_rendus in _dd(html, "signature")
    assert sch.TITRE_DEGLUTITION in html
    assert "http://" not in html and "https://" not in html


def test_aucune_rubrique_omise_dans_un_bilan_vide(bilan):
    html = rendu.html_crbo(bilan)
    for rubrique in SCHEMA.rubriques:
        assert _dd(html, rubrique.code) is not None
        if rubrique.stockee or rubrique.code in ("observations_generales", "conclusion",
                                                 "projet_therapeutique"):
            assert rendu.NON_RENSEIGNE in _dd(html, rubrique.code), rubrique.code
    assert html.index('data-rubrique="installation"') < html.index('data-rubrique="motricite_levres"') \
        < html.index('data-rubrique="mastication"') < html.index('data-rubrique="texture"') \
        < html.index('data-rubrique="conclusion"') < html.index('data-rubrique="signature"')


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
    # Accès direct : le compte rendu va au médecin traitant.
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
