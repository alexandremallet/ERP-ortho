"""Écrans du lot 7 « CRBO et fiche de guidance » (brief §3, §6.9, §10).

- Liste : bilans à rédiger (actes de bilan sans compte rendu), brouillons, finalisés à
  envoyer, envoyés.
- Fiche d'un bilan : formulaire structuré bloc par bloc dans l'ordre de l'annexe B ;
  chaque rubrique à choix est un groupe de boutons tactiles enregistré à chaque choix
  (HTMX, confirmation visuelle) ; les données communes s'éditent en ligne par le socle
  (sauvegarde à la perte de focus). Aucun bouton « modifier ».
- Finalisation avec confirmation explicite, réouverture motivée, envoi avec aperçu et
  confirmation, dans l'ordre de contact du médecin (décision D23), fiche-patient.
- PDF servis après contrôle de présence et d'empreinte.

Aucune vue de suppression. Journaux techniques : identifiants seulement.
"""
import hashlib
import logging

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import NoReverseMatch, reverse
from django.utils.http import content_disposition_header
from django.utils.safestring import mark_safe
from django.utils.module_loading import import_string
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_GET, require_POST

from apps.actes.models import Acte, Nomenclature, Realisation, TypeActe, TypeNomenclature
from apps.documents import envois as service_envois
from apps.documents.models import CanalEnvoi, Envoi, StatutEnvoi
from apps.documents.pdf import ErreurPDF
from apps.documents.stockage import DocumentAltere, ouvrir
from apps.referentiels.models import Contact
from apps.socle.journal import tracer
from apps.socle.models import ParametresCabinet
from connecteurs.base import ConnecteurReelIndisponible

from . import rendu
from . import schema as sch
from . import services
from . import signature as signature_mod
from .models import Bilan, ParametresBilans, StatutBilan

logger = logging.getLogger("ortho.bilans")

LIBELLE_FINALISER = ("Je confirme : le compte rendu est complet. Une fois finalisé, il est "
                     "figé ; une correction passera par une nouvelle révision.")
ENVOYES_AFFICHES = 50
AIDE_NOTES = ("Tapez, ou dictez avec les touches Windows + H. Écrivez comme vous parlez : "
              "« assise au fauteuil, vigilance normale, toux aux liquides, je propose eau "
              "gélifiée et texture hachée ». Ces notes ne sont jamais imprimées ni envoyées.")


def generateur_pdf():
    """Générateur des PDF produits depuis les écrans.

    Réglage ``BILANS_GENERATEUR_PDF`` (appelable ou chemin pointé, pour les tests et les
    démonstrations) ; à défaut, None : les services prennent Edge sans interface.
    """
    valeur = getattr(settings, "BILANS_GENERATEUR_PDF", None)
    if isinstance(valeur, str):
        return import_string(valeur)
    return valeur


def _url_ou_vide(nom: str, *args) -> str:
    try:
        return reverse(nom, args=args)
    except NoReverseMatch:
        return ""


def _fragment(request, gabarit: str, contexte: dict, status: int = 200) -> HttpResponse:
    return HttpResponse(render_to_string(gabarit, {"c": contexte}, request=request),
                        status=status)


def _url_bilan(bilan, ancre: str = "") -> str:
    return reverse("bilans:bilan", args=[bilan.pk]) + (f"#{ancre}" if ancre else "")


# --- Liste ---------------------------------------------------------------------------------


@require_GET
def liste(request):
    base = Bilan.objects.select_related("acte__patient", "acte__visite__lieu", "destinataire")
    a_rediger = (Acte.objects.filter(type__in=services.TYPES_ACTE_BILAN,
                                     realisation=Realisation.REALISE, bilan__isnull=True)
                 .select_related("patient", "visite__lieu", "nomenclature")
                 .order_by("-date", "-pk"))
    return render(request, "bilans/liste.html", {
        "a_rediger": a_rediger,
        "brouillons": base.filter(statut=StatutBilan.BROUILLON).order_by("-acte__date", "-pk"),
        "a_envoyer": base.filter(statut=StatutBilan.FINALISE).order_by("-acte__date", "-pk"),
        "envoyes": base.filter(statut=StatutBilan.ENVOYE)
        .order_by("-acte__date", "-pk")[:ENVOYES_AFFICHES],
        "onglet": "liste",
    })


