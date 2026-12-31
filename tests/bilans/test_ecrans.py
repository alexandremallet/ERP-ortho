"""Écrans du lot 7 (brief §3, §6.9) : session exigée, sauvegarde à chaque choix relue après
rechargement, aucune URL de suppression, envoi avec aperçu et confirmation — fictif."""
import re

import pytest
from django.core.management import call_command
from django.urls import reverse

from apps.actes.models import Acte, TypeActe
from apps.bilans import services
from apps.bilans import urls as urls_bilans
from apps.bilans.models import Bilan, BilanDeglutition, StatutBilan
from apps.documents.models import CanalEnvoi, Envoi, StatutEnvoi
from apps.socle.models import Journal
from tests.socle.conftest import connecte, utilisateur  # noqa: F401  (fixtures de session)

from .conftest import DIAGNOSTIC_COMPLET, FauxPDF, choisir_le_trouble

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture(autouse=True)
def generateur(settings):
    faux = FauxPDF()
    settings.BILANS_GENERATEUR_PDF = faux
    return faux


@pytest.fixture
def brouillon(acte, utilisateur, cabinet):  # noqa: F811
    bilan = services.creer_pour_acte(acte, utilisateur)
    bilan.indications = "Indication fictive"
    bilan.save()
    return choisir_le_trouble(bilan, utilisateur)  # décision D134 : prêt à finaliser


def _coche(html: str, code: str, valeur: str) -> bool:
    bloc = html[html.index(f'id="rubrique-{code}"'):]
    bloc = bloc[:bloc.index("</form>")]
    return re.search(rf'<input type="(?:radio|checkbox)" name="choix" value="{valeur}" checked>',
                     bloc) is not None


def test_toutes_les_pages_exigent_une_session(client, brouillon):
    envoi = Envoi.objects.create(canal="email", adresse="x@exemple.invalid",
                                 objet_type="bilans.bilan", objet_id=brouillon.pk)
    pk, acte = brouillon.pk, brouillon.acte_id
    adresses = [
        ("get", reverse("bilans:liste")),
        ("get", reverse("bilans:parametres")),
        ("post", reverse("bilans:signature")),
        ("post", reverse("bilans:acte", args=[acte])),
        ("get", reverse("bilans:bilan", args=[pk])),
        ("post", reverse("bilans:rubrique", args=[pk, "installation"])),
        ("post", reverse("bilans:cotation", args=[pk])),
        ("post", reverse("bilans:date", args=[pk])),
        ("post", reverse("bilans:copier", args=[pk])),
        ("get", reverse("bilans:apercu", args=[pk])),
        ("post", reverse("bilans:finaliser", args=[pk])),
        ("post", reverse("bilans:rouvrir", args=[pk])),
        ("get", reverse("bilans:pdf", args=[pk])),
        ("get", reverse("bilans:pdf_revision", args=[pk, 1])),
        ("get", reverse("bilans:apercu_fiche", args=[pk])),
        ("post", reverse("bilans:generer_fiche", args=[pk])),
        ("get", reverse("bilans:pdf_fiche", args=[pk])),
        ("post", reverse("bilans:preparer_envoi", args=[pk])),
        ("get", reverse("bilans:envoi", args=[pk, envoi.pk])),
        ("post", reverse("bilans:confirmer_envoi", args=[pk, envoi.pk])),
        ("post", reverse("bilans:envoi_manuel", args=[pk, envoi.pk])),
        ("post", reverse("bilans:annuler_envoi", args=[pk, envoi.pk])),
        ("post", reverse("bilans:envoi_choix", args=[pk])),
        ("get", reverse("bilans:envoi_coordonnee", args=[pk])),
        ("post", reverse("bilans:envoi_coordonnee", args=[pk])),
        ("post", reverse("bilans:envoi_autre", args=[pk])),
        ("post", reverse("bilans:preparer_envois", args=[pk])),
        ("get", reverse("bilans:apercu_envois", args=[pk])),
        ("post", reverse("bilans:confirmer_envois", args=[pk])),
        ("get", reverse("bilans:assistant_dictee", args=[pk])),
        ("get", reverse("bilans:assistant_redaction", args=[pk])),
        ("post", reverse("bilans:assistant_remplir", args=[pk])),
        ("post", reverse("bilans:assistant_textes", args=[pk])),
        ("post", reverse("bilans:assistant_tout_accepter", args=[pk])),
        ("post", reverse("bilans:assistant_accepter", args=[pk, 1])),
        ("post", reverse("bilans:assistant_ignorer", args=[pk, 1])),
    ]
    # Une URL servie en GET et en POST compte une fois.
    assert len({url for _m, url in adresses}) == len(urls_bilans.urlpatterns)
    for methode, url in adresses:
        reponse = getattr(client, methode)(url)
        assert reponse.status_code == 302, url
        assert reponse["Location"].startswith(reverse("socle:connexion")), url
    assert BilanDeglutition.objects.get(bilan=brouillon).donnees == DIAGNOSTIC_COMPLET


