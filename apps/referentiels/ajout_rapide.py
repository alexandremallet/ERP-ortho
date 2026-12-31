"""Fenêtre « + » : créer une fiche sans quitter l'écran (décision D101).

Un bouton « + » posé à côté d'une recherche ou d'une liste de choix (gabarit
``referentiels/_ajout_rapide_bouton.html``, balise ``{% ajout_rapide %}``) ouvre une
fenêtre par-dessus l'écran (``static/js/ajout_rapide.js``). Elle charge ici un formulaire
court, puis le renvoie ici :

- trois genres de fiche : ``patient`` (nom, prénom, date de naissance, lieu de vie),
  ``medecin`` (nom, prénom), ``contact`` (nom, prénom, type, téléphone, e-mail, et le rôle
  auprès du patient quand on vient d'un écran de patient) ;
- mêmes règles que la création habituelle (``creation.creer_fiche``) : homonymes
  proposés (« Utiliser celui-ci » / « Créer quand même »), entité de facturation exigée
  dans un site à plusieurs entités (D12, demandée dans la même fenêtre), journal d'audit ;
- l'action liée (lier le contact au patient, le rattacher au lieu) est faite ici, dans la
  même transaction que la création ;
- un seul champ « Téléphone » (D124) : 06 ou 07 → portable, sinon fixe ; sur une fiche
  existante choisie par « Utiliser celui-ci », un numéro nouveau va dans l'emplacement
  vide, sinon dans « Autres numéros » (jamais perdu) ;
- la réponse finale ne porte que l'identifiant et le libellé de la fiche : le script de la
  page la choisit à la place de l'utilisateur, sans recharger la page.

Contexte transmis par le bouton (paramètres ``ctx_*``, renvoyés en champs cachés) :
``ctx_lieu`` (lieu pré-rempli d'un patient), ``ctx_strict`` (patient : le lieu est
imposé, la liste d'origine n'accepte que les patients de ce lieu), ``ctx_patient`` et
``ctx_role`` (contact lié au patient, rôle imposé ou à choisir), ``ctx_rattacher`` (contact
rattaché à ce lieu), ``ctx_type`` et ``ctx_type_fixe`` (type de contact proposé ou imposé).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from django import forms
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from . import creation, telephones
from .forms import (AjoutRapideContactForm, CreationMedecinForm, CreationPatientForm,
                    entites_a_choisir)
from .models import Contact, Lieu, Patient, RoleContact, TypeContact

logger = logging.getLogger("ortho.referentiels")

GENRES = ("patient", "medecin", "contact")
TITRES = {"patient": "Nouveau patient", "medecin": "Nouveau médecin",
          "contact": "Nouveau contact"}
LIBELLES_BOUTON = {"patient": "Ajouter un patient", "medecin": "Ajouter un médecin",
                   "contact": "Ajouter un contact"}
GABARIT = "referentiels/_ajout_rapide_fenetre.html"
ID_CHAMPS = "ajout-rapide-%s"

MESSAGE_ENTITE = "Choisissez à quelle partie de l'établissement le rattacher."
MESSAGE_INTROUVABLE = "Cette fiche n'est plus disponible : choisissez-en une autre ou créez-la."


@dataclass
class Contexte:
    genre: str
    lieu: Lieu | None = None
    strict: bool = False
    patient: Patient | None = None
    role: str = ""
    rattacher: Lieu | None = None
    type_propose: str = ""
    type_impose: str = ""
    erreur: str = ""

    def champs_caches(self) -> list[tuple[str, str]]:
        valeurs = [("ctx_lieu", self.lieu.pk if self.lieu else ""),
                   ("ctx_strict", "1" if self.strict else ""),
                   ("ctx_patient", self.patient.pk if self.patient else ""),
                   ("ctx_role", self.role),
                   ("ctx_rattacher", self.rattacher.pk if self.rattacher else ""),
                   ("ctx_type", self.type_impose or self.type_propose),
                   ("ctx_type_fixe", "1" if self.type_impose else "")]
        return [(nom, str(valeur)) for nom, valeur in valeurs if valeur not in ("", None)]


def _entier(valeur) -> int | None:
    valeur = str(valeur or "").strip()
    return int(valeur) if valeur.isdigit() else None


def lire_contexte(genre: str, donnees) -> Contexte:
    """Contexte de la fenêtre, relu et vérifié à chaque requête (rien n'est cru sur
    parole : lieux et patients actifs seulement)."""
    ctx = Contexte(genre=genre)
    pk = _entier(donnees.get("ctx_lieu"))
    if pk is not None:
        ctx.lieu = Lieu.objects.actifs().filter(pk=pk).first()
    ctx.strict = genre == "patient" and ctx.lieu is not None and donnees.get("ctx_strict") == "1"
    if genre != "contact":
        return ctx
    pk = _entier(donnees.get("ctx_patient"))
    if pk is not None:
        ctx.patient = Patient.objects.filter(pk=pk).first()
        if ctx.patient is None:
            ctx.erreur = "Patient introuvable."
        elif ctx.patient.est_archive:
            ctx.erreur = "Ce patient est archivé : désarchivez-le pour lui ajouter un contact."
    role = donnees.get("ctx_role") or ""
    if ctx.patient is not None and role in RoleContact.values:
        ctx.role = role
        if role == RoleContact.NOTAIRE and not ctx.patient.est_decede:
            ctx.erreur = "Le notaire se renseigne seulement pour un patient décédé."
    pk = _entier(donnees.get("ctx_rattacher"))
    if pk is not None:
        ctx.rattacher = Lieu.objects.filter(pk=pk).first()
        if ctx.rattacher is None or ctx.rattacher.est_archive:
            ctx.erreur = "Ce lieu est archivé ou introuvable : impossible d'y rattacher un contact."
    type_ = donnees.get("ctx_type") or ""
    if ctx.role == RoleContact.NOTAIRE:
        type_ = TypeContact.NOTAIRE
    if type_ in TypeContact.values:
        if donnees.get("ctx_type_fixe") == "1" or ctx.role == RoleContact.NOTAIRE:
            ctx.type_impose = type_
        else:
            ctx.type_propose = type_
    return ctx


def formulaire(ctx: Contexte, data=None, nom: str = ""):
    """Formulaire court du genre demandé (formulaires de création existants)."""
    initial = {"nom": nom} if nom else {}
    if ctx.genre == "patient":
        if ctx.lieu is not None:
            initial["lieu_de_vie"] = ctx.lieu.pk
        form = CreationPatientForm(data, initial=initial, auto_id=ID_CHAMPS)
        form.order_fields(["nom", "prenom", "date_naissance", "lieu_de_vie"])
        champ = form.fields["lieu_de_vie"]
        if ctx.strict:
            # La liste d'origine n'accepte que les patients de ce lieu : lieu imposé.
            champ.queryset = Lieu.objects.filter(pk=ctx.lieu.pk)
            champ.widget = forms.HiddenInput()
        else:
            champ.empty_label = "— choisir le lieu de vie —"
            champ.widget.attrs.update({
                "hx-get": reverse("referentiels:ajout_rapide", args=["patient"]) + "?bloc=entites",
                "hx-trigger": "change", "hx-target": "#ajout-rapide-entites",
                "hx-swap": "innerHTML", "hx-include": "this",
            })
    elif ctx.genre == "medecin":
        form = CreationMedecinForm(data, initial=initial, auto_id=ID_CHAMPS)
    else:
        if ctx.type_propose:
            initial["type"] = ctx.type_propose
        roles = None
        if ctx.patient is not None and not ctx.role:
            roles = RoleContact.choices
        form = AjoutRapideContactForm(data, initial=initial, auto_id=ID_CHAMPS,
                                      type_impose=ctx.type_impose, roles=roles,
                                      fonction=ctx.rattacher is not None)
    for nom_champ in ("nom", "prenom"):
        if nom_champ in form.fields:
            form.fields[nom_champ].widget.attrs.setdefault("autocomplete", "off")
    return form


def _entites_du_lieu(lieu: Lieu | None) -> list:
    """Entités à choisir pour un nouveau patient de ce lieu (D12) : vide si le lieu n'en
    porte pas plusieurs."""
    if lieu is None:
        return []
    return entites_a_choisir(Patient(), lieu)


def _lieu_saisi(form, ctx: Contexte) -> Lieu | None:
    valeur = _entier(form["lieu_de_vie"].value()) if "lieu_de_vie" in form.fields else None
    if valeur is None:
        return ctx.lieu
    return Lieu.objects.actifs().filter(pk=valeur).first()


def _rendre(request, ctx: Contexte, *, form=None, doublons=(), entites=None, erreur: str = "",
            entite_choisie: str = "", status: int = 200):
    if form is not None and entites is None and ctx.genre == "patient":
        entites = _entites_du_lieu(_lieu_saisi(form, ctx))
    contexte = {
        "titre": TITRES[ctx.genre],
        "genre": ctx.genre,
        "ctx": ctx,
        "champs_caches": ctx.champs_caches(),
        "action": reverse("referentiels:ajout_rapide", args=[ctx.genre]),
        "form": form,
        "doublons": [_doublon(ctx, d) for d in doublons],
        "entites": entites or [],
        "entite_choisie": entite_choisie,
        "erreur": erreur or ctx.erreur,
        "lieu_impose": ctx.lieu if ctx.strict else None,
    }
    return render(request, GABARIT, contexte, status=status)


def _doublon(ctx: Contexte, objet) -> dict:
    """Homonyme affiché : utilisable tel quel, ou pourquoi pas."""
    raison = ""
    if objet.est_archive:
        raison = "archivé"
    elif ctx.strict and isinstance(objet, Patient) and objet.lieu_de_vie_id != ctx.lieu.pk:
        raison = (f"il vit à « {objet.lieu_de_vie} » : pour le choisir ici, changez d'abord "
                  "son lieu de vie sur sa fiche")
    return {"objet": objet, "utilisable": not raison, "raison": raison}


def _existant(ctx: Contexte, pk) -> Patient | Contact | None:
    """Fiche existante choisie par « Utiliser celui-ci », si elle convient au contexte."""
    pk = _entier(pk)
    if pk is None:
        return None
    if ctx.genre == "patient":
        qs = Patient.objects.actifs().filter(pk=pk)
        if ctx.strict:
            qs = qs.filter(lieu_de_vie=ctx.lieu)
        return qs.select_related("lieu_de_vie").first()
    qs = Contact.objects.actifs().filter(pk=pk)
    if ctx.genre == "medecin":
        qs = qs.filter(type=TypeContact.MEDECIN)
    elif ctx.type_impose:
        qs = qs.filter(type=ctx.type_impose)
    return qs.first()


def _role(ctx: Contexte, donnees) -> str:
    if ctx.role:
        return ctx.role
    role = donnees.get("role") or ""
    return role if role in RoleContact.values else ""


def _action_liee(request, ctx: Contexte, objet, donnees) -> str:
    """Lie le contact au patient et / ou le rattache au lieu. Rend la fin du message."""
    morceaux = []
    if ctx.patient is not None and isinstance(objet, Contact):
        role = _role(ctx, donnees)
        lien, _deja = creation.lier_contact_patient(ctx.patient, objet, role, request.user)
        morceaux.append(f"lié(e) au patient ({lien.get_role_display()})")
    if ctx.rattacher is not None and isinstance(objet, Contact):
        fonction = (donnees.get("fonction") or "").strip()[:120]
        creation.rattacher_contact_lieu(ctx.rattacher, objet, fonction, request.user)
        morceaux.append("rattaché(e) au lieu")
    return " et ".join(morceaux)


def _numero_saisi(request, contact: Contact, numero: str) -> str:
    """« Utiliser celui-ci » avec un numéro saisi (D124) : il va dans le portable (06, 07)
    ou le fixe de la fiche si cet emplacement est vide, sinon dans ses « Autres
    numéros » ; jamais perdu, jamais à la place d'un numéro déjà là. Rend la fin du
    message (« » s'il y était déjà)."""
    ajout = telephones.apprendre(contact, numero, regle=telephones.EMPLACEMENT,
                                 utilisateur=request.user, source="ajout_rapide")
    if ajout is None:
        return ""
    return "numéro ajouté à sa fiche" if ajout.principal \
        else "numéro ajouté à ses autres numéros"


def _libelle(objet) -> str:
    return objet.reference if isinstance(objet, Patient) else str(objet)


def _detail(objet) -> str:
    if isinstance(objet, Patient):
        morceaux = []
        if objet.date_naissance:
            morceaux.append(f"né(e) le {objet.date_naissance:%d/%m/%Y}")
        morceaux.append(str(objet.lieu_de_vie))
        return " · ".join(morceaux)
    return objet.get_type_display()


def _fait(request, objet, *, cree: bool, suite: str = ""):
    message = "Fiche créée et choisie." if cree else "Fiche existante choisie."
    if suite:
        message = message[:-1] + f", {suite}."
    return render(request, "referentiels/_ajout_rapide_fait.html", {
        "objet": objet, "pk": objet.pk, "libelle": _libelle(objet), "detail": _detail(objet),
        "message": message,
    })


@require_http_methods(["GET", "POST"])
def vue(request, genre: str):
    """GET : formulaire de la fenêtre (``?nom=`` pré-remplit le nom ; ``?bloc=entites``
    rend seulement le choix de l'entité du lieu saisi). POST : création, ou « Utiliser
    celui-ci » (``utiliser=<pk>``)."""
    if genre not in GENRES:
        raise Http404("Genre de fiche inconnu.")
    donnees = request.POST if request.method == "POST" else request.GET
    ctx = lire_contexte(genre, donnees)

    if request.method == "GET" and request.GET.get("bloc") == "entites":
        lieu = None
        pk = _entier(request.GET.get("lieu_de_vie"))
        if pk is not None:
            lieu = Lieu.objects.actifs().filter(pk=pk).first()
        return render(request, "referentiels/_ajout_rapide_entites.html",
                      {"entites": _entites_du_lieu(lieu), "entite_choisie": ""})
    if ctx.erreur:
        return _rendre(request, ctx, status=422 if request.method == "POST" else 200)
    if request.method == "GET":
        nom = (request.GET.get("nom") or "").strip()[:120]
        return _rendre(request, ctx, form=formulaire(ctx, nom=nom))

    utiliser = request.POST.get("utiliser")
    if utiliser:
        objet = _existant(ctx, utiliser)
        form = formulaire(ctx, data=request.POST)
        if objet is None:
            form.is_valid()
            return _rendre(request, ctx, form=form, erreur=MESSAGE_INTROUVABLE, status=422)
        if ctx.patient is not None and not _role(ctx, request.POST):
            form.is_valid()
            return _rendre(request, ctx, form=form, status=422,
                           erreur="Choisissez son rôle auprès du patient.")
        numero = (request.POST.get("telephone") or "").strip()
        if numero and isinstance(objet, Contact) and "telephone" in form.fields:
            form.is_valid()
            if "telephone" in form.errors:
                return _rendre(request, ctx, form=form, status=422)
        suite = _action_liee(request, ctx, objet, request.POST)
        if numero and isinstance(objet, Contact) and "telephone" in form.fields:
            suite = ", ".join(x for x in (suite, _numero_saisi(request, objet, numero)) if x)
        logger.info("ajout_rapide utiliser genre=%s objet=%s", genre, objet.pk)
        return _fait(request, objet, cree=False, suite=suite)

    form = formulaire(ctx, data=request.POST)
    suite = []
    resultat = creation.creer_fiche(
        form, request.POST, request.user, origine="ajout_rapide",
        apres=lambda objet: suite.append(_action_liee(request, ctx, objet, form.cleaned_data)))
    if resultat.cree:
        logger.info("ajout_rapide creation genre=%s objet=%s", genre, resultat.objet.pk)
        return _fait(request, resultat.objet, cree=True, suite=suite[0] if suite else "")
    if resultat.entites:
        entite = str(request.POST.get("entite") or "")
        return _rendre(request, ctx, form=form, doublons=resultat.doublons,
                       entites=resultat.entites, entite_choisie=entite,
                       erreur=MESSAGE_ENTITE, status=422)
    return _rendre(request, ctx, form=form, doublons=resultat.doublons,
                   entite_choisie=str(request.POST.get("entite") or ""),
                   status=422 if form.errors else 200)