@require_GET
def parametres(request):
    parametres = ParametresBilans.charger()
    image = signature_mod.image_en_donnees(parametres)
    return render(request, "bilans/parametres.html", {
        "parametres": parametres,
        "cabinet": ParametresCabinet.charger(),
        "url_parametres_cabinet": _url_ou_vide("socle:parametres"),
        "signature_image": image,
        "signature_illisible": parametres.image_signature_id is not None and not image,
        "signature_taille_max": signature_mod.TAILLE_MAX,
        "onglet": "parametres",
    })


@require_POST
def signature(request):
    """Image de la signature (décision D86) : « image » déposée (PNG ou JPEG, contrôlée par
    son contenu), ou ``action=enlever`` (le fichier reste archivé)."""
    retour = reverse("bilans:parametres") + "#signature"
    if request.POST.get("action") == "enlever":
        signature_mod.retirer(request.user)
        messages.info(request, "La signature ne sera plus imprimée sur les comptes rendus. "
                               "L'image reste archivée dans vos documents.")
        return redirect(retour)
    fichier = request.FILES.get("image")
    if fichier is None:
        messages.error(request, "Choisissez d'abord l'image de votre signature.")
        return redirect(retour)
    if fichier.size > signature_mod.TAILLE_MAX:
        messages.error(request, "Image trop lourde : 2 Mo au plus.")
        return redirect(retour)
    try:
        signature_mod.deposer(fichier.read(), request.user)
    except signature_mod.ImageInvalide as erreur:
        messages.error(request, f"Image refusée : {erreur}")
        return redirect(retour)
    messages.success(request, "Signature enregistrée : elle s'imprimera sur chaque compte rendu.")
    return redirect(retour)


# --- Création depuis un acte ---------------------------------------------------------------


def acte(request, pk):
    """GET : le compte rendu de l'acte s'il existe, sinon la page pour le commencer.
    POST : crée le brouillon (titre, type, cotation et destinataire pré-remplis)."""
    acte = get_object_or_404(Acte.objects.select_related("patient", "visite__lieu",
                                                         "nomenclature"), pk=pk)
    existant = Bilan.objects.filter(acte=acte).first()
    if existant is not None:
        return redirect("bilans:bilan", pk=existant.pk)
    if request.method == "POST":
        try:
            bilan = services.creer_pour_acte(acte, request.user)
        except services.ErreurBilan as erreur:
            messages.error(request, str(erreur))
            return redirect("bilans:acte", pk=acte.pk)
        return redirect("bilans:bilan", pk=bilan.pk)
    if request.method != "GET":
        return HttpResponse(status=405)
    return render(request, "bilans/commencer.html", {
        "acte": acte,
        "est_bilan": services.est_acte_de_bilan(acte),
        "url_acte": _url_ou_vide("actes:acte", acte.pk),
        "onglet": "liste",
    })


# --- Fiche du bilan ------------------------------------------------------------------------


def _bilan(pk: int) -> Bilan:
    return get_object_or_404(
        Bilan.objects.select_related("acte__patient__medecin_traitant", "acte__nomenclature",
                                     "acte__visite__lieu", "destinataire", "deglutition",
                                     "document", "precedent__acte"),
        pk=pk,
    )


def _choix(liste, retenus) -> list[dict]:
    return [{"code": c.code, "libelle": c.libelle, "retenu": c.code in retenus,
             "ancien": getattr(c, "ancien", False)} for c in liste]


def contexte_rubrique(bilan: Bilan, rubrique: sch.Rubrique, *, valeur=None, etat: str = "",
                      erreurs=()) -> dict:
    """Contexte du fragment d'une rubrique stockée (valeur en base par défaut)."""
    if valeur is None:
        valeur = (bilan.deglutition.donnees or {}).get(rubrique.code)
    contexte = {
        "bilan": bilan,
        "r": rubrique,
        "modifiable": bilan.est_brouillon,
        "etat": etat,
        "erreurs": list(erreurs),
        "renseignee": valeur not in (None, "", {}),
    }
    if rubrique.type == sch.TEXTE:
        contexte["texte"] = valeur or ""
        return contexte
    valeur = valeur if isinstance(valeur, dict) else {}
    retenus = set(sch.choix_retenus(rubrique, valeur))
    precisions = valeur.get("precisions") or {}
    contexte.update({
        # Un choix ancien (version précédente du formulaire) n'apparaît que s'il est
        # retenu, pour pouvoir le remplacer (décision D84).
        "choix": _choix(rubrique.choix_affiches(retenus), retenus),
        "etats": _choix(rubrique.etat, {valeur.get("etat")}),
        "aucun_choix": not retenus,
        "aucun_etat": not valeur.get("etat"),
        "autre": valeur.get("autre", ""),
        "commentaire": valeur.get("commentaire", ""),
        "precisions": [{"code": c, "libelle": rubrique.libelle_choix(c),
                        "texte": precisions.get(c, "")}
                       for c in rubrique.codes_choix if c in retenus] if rubrique.precisions
        else [],
    })
    contexte.update(_contexte_diagnostic(bilan, rubrique))
    return contexte