def test_aucune_url_de_suppression():
    for motif in urls_bilans.urlpatterns:
        texte = f"{motif.pattern} {motif.name}".lower()
        for interdit in ("suppr", "delete", "effac", "retir"):
            assert interdit not in texte, texte


def test_pages_s_affichent(connecte, brouillon):  # noqa: F811
    for url in (reverse("bilans:liste"), reverse("bilans:parametres"),
                reverse("bilans:bilan", args=[brouillon.pk]),
                reverse("bilans:apercu", args=[brouillon.pk]),
                reverse("bilans:apercu_fiche", args=[brouillon.pk])):
        assert connecte.get(url).status_code == 200, url


def test_liste_des_bilans_a_rediger_et_creation(connecte, acte, cabinet):  # noqa: F811
    page = connecte.get(reverse("bilans:liste")).content.decode()
    assert acte.patient.reference in page and "Rédiger le compte rendu" in page
    # GET ne crée rien (page de démarrage), POST crée le brouillon.
    assert connecte.get(reverse("bilans:acte", args=[acte.pk])).status_code == 200
    assert not Bilan.objects.exists()
    reponse = connecte.post(reverse("bilans:acte", args=[acte.pk]))
    bilan = Bilan.objects.get(acte=acte)
    assert reponse["Location"] == reverse("bilans:bilan", args=[bilan.pk])
    assert connecte.get(reverse("bilans:acte", args=[acte.pk]))["Location"] == \
        reverse("bilans:bilan", args=[bilan.pk])


def test_formulaire_dans_l_ordre_de_l_annexe_b(connecte, brouillon):  # noqa: F811
    html = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    positions = [html.index(f'id="rubrique-{r.code}"')
                 for r in brouillon.deglutition.schema.rubriques_stockees]
    assert positions == sorted(positions)
    assert 'class="bouton-choix' in html
    assert ">Modifier<" not in html  # pas de bouton « modifier » : édition en ligne


def test_choix_enregistre_et_relu_apres_rechargement(connecte, brouillon):  # noqa: F811
    traces = Journal.objects.filter(action="bilan_rubrique", objet_id=brouillon.pk).count()
    url = reverse("bilans:rubrique", args=[brouillon.pk, "posture"])
    reponse = connecte.post(url, {"choix": ["penchee", "voutee"], "commentaire": "Note fictive"},
                            **HX)
    assert reponse.status_code == 200
    assert "Enregistré ✓" in reponse.content.decode()
    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    assert _coche(page, "posture", "penchee") and _coche(page, "posture", "voutee")
    assert not _coche(page, "posture", "droite")
    assert "Note fictive" in page
    # Choix unique, puis retour à « non renseigné ».
    url = reverse("bilans:rubrique", args=[brouillon.pk, "installation"])
    connecte.post(url, {"choix": "assis_lit", "commentaire": ""}, **HX)
    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    assert _coche(page, "installation", "assis_lit")
    connecte.post(url, {"choix": "", "commentaire": ""}, **HX)
    assert "installation" not in BilanDeglutition.objects.get(bilan=brouillon).donnees
    assert Journal.objects.filter(action="bilan_rubrique",
                                  objet_id=brouillon.pk).count() == traces + 3