# Décision D134 : ce que l'écran demande sous les boutons du diagnostic, tant que le compte
# rendu ne peut pas être finalisé (donc pas envoyé). La saisie reste libre.
ALERTE_TROUBLE = ("À cocher : « Dysphagie » ou « Presbyphagie ». Sans ce choix, le compte "
                  "rendu ne peut être ni finalisé ni envoyé.")
ALERTE_SEVERITE = ("À cocher : la sévérité de la dysphagie, de « Légère » à « Sévère ». Sans "
                   "ce choix, le compte rendu ne peut être ni finalisé ni envoyé.")
AIDE_SANS_DEGRE = "Presbyphagie : pas de degré à choisir."
AIDE_DEGRES_DYSPHAGIE = "Les degrés ne concernent que la dysphagie."


def _contexte_diagnostic(bilan: Bilan, rubrique: sch.Rubrique) -> dict:
    """Trouble et sévérité (version 5) : alerte tant qu'il manque un choix, degrés retirés
    pour une presbyphagie (seul le commentaire du diagnostic reste)."""
    schema = bilan.deglutition.schema
    if not (schema.trouble_exige and bilan.est_brouillon) or rubrique.code not in (
            sch.NATURE_TROUBLE, sch.SEVERITE):
        return {}
    donnees = bilan.deglutition.donnees or {}
    manques = dict(sch.manques_diagnostic(schema, donnees))
    if rubrique.code == sch.NATURE_TROUBLE:
        return {"alerte": ALERTE_TROUBLE if sch.NATURE_TROUBLE in manques else ""}
    nature = sch.nature_choisie(donnees)
    return {
        "sans_degre": sch.sans_degre(schema, nature),
        "aide_degres": AIDE_SANS_DEGRE if sch.sans_degre(schema, nature)
        else (AIDE_DEGRES_DYSPHAGIE if nature is None else ""),
        "alerte": ALERTE_SEVERITE if sch.SEVERITE in manques else "",
    }


def _blocs_formulaire(bilan: Bilan) -> list[dict]:
    blocs = []
    for bloc in bilan.deglutition.schema.blocs:
        rubriques = []
        for rubrique in bloc.rubriques:
            if rubrique.stockee:
                rubriques.append(contexte_rubrique(bilan, rubrique))
            else:
                rubriques.append({"r": rubrique, "commune": True})
        blocs.append({"code": bloc.code, "libelle": bloc.libelle, "rubriques": rubriques,
                      "titre_sous_groupe": bloc.titre_sous_groupe, "phrase": bloc.phrase})
    return blocs


def _nomenclatures_bilan():
    return Nomenclature.objects.actives().filter(type=TypeNomenclature.BILAN).order_by("libelle")


def contexte_cotation(bilan: Bilan, *, etat: str = "", erreurs=()) -> dict:
    acte = Acte.objects.select_related("nomenclature").get(pk=bilan.acte_id)
    return {
        "bilan": bilan,
        "acte": acte,
        "cotation": rendu.cotation_de(acte),
        "nomenclatures": _nomenclatures_bilan(),
        "types": [(TypeActe.BILAN_INITIAL, "Initial"),
                  (TypeActe.BILAN_RENOUVELLEMENT, "Renouvellement")],
        "modifiable": bilan.est_brouillon and not acte.est_fige,
        "acte_fige": acte.est_fige,
        "etat": etat,
        "erreurs": list(erreurs),
    }


AIDE_DATE = ("C'est aussi la date de l'acte : la changer ici rattache le bilan à la visite "
             "de ce jour dans le même lieu, et le tarif en vigueur ce jour-là s'applique.")