def test_choix_hors_liste_refuse_en_422(connecte, brouillon):  # noqa: F811
    url = reverse("bilans:rubrique", args=[brouillon.pk, "installation"])
    reponse = connecte.post(url, {"choix": "debout"}, **HX)
    assert reponse.status_code == 422
    assert "Non enregistré" in reponse.content.decode()
    assert BilanDeglutition.objects.get(bilan=brouillon).donnees == DIAGNOSTIC_COMPLET
    assert connecte.post(reverse("bilans:rubrique", args=[brouillon.pk, "inconnue"]),
                         {}, **HX).status_code == 404
    assert connecte.post(reverse("bilans:rubrique", args=[brouillon.pk, "patient"]),
                         {}, **HX).status_code == 404


def test_precisions_et_autre(connecte, brouillon):  # noqa: F811
    url = reverse("bilans:rubrique", args=[brouillon.pk, "defauts_retenus"])
    reponse = connecte.post(url, {"choix": ["mastication"]}, **HX)
    assert 'name="precision-mastication"' in reponse.content.decode()
    connecte.post(url, {"choix": ["mastication"], "precision-mastication": "Lente (fictif)"}, **HX)
    url = reverse("bilans:rubrique", args=[brouillon.pk, "mastication"])
    connecte.post(url, {"etat": "alteree", "choix": ["ralentie"], "autre": "Autre fictif"}, **HX)
    donnees = BilanDeglutition.objects.get(bilan=brouillon).donnees
    assert donnees["defauts_retenus"] == {"choix": ["mastication"],
                                          "precisions": {"mastication": "Lente (fictif)"}}
    assert donnees["mastication"] == {"etat": "alteree", "choix": ["ralentie"],
                                      "autre": "Autre fictif"}


def test_cotation_depuis_l_ecran(connecte, brouillon):  # noqa: F811
    acte = Acte.objects.get(pk=brouillon.acte_id)
    reponse = connecte.post(reverse("bilans:cotation", args=[brouillon.pk]),
                            {"type": TypeActe.BILAN_RENOUVELLEMENT,
                             "nomenclature": acte.nomenclature_id}, **HX)
    assert reponse.status_code == 200 and "AMO 23,79" in reponse.content.decode()
    assert Acte.objects.get(pk=acte.pk).type == TypeActe.BILAN_RENOUVELLEMENT


def test_cotation_acte_fige_en_409(connecte, brouillon, horloge):  # noqa: F811
    Acte.objects.filter(pk=brouillon.acte_id).update(fige_le=horloge())
    reponse = connecte.post(reverse("bilans:cotation", args=[brouillon.pk]),
                            {"type": TypeActe.BILAN_RENOUVELLEMENT}, **HX)
    assert reponse.status_code == 409
    assert Acte.objects.get(pk=brouillon.acte_id).type == TypeActe.BILAN_INITIAL


def test_finalisation_exige_la_confirmation(connecte, brouillon, generateur):  # noqa: F811
    url = reverse("bilans:finaliser", args=[brouillon.pk])
    connecte.post(url, {})
    assert Bilan.objects.get(pk=brouillon.pk).statut == StatutBilan.BROUILLON
    connecte.post(url, {"confirmation": "oui"})
    bilan = Bilan.objects.get(pk=brouillon.pk)
    assert bilan.statut == StatutBilan.FINALISE and generateur.html
    # Figé : la rubrique répond 409 et rien ne change.
    reponse = connecte.post(reverse("bilans:rubrique", args=[bilan.pk, "installation"]),
                            {"choix": "allonge"}, **HX)
    assert reponse.status_code == 409
    page = connecte.get(reverse("bilans:bilan", args=[bilan.pk])).content.decode()
    assert "Compte rendu finalisé" in page and "Rouvrir pour correction" in page
    pdf = connecte.get(reverse("bilans:pdf", args=[bilan.pk]))
    assert pdf.status_code == 200 and pdf["Content-Type"] == "application/pdf"