def rendre_date(bilan: Bilan, *, valeur=None, etat: str = "", erreurs=()) -> str:
    """Champ « Date du bilan » de l'en-tête (décision D116), au balisage du socle
    (``socle/_champ.html``) : sélecteur de date, enregistré à chaque changement.

    ``valeur`` : la saisie refusée à réafficher (sinon la date de l'acte en base)."""
    acte = Acte.objects.get(pk=bilan.acte_id)
    id_bloc = f"champ-bilans-bilan-{bilan.pk}-date"
    id_controle = f"ed-bilans-bilan-{bilan.pk}-date"
    attrs = {
        "id": id_controle,
        # Décision D127 : aucune borne, une date après aujourd'hui est acceptée.
        "hx-post": reverse("bilans:date", args=[bilan.pk]),
        "hx-trigger": "change",
        "hx-target": f"#{id_bloc}",
        "hx-swap": "outerHTML",
        "hx-sync": "this:replace",
        "aria-describedby": f"{id_bloc}-etat",
        "class": "controle-champ",
    }
    erreurs = list(erreurs)
    if erreurs:
        attrs["aria-invalid"] = "true"
    aide = AIDE_DATE
    if not bilan.est_brouillon:
        attrs["disabled"] = True
        aide = services.MESSAGE_DATE_BILAN_FINALISE
    elif acte.est_fige:
        attrs["disabled"] = True
        aide = services.MESSAGE_DATE_ACTE_FIGE
    controle = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d").render(
        "date", acte.date if valeur is None else valeur, attrs)
    return mark_safe(render_to_string("socle/_champ.html", {
        "id_bloc": id_bloc,
        "id_controle": id_controle,
        "libelle": "Date du bilan",
        "aide": aide,
        "controle": controle,
        "est_case": False,
        "important": True,
        "vide_important": False,
        "etat": etat,
        "erreurs": erreurs,
    }))


@require_POST
def date(request, pk):
    """Date du bilan changée sur le compte rendu (décision D116) : c'est la date de l'acte,
    changée par ``services.modifier_date`` (donc par ``enregistrer_acte``). 200 et page
    rechargée quand le bilan change de visite (comme l'écran de l'acte), 422 saisie
    refusée, 409 compte rendu finalisé ou acte facturé."""
    bilan = _bilan(pk)
    saisie = request.POST.get("date", "")
    champ = forms.DateField(required=False)
    try:
        nouvelle = champ.clean(saisie)
    except ValidationError:
        return HttpResponse(rendre_date(bilan, valeur=saisie, etat="erreur", erreurs=[
            "Date illisible : choisissez le jour dans le calendrier."]), status=422)
    try:
        resultat = services.modifier_date(bilan, nouvelle, request.user)
    except services.BilanFige as erreur:
        return HttpResponse(rendre_date(bilan, etat="erreur", erreurs=[str(erreur)]),
                            status=409)
    except services.DateRefusee as erreur:
        fige = Acte.objects.get(pk=bilan.acte_id).est_fige
        # Acte facturé : la date de la facture reste affichée ; sinon la saisie refusée.
        return HttpResponse(rendre_date(bilan, valeur=None if fige else saisie, etat="erreur",
                                        erreurs=[str(erreur)]),
                            status=409 if fige else 422)
    reponse = HttpResponse(rendre_date(_bilan(pk), etat="ok"))
    if resultat.visite_changee:
        acte = resultat.acte
        visite = ("une nouvelle visite, créée pour ce jour" if resultat.visite_creee
                  else "la visite de ce jour")
        messages.success(request, f"Date du bilan enregistrée : {acte.date:%d/%m/%Y}. "
                                  f"Le bilan est maintenant rattaché à {visite} à "
                                  f"{acte.visite.lieu}.")
        # Comme sur l'écran de l'acte : le bilan a changé de visite, toute la page change.
        reponse["HX-Refresh"] = "true"
    return reponse