def test_pdf_altere_non_servi(connecte, brouillon, utilisateur, generateur):  # noqa: F811
    bilan = services.finaliser(brouillon, utilisateur, generer_pdf=generateur)
    bilan.document.chemin_absolu.write_bytes(b"%PDF-1.4 modifie")
    reponse = connecte.get(reverse("bilans:pdf", args=[bilan.pk]))
    assert reponse.status_code == 409
    assert Journal.objects.filter(action="pdf_altere", objet_id=bilan.pk).exists()


def test_rouvrir_depuis_l_ecran(connecte, brouillon, utilisateur, generateur):  # noqa: F811
    services.finaliser(brouillon, utilisateur, generer_pdf=generateur)
    url = reverse("bilans:rouvrir", args=[brouillon.pk])
    connecte.post(url, {"motif": "Motif fictif"})  # sans confirmation
    assert Bilan.objects.get(pk=brouillon.pk).statut == StatutBilan.FINALISE
    connecte.post(url, {"motif": "Motif fictif", "confirmation": "oui"})
    assert Bilan.objects.get(pk=brouillon.pk).statut == StatutBilan.BROUILLON
    assert connecte.get(reverse("bilans:pdf_revision", args=[brouillon.pk, 1])).status_code == 200


def _case(page: str, canal: str) -> str:
    """Le morceau du bloc « Envoyer le compte rendu » propre à un moyen (première ligne)."""
    bloc = page[page.index('id="envoi"'):]
    debut = bloc.index(f'data-canal="{canal}"')
    fin = bloc.find('data-canal="', debut + 12)
    return bloc[debut:fin if fin != -1 else len(bloc)]


def test_envoi_par_l_ecran(connecte, brouillon, utilisateur, generateur):  # noqa: F811
    """Décisions D23 et D83 : sous le bilan, une case par moyen dans l'ordre de la fiche du
    médecin (par défaut e-mail, Apicrypt, MSSanté, courrier), le premier coché ; un seul
    aperçu de tous les envois cochés puis « Confirmer et envoyer »."""
    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    assert "Envoyer le compte rendu" in page and "Finalisez le compte rendu" in page
    bilan = services.finaliser(brouillon, utilisateur, generer_pdf=generateur)
    page = connecte.get(reverse("bilans:bilan", args=[bilan.pk])).content.decode()
    bloc = page[page.index('id="envoi"'):]
    ordre = [bloc.index(f'data-canal="{c}"') for c in ("email", "apicrypt", "mssante",
                                                       "courrier_simple")]
    assert ordre == sorted(ordre)
    assert 'value="1" checked' in _case(page, "email")
    for canal in ("apicrypt", "mssante", "courrier_simple"):
        assert 'value="1" checked' not in _case(page, canal), canal
    assert "non sécurisé" not in page and "email_non_securise" not in page
    assert not Envoi.objects.exists()  # les cases ne font que choisir
    reponse = connecte.post(reverse("bilans:preparer_envois", args=[bilan.pk]))
    assert reponse["Location"] == reverse("bilans:apercu_envois", args=[bilan.pk])
    envoi = Envoi.objects.get()
    assert envoi.canal == "email" and envoi.destinataire_id == bilan.destinataire_id
    assert envoi.statut == StatutEnvoi.A_CONFIRMER  # aperçu seulement : rien n'est parti
    apercu = connecte.get(reverse("bilans:apercu_envois", args=[bilan.pk])).content.decode()
    assert "Confirmer et envoyer" in apercu and "non sécurisé" not in apercu
    assert bilan.acte.patient.reference in apercu  # l'objet nomme le patient
    assert envoi.adresse in apercu and envoi.corps.splitlines()[0] in apercu
    connecte.post(reverse("bilans:confirmer_envois", args=[bilan.pk]), {"envoi": [envoi.pk]})
    assert Envoi.objects.get(pk=envoi.pk).statut == StatutEnvoi.ENVOYE
    assert Bilan.objects.get(pk=bilan.pk).statut == StatutBilan.ENVOYE
    page = connecte.get(reverse("bilans:bilan", args=[bilan.pk])).content.decode()
    assert f'data-envoi="{envoi.pk}"' in page and "non sécurisé" not in page


def test_envoi_apicrypt_par_l_ecran(connecte, brouillon, utilisateur, generateur):  # noqa: F811
    bilan = services.finaliser(brouillon, utilisateur, generer_pdf=generateur)
    connecte.post(reverse("bilans:preparer_envoi", args=[bilan.pk]),
                  {"canal": CanalEnvoi.APICRYPT, "destinataire": bilan.destinataire_id})
    envoi = Envoi.objects.get()
    assert Envoi.objects.get().statut == StatutEnvoi.A_CONFIRMER  # aperçu seulement
    connecte.post(reverse("bilans:confirmer_envoi", args=[bilan.pk, envoi.pk]))
    assert Envoi.objects.get().statut == StatutEnvoi.ENVOYE


def test_fiche_depuis_l_ecran(connecte, brouillon, generateur):  # noqa: F811
    connecte.post(reverse("bilans:generer_fiche", args=[brouillon.pk]))
    deglutition = BilanDeglutition.objects.get(bilan=brouillon)
    assert deglutition.document_fiche_id is not None
    assert connecte.get(reverse("bilans:pdf_fiche", args=[brouillon.pk])).status_code == 200


def test_partir_du_bilan_precedent(connecte, brouillon, utilisateur, generateur, patient,  # noqa: F811
                                   creer_acte, medecin):
    from datetime import date

    services.enregistrer_rubrique(brouillon, "installation", {"choix": "allonge"}, utilisateur)
    services.finaliser(brouillon, utilisateur, generer_pdf=generateur)
    acte2 = creer_acte(patient, date=date(2026, 9, 1), type=TypeActe.BILAN_RENOUVELLEMENT,
                       prescripteur=medecin)
    nouveau = services.creer_pour_acte(acte2, utilisateur)
    page = connecte.get(reverse("bilans:bilan", args=[nouveau.pk])).content.decode()
    assert "Partir du bilan du 01/03/2026" in page
    connecte.post(reverse("bilans:copier", args=[nouveau.pk]), {"precedent": brouillon.pk})
    nouveau = Bilan.objects.get(pk=nouveau.pk)
    assert nouveau.precedent_id == brouillon.pk
    assert nouveau.deglutition.donnees == {**DIAGNOSTIC_COMPLET,
                                           "installation": {"choix": "allonge"}}


def test_historique_dans_la_fiche_patient(connecte, brouillon):  # noqa: F811
    from django.urls import NoReverseMatch

    try:
        url = reverse("referentiels:patient", args=[brouillon.acte.patient_id])
    except NoReverseMatch:
        pytest.skip("fiche patient indisponible")
    page = connecte.get(url).content.decode()
    assert reverse("bilans:bilan", args=[brouillon.pk]) in page
    assert "Bilan de déglutition — brouillon" in page


def test_migrations_a_jour():
    call_command("makemigrations", "bilans", "--check", "--dry-run", verbosity=0)


# --- Décision D50 : mise en page du modèle -----------------------------------------------


def test_d50_polices_du_modele_integrees_et_autorisees_dans_l_apercu(connecte, brouillon,  # noqa: F811
                                                                     settings, tmp_path):
    """Seules les polices sont lues dans le modèle (ici un modèle FICTIF, police factice) ;
    l'aperçu les autorise (font-src data:), le reste de la politique est inchangé."""
    import zipfile

    from apps.bilans import rendu

    modele = tmp_path / "modele-fictif.docx"
    with zipfile.ZipFile(modele, "w") as archive:
        archive.writestr("word/fonts/Comfortaa-regular.ttf", b"\x00\x01\x00\x00police-factice")
        archive.writestr("word/document.xml", "<w:document>texte fictif</w:document>")
    settings.BILANS_MODELE_CRBO = modele
    rendu._polices.cache_clear()
    reponse = connecte.get(reverse("bilans:apercu", args=[brouillon.pk]))
    page = reponse.content.decode()
    assert "@font-face" in page and "data:font/ttf;base64," in page
    assert "texte fictif" not in page
    politique = reponse["Content-Security-Policy"]
    assert "font-src 'self' data:" in politique and "script-src" in politique
    # Modèle absent : aucune police intégrée, le compte rendu se rend quand même.
    settings.BILANS_MODELE_CRBO = tmp_path / "absent.docx"
    assert "@font-face" not in connecte.get(
        reverse("bilans:apercu", args=[brouillon.pk])).content.decode()