@require_GET
def bilan(request, pk):
    bilan = _bilan(pk)
    bilan = _bilan(services.rattraper_envois(bilan).pk)
    acte = bilan.acte
    envois = list(services.envois_de(bilan).select_related("destinataire").order_by("-cree_le",
                                                                                     "-pk"))
    from . import vues_assistant, vues_envoi

    assistant = vues_assistant.disponible(bilan)
    dictee = ParametresBilans.charger().proposer_dictee
    return render(request, "bilans/bilan.html", {
        # Décision D82 : le bilan se remplit en cochant ; la zone des notes et l'assistant
        # n'apparaissent que si « Proposer la dictée des notes » est coché dans les
        # paramètres (des notes déjà écrites restent visibles). Brouillon seulement.
        "assistant": assistant,
        "notes_visibles": bilan.est_brouillon and (dictee or bool(bilan.notes_dictees)),
        # Décision D83 : bloc « Envoyer le compte rendu » sous le bilan.
        "envoi": vues_envoi.contexte_envoi(bilan),
        "aide_notes": AIDE_NOTES,
        "assistant_dictee": vues_assistant.contexte_dictee(bilan) if assistant else {},
        "assistant_redaction": vues_assistant.contexte_redaction(bilan) if assistant else {},
        "bilan": bilan,
        "acte": acte,
        "patient": acte.patient,
        "dossier_patient": acte.patient,
        "blocs": _blocs_formulaire(bilan),
        "cotation": contexte_cotation(bilan),
        # Décision D116 : la date du bilan se change sur le compte rendu.
        "date_bilan": rendre_date(bilan),
        "manquants": services.manquants_entete(bilan) if bilan.est_brouillon else [],
        "precedents": list(services.precedents_possibles(bilan)) if bilan.est_brouillon else [],
        "envois": envois,
        "revisions": list(bilan.revisions.select_related("rouvert_par").order_by("-numero")),
        "fiche": bilan.deglutition.document_fiche,
        "nb_pictogrammes": len(services.fiche_mod.pictogrammes_retenus(bilan)),
        "cabinet": ParametresCabinet.charger(),
        "libelle_finaliser": LIBELLE_FINALISER,
        # Décision D133 : alerte quand le compte rendu dépasse deux pages, même réduit.
        "message_depassement": rendu.MESSAGE_DEPASSEMENT,
        "url_patient": _url_ou_vide("referentiels:patient", acte.patient_id),
        "url_acte": _url_ou_vide("actes:acte", acte.pk),
        "url_medecin": _url_ou_vide("referentiels:contact", bilan.destinataire_id)
        if bilan.destinataire_id else "",
        "onglet": "liste",
    })


def _lire_valeur(rubrique: sch.Rubrique, donnees) -> object:
    """Valeur complète d'une rubrique reconstituée depuis son formulaire."""
    if rubrique.type == sch.TEXTE:
        return donnees.get("texte", "")
    valeur = {"commentaire": donnees.get("commentaire", "")}
    if rubrique.type == sch.CHOIX_UNIQUE:
        valeur["choix"] = donnees.get("choix") or None
    else:
        valeur["choix"] = [c for c in donnees.getlist("choix") if c]
    if rubrique.etat:
        valeur["etat"] = donnees.get("etat") or None
    if rubrique.type == sch.CHOIX_AUTRE:
        valeur["autre"] = donnees.get("autre", "")
    if rubrique.precisions:
        valeur["precisions"] = {
            c: donnees.get(f"precision-{c}", "") for c in valeur["choix"]
            if isinstance(c, str) and f"precision-{c}" in donnees
        }
    return valeur


@require_POST
def rubrique(request, pk, code):
    """Enregistre une rubrique à chaque choix : 200 « Enregistré ✓ », 422 saisie refusée
    (rien n'est enregistré), 409 compte rendu finalisé."""
    bilan = _bilan(pk)
    try:
        rubrique = bilan.deglutition.schema.rubrique(code)
    except KeyError:
        raise Http404("Rubrique inconnue.") from None
    if not rubrique.stockee:
        raise Http404("Rubrique commune : elle s'édite avec les données du bilan.")
    gabarit = "bilans/_rubrique.html"
    if not bilan.est_brouillon:
        contexte = contexte_rubrique(bilan, rubrique, etat="erreur", erreurs=[
            "Compte rendu finalisé : rouvrez-le pour le corriger."])
        return _fragment(request, gabarit, contexte, 409)
    valeur = _lire_valeur(rubrique, request.POST)
    try:
        services.enregistrer_rubrique(bilan, code, valeur, request.user)
    except services.RubriqueInvalide as erreur:
        contexte = contexte_rubrique(bilan, rubrique, valeur=valeur, etat="erreur",
                                     erreurs=erreur.erreurs)
        return _fragment(request, gabarit, contexte, 422)
    except services.BilanFige as erreur:
        contexte = contexte_rubrique(bilan, rubrique, etat="erreur", erreurs=[str(erreur)])
        return _fragment(request, gabarit, contexte, 409)
    logger.info("bilan rubrique bilan=%s", bilan.pk)
    bilan = _bilan(pk)
    contexte = contexte_rubrique(bilan, rubrique, etat="ok")
    reponse = _fragment(request, gabarit, contexte)
    if code == sch.NATURE_TROUBLE and bilan.deglutition.schema.trouble_exige:
        # Décision D134 : le trouble choisi décide si les degrés sont proposés (dysphagie)
        # ou retirés (presbyphagie, degré déjà coché effacé) : la sévérité suit aussitôt.
        severite = contexte_rubrique(bilan, bilan.deglutition.schema.rubrique(sch.SEVERITE))
        severite["oob"] = True
        reponse.content += render_to_string(gabarit, {"c": severite}, request=request).encode()
    return reponse


@require_POST
def cotation(request, pk):
    """Cotation et type de bilan modifiés depuis le compte rendu : l'acte est mis à jour
    par ``enregistrer_acte`` ; un acte facturé ou un compte rendu finalisé refusent."""
    bilan = _bilan(pk)
    gabarit = "bilans/_cotation.html"
    nomenclature = None
    if request.POST.get("nomenclature"):
        nomenclature = _nomenclatures_bilan().filter(pk=request.POST["nomenclature"]).first()
        if nomenclature is None:
            contexte = contexte_cotation(bilan, etat="erreur",
                                         erreurs=["Acte de nomenclature inconnu."])
            return _fragment(request, gabarit, contexte, 422)
    type_acte = request.POST.get("type") or None
    try:
        services.modifier_cotation(bilan, request.user, nomenclature=nomenclature,
                                   type_acte=type_acte)
    except services.BilanFige as erreur:
        contexte = contexte_cotation(bilan, etat="erreur", erreurs=[str(erreur)])
        return _fragment(request, gabarit, contexte, 409)
    except services.CotationRefusee as erreur:
        acte = Acte.objects.get(pk=bilan.acte_id)
        contexte = contexte_cotation(bilan, etat="erreur", erreurs=[str(erreur)])
        return _fragment(request, gabarit, contexte, 409 if acte.est_fige else 422)
    contexte = contexte_cotation(_bilan(pk), etat="ok")
    return _fragment(request, gabarit, contexte)


@require_POST
def copier(request, pk):
    """« Partir du bilan précédent » (renouvellement)."""
    bilan = _bilan(pk)
    precedent = services.precedents_possibles(bilan).filter(
        pk=request.POST.get("precedent") or 0).first()
    if precedent is None:
        messages.error(request, "Choisissez un bilan précédent finalisé de ce patient.")
        return redirect(_url_bilan(bilan))
    try:
        services.copier_pour_renouvellement(precedent, bilan.acte, request.user)
    except services.ErreurBilan as erreur:
        messages.error(request, str(erreur))
    else:
        messages.success(request, f"Bilan du {precedent.acte.date:%d/%m/%Y} recopié : "
                                  "vérifiez et adaptez chaque rubrique.")
    return redirect(_url_bilan(bilan))


@require_GET
@xframe_options_sameorigin
def apercu(request, pk):
    """Aperçu HTML du compte rendu, tel qu'il sera imprimé. Le même document, chargé dans
    un cadre caché de la page du bilan, mesure s'il tient sur deux pages (décision D133)."""
    bilan = _bilan(pk)
    reponse = HttpResponse(rendu.html_crbo(bilan, apercu=bilan.est_brouillon, ecran=True))
    reponse["Cache-Control"] = "no-store, private"
    # Les polices du modèle de compte rendu sont intégrées au document (« data: ») : la
    # politique de sécurité ordinaire les refuserait. Seule différence : font-src.
    from apps.socle.securite import politique_html

    reponse["Content-Security-Policy"] = politique_html(request).replace(
        "font-src 'self'", "font-src 'self' data:")
    return reponse


@require_POST
def finaliser(request, pk):
    bilan = _bilan(pk)
    if request.POST.get("confirmation") != "oui":
        messages.error(request, "Cochez la confirmation pour finaliser le compte rendu.")
        return redirect(_url_bilan(bilan, "finaliser"))
    try:
        services.finaliser(bilan, request.user, generer_pdf=generateur_pdf())
    except services.EnTeteIncomplete as erreur:
        messages.error(request, str(erreur))
        return redirect(_url_bilan(bilan, "finaliser"))
    except services.ErreurBilan as erreur:
        messages.error(request, str(erreur))
        return redirect(_url_bilan(bilan, "finaliser"))
    except (ErreurPDF, OSError) as erreur:
        messages.error(request, f"Le PDF n'a pas pu être produit ({erreur}) : le compte "
                                "rendu reste en brouillon. Vérifiez le navigateur Edge du "
                                "poste, puis réessayez.")
        return redirect(_url_bilan(bilan, "finaliser"))
    messages.success(request, "Compte rendu finalisé : il peut maintenant être envoyé.")
    return redirect(_url_bilan(bilan, "envoi"))