def test_d50_formulaire_avec_praxies_et_phrase_du_modele(connecte, brouillon):  # noqa: F811
    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    assert "Praxies évaluées" in page and "/papapa/" in page
    assert "Si accord médical, je propose les adaptations suivantes" in page
    assert "Informations &amp; Contexte" in page
    assert page.index('id="rubrique-installation"') < page.index('id="rubrique-motricite_levres"') \
        < page.index('id="rubrique-mastication"') < page.index('id="rubrique-texture"')


# --- Décision D84 : l'ancien choix de toux reste lisible et se remplace ---------------------


def test_d84_ancien_choix_de_toux_a_l_ecran(connecte, brouillon, utilisateur):  # noqa: F811
    services.enregistrer_rubrique(brouillon, "deglutition_liquides", {
        "etat": "alteree", "choix": ["toux"]}, utilisateur)
    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    assert _coche(page, "deglutition_liquides", "toux")
    morceau = page[page.index('id="rubrique-deglutition_liquides"'):]
    morceau = morceau[:morceau.index("</form>")]
    assert "Toux : directe / secondaire" in morceau and "ancien choix" in morceau
    for code in ("toux_directe", "toux_secondaire"):
        assert f'value="{code}"' in morceau
    autre = page[page.index('id="rubrique-deglutition_solides"'):]
    assert 'value="toux"' not in autre[:autre.index("</form>")]  # non retenu : masqué
    # Remplacé à l'écran : directe et secondaire cochées, l'ancien choix disparaît.
    url = reverse("bilans:rubrique", args=[brouillon.pk, "deglutition_liquides"])
    reponse = connecte.post(url, {"etat": "alteree",
                                  "choix": ["toux_directe", "toux_secondaire"]}, **HX)
    assert reponse.status_code == 200 and 'value="toux"' not in reponse.content.decode()
    assert BilanDeglutition.objects.get(bilan=brouillon).donnees["deglutition_liquides"] == {
        "etat": "alteree", "choix": ["toux_directe", "toux_secondaire"]}


# --- Décision D82 : en-tête pré-rempli et modifiable sur place ------------------------------


def test_d82_entete_pre_rempli_et_modifiable(connecte, brouillon):  # noqa: F811
    from apps.socle.edition import url_edition

    patient = brouillon.acte.patient
    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    entete = page[page.index('id="bloc-entete"'):page.index('id="bloc-observations_generales"')]
    for champ in ("nom", "prenom", "date_naissance"):
        assert url_edition(patient, champ) in entete, champ
    for champ in ("titre", "indications", "destinataire"):
        assert url_edition(brouillon, champ) in entete, champ
    assert reverse("bilans:cotation", args=[brouillon.pk]) in entete
    assert "Indication fictive" in entete and patient.nom in entete
    # Décision D116 : la date du bilan (celle de l'acte) se change dans l'en-tête.
    assert f'name="date" value="{brouillon.acte.date:%Y-%m-%d}"' in entete
    assert reverse("bilans:date", args=[brouillon.pk]) in entete
    assert "{#" not in page and "#}" not in page  # aucun commentaire de gabarit affiché
    # Modifiée sur place : la fiche du patient suit.
    reponse = connecte.post(url_edition(patient, "date_naissance"),
                            {"date_naissance": "1941-02-03"}, **HX)
    assert reponse.status_code == 200
    patient.refresh_from_db()
    assert f"{patient.date_naissance:%Y-%m-%d}" == "1941-02-03"


# --- Décision D104 : dysphagie ou presbyphagie, puis cinq degrés ------------------------------


def _rubrique(page: str, code: str) -> str:
    morceau = page[page.index(f'id="rubrique-{code}"'):]
    return morceau[:morceau.index("</form>")]


def test_d104_deux_gros_boutons_puis_cinq_degres(connecte, brouillon):  # noqa: F811
    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    nature = _rubrique(page, "nature_trouble")
    assert ">Dysphagie<" in nature and ">Presbyphagie<" in nature
    assert nature.count('type="radio" name="choix"') == 3  # les deux troubles et « Non renseigné »
    assert 'name="commentaire"' not in nature  # pas de commentaire sur le choix du trouble
    severite = _rubrique(page, "severite_dysphagie")
    for libelle in ("Légère", "Légère à modérée", "Modérée", "Modérée à sévère", "Sévère"):
        assert f">{libelle}<" in severite
    assert page.index('id="rubrique-nature_trouble"') < page.index(
        'id="rubrique-severite_dysphagie"') < page.index('id="rubrique-defauts_retenus"')


def test_d104_choix_du_trouble_enregistre_et_relu(connecte, brouillon):  # noqa: F811
    for code, valeur in (("nature_trouble", "dysphagie"),
                         ("severite_dysphagie", "legere_a_moderee")):
        reponse = connecte.post(reverse("bilans:rubrique", args=[brouillon.pk, code]),
                                {"choix": valeur}, **HX)
        assert reponse.status_code == 200, code
    donnees = BilanDeglutition.objects.get(bilan=brouillon).donnees
    assert donnees["nature_trouble"] == {"choix": "dysphagie"}
    assert donnees["severite_dysphagie"] == {"choix": "legere_a_moderee"}
    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    assert _coche(page, "nature_trouble", "dysphagie")
    assert _coche(page, "severite_dysphagie", "legere_a_moderee")
    # Un seul des deux troubles : choisir l'autre remplace le premier.
    connecte.post(reverse("bilans:rubrique", args=[brouillon.pk, "nature_trouble"]),
                  {"choix": "presbyphagie"}, **HX)
    assert BilanDeglutition.objects.get(bilan=brouillon).donnees["nature_trouble"] == {
        "choix": "presbyphagie"}


# --- Décision D134 : trouble exigé, presbyphagie sans degré ----------------------------------


def test_d134_presbyphagie_retire_les_degres_a_l_ecran(connecte, brouillon):  # noqa: F811
    """Choisir « Presbyphagie » efface le degré coché et retire les cinq degrés de l'écran
    (la sévérité est renvoyée avec le trouble) ; le commentaire du diagnostic reste.
    Revenir à « Dysphagie » les propose de nouveau, et demande d'en cocher un."""
    url = reverse("bilans:rubrique", args=[brouillon.pk, "nature_trouble"])
    reponse = connecte.post(url, {"choix": "presbyphagie"}, **HX).content.decode()
    assert BilanDeglutition.objects.get(bilan=brouillon).donnees == {
        "nature_trouble": {"choix": "presbyphagie"}}
    severite = _rubrique(reponse, "severite_dysphagie")
    assert 'hx-swap-oob="true"' in severite
    assert 'name="choix"' not in severite and ">Légère<" not in severite
    assert "Presbyphagie : pas de degré à choisir." in severite
    assert 'name="commentaire"' in severite
    assert "diagnostic-a-cocher" not in reponse  # rien ne manque
    # Un degré envoyé quand même : refusé, en clair.
    refus = connecte.post(reverse("bilans:rubrique", args=[brouillon.pk, "severite_dysphagie"]),
                          {"choix": "severe"}, **HX)
    assert refus.status_code == 422
    assert "La presbyphagie n&#x27;a pas de degré" in refus.content.decode()
    # Retour à la dysphagie : les cinq degrés reviennent, il faut en cocher un.
    reponse = connecte.post(url, {"choix": "dysphagie"}, **HX).content.decode()
    severite = _rubrique(reponse, "severite_dysphagie")
    assert severite.count('name="choix"') == 6  # cinq degrés et « Non renseigné »
    assert "diagnostic-a-cocher" in severite and "sévérité de la dysphagie" in severite