@require_POST
def rouvrir(request, pk):
    bilan = _bilan(pk)
    if request.POST.get("confirmation") != "oui":
        messages.error(request, "Cochez la confirmation pour rouvrir le compte rendu.")
        return redirect(_url_bilan(bilan, "rouvrir"))
    try:
        services.rouvrir(bilan, request.POST.get("motif", ""), request.user)
    except services.ErreurBilan as erreur:
        messages.error(request, str(erreur))
        return redirect(_url_bilan(bilan, "rouvrir"))
    messages.success(request, "Compte rendu rouvert : la version précédente reste archivée.")
    return redirect(_url_bilan(bilan))


# --- PDF -------------------------------------------------------------------------------------


def _servir_pdf(request, document, *, objet, retour: str):
    """Sert un PDF archivé après contrôle de sa présence et de son empreinte."""
    try:
        contenu = ouvrir(document).read_bytes()
        if hashlib.sha256(contenu).hexdigest() != document.empreinte:
            raise DocumentAltere("Le fichier du document ne correspond plus à son empreinte.")
    except (DocumentAltere, OSError) as erreur:
        tracer("pdf_altere", objet, utilisateur=request.user, document=document.pk)
        return render(request, "bilans/pdf_altere.html", {
            "erreur": str(erreur), "retour": retour, "onglet": "liste",
        }, status=409)
    reponse = HttpResponse(contenu, content_type="application/pdf")
    reponse["Content-Disposition"] = content_disposition_header(False, document.nom_fichier)
    reponse["Cache-Control"] = "no-store, private"
    logger.info("pdf servi document=%s", document.pk)
    return reponse


@require_GET
@xframe_options_sameorigin
def pdf(request, pk):
    bilan = _bilan(pk)
    if bilan.document_id is None:
        raise Http404("Aucun PDF finalisé pour ce compte rendu.")
    return _servir_pdf(request, bilan.document, objet=bilan, retour=_url_bilan(bilan))


@require_GET
@xframe_options_sameorigin
def pdf_revision(request, pk, numero):
    bilan = _bilan(pk)
    revision = get_object_or_404(bilan.revisions.select_related("document"), numero=numero)
    if revision.document_id is None:
        raise Http404("Aucun PDF archivé pour cette révision.")
    return _servir_pdf(request, revision.document, objet=bilan, retour=_url_bilan(bilan))


# --- Fiche-patient ---------------------------------------------------------------------------


@require_GET
@xframe_options_sameorigin
def apercu_fiche(request, pk):
    """Aperçu de la fiche-patient : la page telle qu'elle s'imprime, et sous elle (à l'écran
    seulement) les noms de fichier qui permettent de remplacer un dessin (décision D106)."""
    bilan = _bilan(pk)
    reponse = HttpResponse(services.fiche_mod.html(bilan, apercu=True))
    reponse["Cache-Control"] = "no-store, private"
    return reponse


@require_POST
def generer_fiche(request, pk):
    bilan = _bilan(pk)
    try:
        services.generer_fiche(bilan, request.user, generer_pdf=generateur_pdf())
    except (services.ErreurBilan, ErreurPDF, OSError) as erreur:
        messages.error(request, f"La fiche-patient n'a pas pu être produite ({erreur}).")
        return redirect(_url_bilan(bilan, "fiche"))
    messages.success(request, "Fiche-patient produite : elle est prête à imprimer.")
    return redirect(_url_bilan(bilan, "fiche"))


@require_GET
@xframe_options_sameorigin
def pdf_fiche(request, pk):
    bilan = _bilan(pk)
    document = bilan.deglutition.document_fiche
    if document is None:
        raise Http404("Aucune fiche-patient produite pour ce bilan.")
    return _servir_pdf(request, document, objet=bilan, retour=_url_bilan(bilan, "fiche"))


# --- Envois ----------------------------------------------------------------------------------


@require_POST
def preparer_envoi(request, pk):
    """Prépare l'envoi (rien ne part) puis ouvre son aperçu."""
    bilan = _bilan(pk)
    contact = None
    if request.POST.get("destinataire"):
        contact = Contact.objects.filter(pk=request.POST["destinataire"]).first()
        if contact is None:
            messages.error(request, "Destinataire inconnu.")
            return redirect(_url_bilan(bilan, "envoi"))
    try:
        envoi = services.preparer_envoi(bilan, request.POST.get("canal", ""),
                                        destinataire=contact)
    except (services.ErreurBilan, service_envois.ErreurEnvoi, DocumentAltere,
            ValueError) as erreur:
        messages.error(request, f"Envoi impossible : {erreur}")
        return redirect(_url_bilan(bilan, "envoi"))
    return redirect("bilans:envoi", pk=bilan.pk, envoi_pk=envoi.pk)


def _envoi_de(pk: int, envoi_pk: int) -> tuple[Bilan, Envoi]:
    bilan = _bilan(pk)
    envoi = get_object_or_404(Envoi.objects.select_related("destinataire"), pk=envoi_pk,
                              objet_type=Bilan._meta.label_lower, objet_id=bilan.pk)
    return bilan, envoi


@require_GET
def envoi(request, pk, envoi_pk):
    bilan, envoi = _envoi_de(pk, envoi_pk)
    return render(request, "bilans/envoi.html", {
        "bilan": bilan,
        "envoi": envoi,
        "a": service_envois.apercu(envoi),
        "a_confirmer": envoi.statut == StatutEnvoi.A_CONFIRMER,
        "relancable": envoi.statut in (StatutEnvoi.CONFIRME, StatutEnvoi.EN_ATTENTE_RESEAU),
        "annulable": envoi.statut in services.ENVOIS_EN_COURS,
        "onglet": "liste",
    })


@require_POST
def confirmer_envoi(request, pk, envoi_pk):
    """« Confirmer et envoyer » : seule action qui fait partir le compte rendu."""
    bilan, envoi = _envoi_de(pk, envoi_pk)
    try:
        envoi = services.envoyer(bilan, envoi, request.user)
    except ConnecteurReelIndisponible:
        messages.error(request, "Le service d'envoi réel n'est pas configuré : rien n'est "
                                "parti. L'envoi reste confirmé et pourra être réessayé.")
        return redirect("bilans:envoi", pk=bilan.pk, envoi_pk=envoi.pk)
    except (services.ErreurBilan, service_envois.ErreurEnvoi, ValueError) as erreur:
        messages.error(request, f"Envoi impossible : {erreur}")
        return redirect("bilans:envoi", pk=bilan.pk, envoi_pk=envoi.pk)
    if envoi.statut == StatutEnvoi.ENVOYE:
        suffixe = " (simulation : rien n'a quitté le poste)" if envoi.simule else ""
        messages.success(request, f"Compte rendu envoyé{suffixe}.")
    elif envoi.statut == StatutEnvoi.EN_ATTENTE_RESEAU:
        messages.info(request, "Pas de réseau : l'envoi est confirmé et partira au retour "
                               "de la connexion.")
    elif envoi.statut == StatutEnvoi.ECHEC:
        messages.error(request, f"L'envoi a échoué : {envoi.erreur or 'refus du service'}.")
    return redirect(_url_bilan(bilan, "envois"))


@require_POST
def envoi_manuel(request, pk, envoi_pk):
    bilan, envoi = _envoi_de(pk, envoi_pk)
    try:
        services.noter_envoi_manuel(bilan, envoi, request.user)
    except (services.ErreurBilan, service_envois.ErreurEnvoi, ValueError) as erreur:
        messages.error(request, f"Impossible de noter l'envoi : {erreur}")
        return redirect("bilans:envoi", pk=bilan.pk, envoi_pk=envoi.pk)
    source = "APImail" if envoi.canal == CanalEnvoi.APICRYPT else "votre messagerie MSSanté"
    messages.success(request, f"Envoi depuis {source} noté.")
    return redirect(_url_bilan(bilan, "envois"))


@require_POST
def annuler_envoi(request, pk, envoi_pk):
    bilan, envoi = _envoi_de(pk, envoi_pk)
    try:
        services.annuler_envoi(bilan, envoi, request.user)
    except (services.ErreurBilan, service_envois.ErreurEnvoi, ValidationError) as erreur:
        messages.error(request, f"Annulation impossible : {erreur}")
        return redirect("bilans:envoi", pk=bilan.pk, envoi_pk=envoi.pk)
    messages.info(request, "Envoi annulé : rien n'est parti.")
    return redirect(_url_bilan(bilan, "envois"))