def test_d134_trouble_exige_pour_finaliser_et_envoyer(connecte, acte, utilisateur, cabinet,  # noqa: F811
                                                      generateur):
    """Sans trouble coché : le diagnostic le signale, « Finaliser » est grisé et dit quoi
    cocher, la finalisation (donc l'envoi) est refusée en clair. La saisie reste libre."""
    bilan = services.creer_pour_acte(acte, utilisateur)
    bilan.indications = "Indication fictive"
    bilan.save()
    url_bilan = reverse("bilans:bilan", args=[bilan.pk])
    page = connecte.get(url_bilan).content.decode()
    nature = _rubrique(page, "nature_trouble")
    assert "diagnostic-a-cocher" in nature and "« Dysphagie » ou « Presbyphagie »" in nature
    finaliser = page[page.index('id="finaliser"'):]
    assert "Trouble (dysphagie ou presbyphagie)" in finaliser
    assert re.search(r'<button type="submit"[^>]*disabled>Finaliser', finaliser)
    # La section « Finaliser » se met à jour après un choix dans le diagnostic.
    assert "htmx:afterRequest from:#bloc-diagnostic" in page
    # Saisie libre : un degré seul s'enregistre, sans rien déduire.
    reponse = connecte.post(reverse("bilans:rubrique", args=[bilan.pk, "severite_dysphagie"]),
                            {"choix": "moderee"}, **HX)
    assert reponse.status_code == 200
    reponse = connecte.post(reverse("bilans:finaliser", args=[bilan.pk]),
                            {"confirmation": "oui"}, follow=True)
    assert "Trouble (dysphagie ou presbyphagie)" in reponse.content.decode()
    assert Bilan.objects.get(pk=bilan.pk).statut == StatutBilan.BROUILLON
    with pytest.raises(services.EnvoiImpossible):
        services.preparer_envoi(bilan, "email")
    # Trouble choisi : tout se débloque.
    connecte.post(reverse("bilans:rubrique", args=[bilan.pk, "nature_trouble"]),
                  {"choix": "dysphagie"}, **HX)
    page = connecte.get(url_bilan).content.decode()
    assert "diagnostic-a-cocher" not in page
    connecte.post(reverse("bilans:finaliser", args=[bilan.pk]), {"confirmation": "oui"})
    assert Bilan.objects.get(pk=bilan.pk).statut == StatutBilan.FINALISE


# --- Décision D133 : alerte quand le compte rendu dépasse deux pages ---------------------------


def test_d133_alerte_et_cadre_de_mesure_sur_le_brouillon(connecte, brouillon, utilisateur,  # noqa: F811
                                                         generateur):
    from apps.bilans import rendu

    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    alerte = re.search(r'<p[^>]*id="alerte-deux-pages"[^>]*>([^<]*)</p>', page)
    assert alerte and " hidden" in alerte.group(0)  # cachée tant que la mesure n'a rien dit
    assert alerte.group(1) == rendu.MESSAGE_DEPASSEMENT
    assert "dépasse deux pages" in alerte.group(1)
    assert 'id="mesure-crbo"' in page and "bilans/crbo_deux_pages.js" in page
    assert "crbo_une_page" not in page
    apercu = connecte.get(reverse("bilans:apercu", args=[brouillon.pk])).content.decode()
    assert 'id="alerte-depassement"' in apercu and "/static/bilans/crbo_deux_pages.js" in apercu
    # Compte rendu finalisé : plus de mesure (le PDF est figé).
    services.finaliser(brouillon, utilisateur, generer_pdf=generateur)
    page = connecte.get(reverse("bilans:bilan", args=[brouillon.pk])).content.decode()
    assert 'id="mesure-crbo"' not in page
