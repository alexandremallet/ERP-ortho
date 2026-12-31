"""Fiches lues par l'assistant, créées seulement après relecture (décision D79, 15/11/2026).

Décision de l'utilisateur : « Sa fiche est créée mais doit être validée par l'utilisateur
en demandant une relecture et en proposant les autres Mme DUPONT présentes dans la base de
contacts ; sa fiche est ensuite créée et rattachée à l'établissement et au patient. »
(médecin lu sur une ordonnance, personne qui écrit un e-mail, patient inconnu).

Principe
--------
- Une compétence qui lit une personne inconnue du logiciel n'écrit rien : elle dépose une
  « fiche à relire » (``proposer``), proposition de la compétence ``CODE``, depuis un
  contexte qui peut écrire (fonction ``accepter`` d'une compétence, ou son ``apres``).
- L'écran de relecture (``referentiels:fiche_a_relire``, ``vues_fiches.py``) montre un petit
  formulaire pré-rempli avec ce que l'assistant a lu, chaque champ modifiable au doigt, et
  les HOMONYMES déjà présents (même nom, sans accents ni casse ; pour un médecin, même
  numéro RPPS = correspondance certaine). Trois gestes : « Créer la fiche » (valeurs
  relues), « C'est cette personne » (la fiche existante est réutilisée), « Ignorer ». Dans
  les deux premiers cas, la fiche est ensuite RATTACHÉE aux cibles.
- Rien n'est créé sans ce geste : la compétence est « à relire »
  (``Competence.relecture``) ; « Tout accepter » et le bouton « Accepter » générique la
  laissent de côté ; seul l'écran appelle ``services.accepter(…, relue=True)``.

Interface (pour une nouvelle origine ou un nouveau genre de fiche)
------------------------------------------------------------------
::

    from apps.referentiels import fiches_proposees as fiches

    fiches.proposer(
        "contact",                         # genre enregistré : "contact", "patient"…
        {"type": "medecin", "nom": "EXEMPLE", "prenom": "Alexis", "rpps": "10101234567"},
        objet=ordonnance,                  # où la fiche s'affiche (bloc, « À vérifier »)
        cibles={"ordonnance": 12, "patient": 7, "lieu": 3},  # rattachements après relecture
        role="prescripteur",               # une seule fiche ouverte par objet et par rôle
        explication="Médecin lu sur l'ordonnance, absent du logiciel.",
        origine=demande_ia,                # la lecture d'origine (facultatif)
        utilisateur=None)                  # → Proposition
    fiches.retirer(objet, "prescripteur")  # la fiche n'a plus lieu d'être (périmée)

- Valeurs lues : noms des champs du formulaire du genre, en texte (dates AAAA-MM-JJ,
  liens par identifiant). Ce qui manque reste vide, à compléter à la relecture.
- Cibles comprises (identifiants) : « lieu », « patient », « ordonnance », « demande »
  (demande de bilan), « message » (message relevé dans la boîte de réception : une fois la
  fiche relue, ``apps.assistant.boite.fiche_relue`` poursuit). Chaque genre ne prend que
  celles qui le concernent.
- Genres enregistrés : « contact », « patient », « lieu » (établissement lu dans un message
  reçu, décision D75 ; bouton « C'est cet établissement »).
- Nouveau genre (même forme que le genre « lieu » ci-dessous) ::

    fiches.enregistrer_genre(fiches.GenreFiche(
        code="lieu", libelle="établissement", modele=Lieu,
        formulaire=lambda data=None, initial=None: MonFormulaire(data=data, initial=initial),
        homonymes=lambda valeurs: [fiches.Homonyme(objet=l, titre=str(l), details=(…,))],
        creer=lambda form, utilisateur: …,                 # rend l'objet créé (journalisé)
        rattacher=lambda objet, cibles, utilisateur, cree: ["phrase du rattachement", …],
        annonces=lambda cibles, valeurs: ["ce qui sera rattaché", …],
        resume=lambda valeurs: "Résidence fictive X",
        url=lambda objet: reverse("referentiels:lieu", args=[objet.pk])))

Journal : identifiants, genre et rôle seulement ; jamais un nom ni une valeur lue.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher

from django import forms
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Prefetch, Q
from django.urls import NoReverseMatch, reverse

from apps.assistant.models import DemandeIA, Proposition, StatutDemande, StatutProposition
from apps.assistant.registre import Competence, ErreurDefinitive
from apps.socle import horloge
from apps.socle.journal import tracer

from .forms import CreationPatientForm, _Tactile
from .models import (
    Contact,
    ContactLieu,
    ContactPatient,
    Lieu,
    Patient,
    RoleContact,
    TypeContact,
    TypeLieu,
)
from .normalisation import chiffres, cle
from .telephones import contacts_du_numero, lieux_du_numero
from .telephones import textes as textes_telephones

logger = logging.getLogger("ortho.referentiels.fiches")

CODE = "referentiels.fiche_a_relire"
LIBELLE = "Préparer une fiche à relire"
PREFIXE_CHAMP = "fiche:"
# « message » : message relevé dans la boîte de réception (apps.assistant.boite, D75) ; une
# fois la fiche relue, la boîte poursuit (demandes créées, demandeur posé sur chacune).
CIBLES = ("lieu", "patient", "ordonnance", "demande", "message")
GESTE_CREER = "creer"
GESTE_REPRENDRE = "reprendre"
HOMONYMES_MAX = 12
RECHERCHE_MAX = 200

MESSAGE_RELIRE = ("Cette fiche se relit avant d'être créée : touchez « Relire la fiche ». "
                  "Rien n'est créé sans votre relecture.")
MESSAGE_ILLISIBLE = "Proposition illisible : ignorez-la et créez la fiche à la main."
MESSAGE_DISPARUE = ("Cette fiche n'existe plus ou est archivée : choisissez-en une autre, ou "
                    "créez la fiche.")


# --- Genres de fiche ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Homonyme:
    """Une fiche déjà présente qui pourrait être la personne lue."""

    objet: models.Model
    titre: str
    details: tuple[str, ...] = ()
    certain: bool = False   # même numéro RPPS, ou même nom, prénom et date de naissance
    proche: bool = False    # prénom identique ou proche (initiale, abréviation)
    raison: str = ""        # « même numéro RPPS », « prénom proche »… (affiché)


@dataclass(frozen=True)
class GenreFiche:
    """Un genre de fiche que l'assistant peut proposer (voir l'en-tête du module)."""

    code: str
    libelle: str                     # « contact », « patient »… (textes de l'écran)
    modele: type[models.Model]
    formulaire: Callable             # (data=None, initial=None) -> Form avec ses champs
    homonymes: Callable              # (valeurs: dict) -> list[Homonyme]
    creer: Callable                  # (form valide, utilisateur) -> objet créé
    rattacher: Callable              # (objet, cibles, utilisateur, cree) -> list[str]
    annonces: Callable               # (cibles, valeurs) -> list[str] : ce qui sera rattaché
    resume: Callable                 # (valeurs) -> str : une ligne lisible
    url: Callable                    # (objet) -> adresse de la fiche
    trouver: Callable | None = None  # (pk) -> objet actif ; défaut : modele.objects.actifs()
    # Texte de l'écran de relecture : ce que l'assistant a lu (une personne par défaut). Le
    # bouton « C'est cette personne » devient « C'est cet établissement » pour un lieu.
    texte_lu: str = "cette personne, absente du logiciel"

    def existant(self, pk):
        try:
            pk = int(pk)
        except (TypeError, ValueError):
            return None
        if self.trouver is not None:
            return self.trouver(pk)
        gestionnaire = self.modele._default_manager
        qs = gestionnaire.actifs() if hasattr(gestionnaire, "actifs") else gestionnaire.all()
        return qs.filter(pk=pk).first()


_genres: dict[str, GenreFiche] = {}


def enregistrer_genre(genre: GenreFiche) -> None:
    """Déclare un genre de fiche ; un nouvel appel avec le même code remplace."""
    _genres[genre.code] = genre


def genre_de(code: str) -> GenreFiche:
    try:
        return _genres[code]
    except KeyError:
        raise LookupError(f"Genre de fiche inconnu : « {code} ».") from None


def genre_ou_none(code) -> GenreFiche | None:
    return _genres.get(code) if isinstance(code, str) else None


# --- Comparaison des noms -----------------------------------------------------------------------


def prenom_proche(lu: str | None, connu: str | None) -> bool:
    """Prénoms identiques ou proches, sans accents ni casse : initiale (« A. » et
    « Alexis »), abréviation (« Alex »), petite faute de lecture. Faux si l'un manque."""
    a, b = cle(lu), cle(connu)
    if not a or not b:
        return False
    if a == b:
        return True
    a1, b1 = a.split()[0], b.split()[0]
    if (len(a1) == 1 or len(b1) == 1) and a1[0] == b1[0]:
        return True
    if min(len(a1), len(b1)) >= 3 and (a1.startswith(b1) or b1.startswith(a1)):
        return True
    return min(len(a1), len(b1)) >= 4 and SequenceMatcher(None, a1, b1).ratio() >= 0.8


def memes_noms(lu: str | None, connu: str | None) -> bool:
    """Même nom, sans accents ni casse ; un nom composé contient l'autre (« DUPONT » et
    « DUPONT-MARTIN »)."""
    mots_lus, mots_connus = set(cle(lu).split()), set(cle(connu).split())
    if not mots_lus or not mots_connus:
        return False
    return mots_lus <= mots_connus or mots_connus <= mots_lus


def _filtre_mots(nom: str, champ: str, gabarit: str) -> Q:
    filtre = Q(pk__in=[])
    for mot in cle(nom).split():
        if len(mot) >= 2:
            filtre |= Q(**{f"{champ}__contains": gabarit.format(mot)})
    return filtre


def _jjmmaaaa(jour) -> str:
    return jour.strftime("%d/%m/%Y") if jour else ""


def _date_iso(texte) -> date | None:
    try:
        return date.fromisoformat(str(texte or "").strip()[:10])
    except ValueError:
        return None


def _messages(form) -> list[str]:
    messages = []
    for nom, erreurs in form.errors.items():
        libelle = form.fields[nom].label if nom in form.fields else ""
        for erreur in erreurs:
            messages.append(f"{str(libelle).capitalize()} : {erreur}" if libelle else erreur)
    return messages


# --- Genre « contact » (médecin, IDEC, aidant…) ---------------------------------------------


class FicheContactForm(_Tactile, forms.ModelForm):
    """Relecture d'un contact lu par l'assistant : le minimum, modifiable au doigt."""

    rpps = forms.CharField(
        label="Numéro RPPS", max_length=20, required=False,
        help_text="Numéro à 11 chiffres d'un médecin (facultatif).")

    class Meta:
        model = Contact
        fields = ["type", "nom", "prenom", "telephone_portable", "telephone_fixe", "email",
                  "rpps"]
        labels = {"type": "Fonction", "nom": "Nom", "prenom": "Prénom",
                  "telephone_portable": "Téléphone portable", "telephone_fixe": "Téléphone fixe",
                  "email": "E-mail"}

    def clean_rpps(self):
        valeur = chiffres(self.cleaned_data.get("rpps"))
        if valeur and len(valeur) != 11:
            raise forms.ValidationError("Le numéro RPPS compte 11 chiffres.")
        return valeur

    def clean_nom(self):
        return (self.cleaned_data.get("nom") or "").strip()

    def clean_prenom(self):
        return (self.cleaned_data.get("prenom") or "").strip()


def _formulaire_contact(data=None, initial=None):
    return FicheContactForm(data=data, initial=initial, prefix="fiche")


def _details_contact(contact: Contact) -> tuple[str, ...]:
    details = [contact.get_type_display()]
    lieux = [str(l.lieu) for l in contact.rattachements.all()]
    if lieux:
        details.append("Rattaché(e) à : " + ", ".join(lieux[:3])
                       + (f" et {len(lieux) - 3} autre(s)" if len(lieux) > 3 else ""))
    if contact.ville:
        details.append(f"Ville : {contact.ville}")
    numeros = textes_telephones(contact)
    if numeros:
        details.append(("Téléphone : " if len(numeros) == 1 else "Téléphones : ")
                       + ", ".join(numeros[:3]))
    if contact.email:
        details.append(f"E-mail : {contact.email}")
    if contact.rpps:
        details.append(f"RPPS : {contact.rpps}")
    return tuple(details)


def _titre_contact(contact: Contact) -> str:
    return f"Dr {contact}" if contact.type == TypeContact.MEDECIN else str(contact)


def homonymes_contact(valeurs: dict) -> list[Homonyme]:
    """Contacts actifs qui pourraient être la personne lue : même RPPS (certain), puis même
    nom sans accents ni casse (prénom proche d'abord). Un médecin d'un autre RPPS est
    écarté : c'est une autre personne."""
    nom, prenom = str(valeurs.get("nom") or ""), str(valeurs.get("prenom") or "")
    rpps = chiffres(valeurs.get("rpps"))
    rpps = rpps if len(rpps) == 11 else ""
    # Même numéro de téléphone (l'un de ceux de la fiche, D124) : homonyme proposé, pas
    # certain (un standard d'EHPAD est partagé par plusieurs personnes).
    lus = [valeurs.get(c) for c in ("telephone_portable", "telephone_fixe",
                                    "telephone_secretariat", "telephone")]
    par_numero = {c.pk for numero in lus if numero for c in contacts_du_numero(numero)}
    lieux_actifs = Prefetch("rattachements", queryset=ContactLieu.objects.filter(
        archive_le__isnull=True, lieu__archive_le__isnull=True).select_related("lieu"))
    actifs = Contact.objects.actifs().prefetch_related(lieux_actifs)
    trouves: dict[int, Homonyme] = {}
    if rpps:
        for contact in actifs.filter(rpps=rpps).order_by("pk"):
            trouves[contact.pk] = Homonyme(contact, _titre_contact(contact),
                                           _details_contact(contact), certain=True,
                                           proche=True, raison="même numéro RPPS")
    if cle(nom):
        for contact in (actifs.filter(_filtre_mots(nom, "cle_rapprochement", "|{}"))
                        .order_by("nom", "prenom", "pk")[:RECHERCHE_MAX]):
            if contact.pk in trouves or not memes_noms(nom, contact.nom):
                continue
            if rpps and contact.rpps and contact.rpps != rpps:
                continue
            proche = prenom_proche(prenom, contact.prenom)
            if proche and cle(prenom) == cle(contact.prenom):
                raison = "même nom et même prénom"
            elif proche:
                raison = "même nom, prénom proche"
            else:
                raison = "même nom"
            trouves[contact.pk] = Homonyme(contact, _titre_contact(contact),
                                           _details_contact(contact), proche=proche,
                                           raison=raison)
    for contact in actifs.filter(pk__in=par_numero - set(trouves)).order_by("pk"):
        if rpps and contact.rpps and contact.rpps != rpps:
            continue
        trouves[contact.pk] = Homonyme(contact, _titre_contact(contact),
                                       _details_contact(contact),
                                       proche=memes_noms(nom, contact.nom),
                                       raison="même téléphone")
    return sorted(trouves.values(), key=lambda h: (
        not h.certain, not h.proche, h.objet.type != valeurs.get("type"),
        cle(h.objet.nom), cle(h.objet.prenom), h.objet.pk))[:HOMONYMES_MAX]


def creer_contact(form: FicheContactForm, utilisateur) -> Contact:
    from .forms import doublons_probables

    contact = form.save(commit=False)
    contact.full_clean()
    doublons = [d for d in doublons_probables(contact) if d.archive_le is None]
    contact.save()
    tracer("creation", contact, utilisateur=utilisateur, doublon_signale=bool(doublons),
           source="assistant")
    return contact


def _lieu(cibles) -> Lieu | None:
    pk = cibles.get("lieu")
    return Lieu.objects.actifs().filter(pk=pk).first() if pk else None


def _patient(cibles) -> Patient | None:
    pk = cibles.get("patient")
    return Patient.objects.actifs().filter(pk=pk).first() if pk else None


def _ordonnance(cibles):
    from apps.ordonnances.models import Ordonnance

    pk = cibles.get("ordonnance")
    return Ordonnance.objects.filter(pk=pk).first() if pk else None


def _demande(cibles):
    from apps.actes.models import Demande

    pk = cibles.get("demande")
    return Demande.objects.filter(pk=pk).first() if pk else None


FAMILLE = (TypeContact.AIDANT, TypeContact.TUTEUR_CURATEUR)


def _rattacher_au_lieu(contact: Contact, lieu: Lieu | None) -> bool:
    """Règle de la création rapide d'un demandeur (``apps.actes.demandes.creer_demandeur``) :
    un professionnel est rattaché à l'établissement ; un aidant ou un tuteur seulement à un
    domicile. # DÉCISION PROVISOIRE : un médecin n'est pas rattaché à un domicile
    individuel (le domicile d'un patient n'est pas son lieu d'exercice)."""
    if lieu is None:
        return False
    if contact.type in FAMILLE:
        return lieu.type == TypeLieu.DOMICILE
    return not (contact.type == TypeContact.MEDECIN and lieu.type == TypeLieu.DOMICILE)


def rattacher_contact(contact: Contact, cibles: dict, utilisateur, cree: bool) -> list[str]:
    """Rattache le contact relu : à l'établissement (lien contact–lieu) ; au patient
    (médecin → médecin traitant et prescripteur habituel s'ils sont vides ; aidant ou
    tuteur → contact du patient) ; à l'ordonnance (médecin → prescripteur, s'il n'y en a
    pas) ; à la demande de bilan (demandeur, s'il n'y en a pas). Rend les phrases à
    afficher (jamais journalisées)."""
    faits: list[str] = []
    lieu, patient = _lieu(cibles), _patient(cibles)
    if _rattacher_au_lieu(contact, lieu):
        lien, nouveau = ContactLieu.objects.get_or_create(contact=contact, lieu=lieu)
        if nouveau:
            tracer("rattachement", lieu, utilisateur=utilisateur, contact_id=contact.pk,
                   source="assistant")
            faits.append(f"rattaché(e) à l'établissement {lieu}")
    if patient is not None and contact.type == TypeContact.MEDECIN:
        for champ, texte in (("medecin_traitant", "médecin traitant"),
                             ("prescripteur_habituel", "prescripteur habituel")):
            if getattr(patient, f"{champ}_id") is None:
                setattr(patient, champ, contact)
                patient.save(update_fields=[champ, "modifie_le"])
                tracer("modification", patient, utilisateur=utilisateur, champ=champ,
                       source="assistant")
                faits.append(f"{texte} de {patient.reference}")
    elif patient is not None and contact.type in FAMILLE:
        role = (RoleContact.REPRESENTANT_LEGAL if contact.type == TypeContact.TUTEUR_CURATEUR
                else RoleContact.AIDANT)
        lien, nouveau = ContactPatient.objects.get_or_create(patient=patient, contact=contact,
                                                             role=role)
        if nouveau:
            tracer("lien_contact", patient, utilisateur=utilisateur, lien_id=lien.pk,
                   role=role, source="assistant")
            faits.append(f"{lien.get_role_display().lower()} de {patient.reference}")
    ordonnance = _ordonnance(cibles)
    if ordonnance is not None and contact.type == TypeContact.MEDECIN:
        if ordonnance.prescripteur_id is None:
            from apps.ordonnances import services as services_ordonnances

            services_ordonnances.enregistrer_case(ordonnance, "prescripteur", contact,
                                                  utilisateur)
            faits.append("prescripteur de l'ordonnance")
        elif ordonnance.prescripteur_id != contact.pk:
            faits.append("l'ordonnance avait déjà un prescripteur : il n'a pas changé")
    demande = _demande(cibles)
    if demande is not None:
        if demande.demandeur_id is None and demande.ouverte:
            demande.demandeur = contact
            demande.save(update_fields=["demandeur", "modifie_le"])
            tracer("demande_demandeur", demande, utilisateur=utilisateur, contact=contact.pk,
                   source="assistant")
            faits.append(f"demandeur de la demande de bilan du {_jjmmaaaa(demande.date)}")
        elif demande.demandeur_id not in (None, contact.pk):
            faits.append("la demande de bilan avait déjà un demandeur : il n'a pas changé")
    return faits


def _annonces_contact(cibles: dict, valeurs: dict) -> list[str]:
    annonces = []
    lieu, patient = _lieu(cibles), _patient(cibles)
    if lieu is not None:
        annonces.append(f"Établissement : {lieu} (sauf pour un aidant ou un tuteur, rattaché "
                        "au patient)")
    if patient is not None:
        annonces.append(f"Patient : {patient.reference} — un médecin devient son médecin "
                        "traitant et son prescripteur habituel s'ils ne sont pas encore "
                        "renseignés ; un aidant ou un tuteur devient son contact")
    ordonnance = _ordonnance(cibles)
    if ordonnance is not None:
        jour = f" du {_jjmmaaaa(ordonnance.date_ordonnance)}" if ordonnance.date_ordonnance else ""
        annonces.append(f"Ordonnance{jour} : le médecin en devient le prescripteur s'il "
                        "n'y en a pas encore")
    demande = _demande(cibles)
    if demande is not None:
        annonces.append(f"Demande de bilan du {_jjmmaaaa(demande.date)} : la personne en "
                        "devient le demandeur s'il n'y en a pas encore")
    return annonces


def _resume_contact(valeurs: dict) -> str:
    nom = str(valeurs.get("nom") or "").strip()
    prenom = str(valeurs.get("prenom") or "").strip()
    if valeurs.get("type") == TypeContact.MEDECIN:
        texte = "Dr " + " ".join(x for x in (prenom, nom.upper()) if x)
    else:
        texte = " ".join(x for x in (nom.upper(), prenom) if x)
        fonction = dict(TypeContact.choices).get(valeurs.get("type"))
        if fonction and valeurs.get("type") != TypeContact.AUTRE:
            texte += f" ({fonction})"
    return texte


GENRE_CONTACT = GenreFiche(
    code="contact", libelle="contact", modele=Contact, formulaire=_formulaire_contact,
    homonymes=homonymes_contact, creer=creer_contact, rattacher=rattacher_contact,
    annonces=_annonces_contact, resume=_resume_contact,
    url=lambda contact: reverse("referentiels:contact", args=[contact.pk]))


# --- Genre « patient » --------------------------------------------------------------------------


class FichePatientForm(CreationPatientForm):
    """Relecture d'un patient lu par l'assistant (création rapide habituelle)."""

    class Meta(CreationPatientForm.Meta):
        fields = ["nom", "prenom", "date_naissance", "lieu_de_vie"]
        labels = {"nom": "Nom", "prenom": "Prénom", "date_naissance": "Date de naissance",
                  "lieu_de_vie": "Lieu de vie"}


def _formulaire_patient(data=None, initial=None):
    return FichePatientForm(data=data, initial=initial, prefix="fiche")


def _details_patient(patient: Patient) -> tuple[str, ...]:
    details = [f"Né(e) le {_jjmmaaaa(patient.date_naissance)}" if patient.date_naissance
               else "Date de naissance inconnue"]
    lieu = patient.lieu_de_vie
    details.append(f"Vit à : {lieu}" + (f" ({lieu.ville})" if lieu.ville else ""))
    if patient.est_decede:
        details.append("Décédé(e)")
    return tuple(details)


def homonymes_patient(valeurs: dict) -> list[Homonyme]:
    """Patients actifs de même nom (sans accents ni casse) : même prénom et même date de
    naissance = certain ; prénom proche ensuite ; une autre date de naissance est dite."""
    nom, prenom = str(valeurs.get("nom") or ""), str(valeurs.get("prenom") or "")
    naissance = _date_iso(valeurs.get("date_naissance"))
    if not cle(nom):
        return []
    trouves = []
    for patient in (Patient.objects.actifs().select_related("lieu_de_vie")
                    .filter(_filtre_mots(nom, "cle_rapprochement", "{}"))
                    .order_by("nom", "prenom", "pk")[:RECHERCHE_MAX]):
        if not memes_noms(nom, patient.nom):
            continue
        proche = prenom_proche(prenom, patient.prenom)
        meme_prenom = bool(cle(prenom)) and cle(prenom) == cle(patient.prenom)
        autre_naissance = bool(naissance and patient.date_naissance
                               and naissance != patient.date_naissance)
        certain = bool(meme_prenom and naissance and naissance == patient.date_naissance)
        if certain:
            raison = "même nom, prénom et date de naissance"
        elif autre_naissance:
            raison = "même nom, autre date de naissance"
        elif meme_prenom:
            raison = "même nom et même prénom"
        elif proche:
            raison = "même nom, prénom proche"
        else:
            raison = "même nom"
        trouves.append(Homonyme(patient, patient.reference, _details_patient(patient),
                                certain=certain, proche=proche and not autre_naissance,
                                raison=raison))
    return sorted(trouves, key=lambda h: (not h.certain, not h.proche, cle(h.objet.nom),
                                          cle(h.objet.prenom), h.objet.pk))[:HOMONYMES_MAX]


def creer_patient(form: FichePatientForm, utilisateur) -> Patient:
    patient = form.save(commit=False)
    patient.full_clean()
    patient.save()
    tracer("creation", patient, utilisateur=utilisateur, source="assistant")
    return patient


def rattacher_patient(patient: Patient, cibles: dict, utilisateur, cree: bool) -> list[str]:
    """Le patient relu devient le patient de la demande de bilan (si elle n'en a pas). Son
    lieu de vie vient du formulaire (l'établissement de la demande, proposé d'office) ; une
    fiche existante garde le sien."""
    from apps.actes import demandes as services_demandes

    faits: list[str] = []
    if cree:
        faits.append(f"lieu de vie : {patient.lieu_de_vie}")
    demande = _demande(cibles)
    if demande is not None:
        if demande.patient_id is None and demande.ouverte:
            try:
                services_demandes.identifier_patient(demande, patient, utilisateur)
            except (services_demandes.DemandeInvalide, ValidationError) as erreur:
                messages = getattr(erreur, "messages", None) or [str(erreur)]
                raise ValidationError(messages) from None
            faits.append(f"patient de la demande de bilan du {_jjmmaaaa(demande.date)}")
        elif demande.patient_id not in (None, patient.pk):
            faits.append("la demande de bilan avait déjà un patient : il n'a pas changé")
    return faits


def _annonces_patient(cibles: dict, valeurs: dict) -> list[str]:
    annonces = []
    lieu = _lieu(cibles)
    if lieu is not None:
        annonces.append(f"Lieu de vie proposé : {lieu}")
    demande = _demande(cibles)
    if demande is not None:
        annonces.append(f"Demande de bilan du {_jjmmaaaa(demande.date)} : la fiche en devient "
                        "le patient")
    return annonces


def _resume_patient(valeurs: dict) -> str:
    nom = str(valeurs.get("nom") or "").strip()
    prenom = str(valeurs.get("prenom") or "").strip()
    texte = " ".join(x for x in (nom.upper(), prenom) if x)
    naissance = _date_iso(valeurs.get("date_naissance"))
    return texte + (f", né(e) le {_jjmmaaaa(naissance)}" if naissance else "")


GENRE_PATIENT = GenreFiche(
    code="patient", libelle="patient", modele=Patient, formulaire=_formulaire_patient,
    homonymes=homonymes_patient, creer=creer_patient, rattacher=rattacher_patient,
    annonces=_annonces_patient, resume=_resume_patient,
    url=lambda patient: reverse("referentiels:patient", args=[patient.pk]),
    texte_lu="ce patient, absent du logiciel")


# --- Genre « lieu » (établissement lu dans un message reçu, décision D75) ------------------------

# Mots trop généraux pour distinguer deux établissements (mêmes que apps.actes.ia).
MOTS_GENERIQUES_LIEU = frozenset("""
residence ehpad maison retraite de du des la le les l d et en a au aux foyer logement
centre site etablissement ehpa usld accueil clinique
""".split())


class FicheLieuForm(_Tactile, forms.Form):
    """Relecture d'un établissement lu par l'assistant : le minimum ; le reste de la fiche
    (adresse, kilomètres, mode de facturation) se complète ensuite sur la fiche."""

    nom = forms.CharField(label="Nom de l'établissement", max_length=200)
    type = forms.ChoiceField(label="Type", choices=TypeLieu.choices, initial=TypeLieu.AUTRE)
    telephone = forms.CharField(label="Téléphone", max_length=30, required=False)
    email = forms.EmailField(label="E-mail", required=False)
    ville = forms.CharField(label="Ville", max_length=120, required=False)

    def clean_nom(self):
        nom = " ".join((self.cleaned_data.get("nom") or "").split())
        if not nom:
            raise forms.ValidationError("Indiquez le nom de l'établissement.")
        return nom


def _formulaire_lieu(data=None, initial=None):
    return FicheLieuForm(data=data, initial=initial, prefix="fiche")


def mots_du_lieu(texte: str | None) -> set[str]:
    return {m for m in cle(texte).split() if m not in MOTS_GENERIQUES_LIEU and len(m) > 1}


def _details_lieu(lieu: Lieu) -> tuple[str, ...]:
    details = [lieu.get_type_display()]
    ville = " ".join(x for x in (lieu.code_postal, lieu.ville) if x and x != "00000")
    if ville:
        details.append(f"Ville : {ville}")
    numeros = textes_telephones(lieu)
    if numeros:
        details.append(("Téléphone : " if len(numeros) == 1 else "Téléphones : ")
                       + ", ".join(numeros[:3]))
    if lieu.email:
        details.append(f"E-mail : {lieu.email}")
    return tuple(details)


def homonymes_lieu(valeurs: dict) -> list[Homonyme]:
    """Établissements actifs au nom proche : même nom sans accents ni casse (certain), mêmes
    mots distinctifs (« Les Exemples » et « EHPAD Les Exemples »), ou un mot distinctif en
    commun. Même téléphone : certain."""
    nom = str(valeurs.get("nom") or "")
    lus = mots_du_lieu(nom)
    # Même numéro : principal ou l'un des « Autres numéros » de la fiche (D124).
    par_numero = {l.pk for l in lieux_du_numero(valeurs.get("telephone"))} \
        if valeurs.get("telephone") else set()
    trouves = []
    for lieu in Lieu.objects.actifs().exclude(type=TypeLieu.DOMICILE).order_by(
            "nom_affichage", "pk")[:2000]:
        siens = mots_du_lieu(lieu.nom_affichage) | mots_du_lieu(lieu.nom_simple)
        meme_nom = bool(cle(nom)) and cle(nom) in (cle(lieu.nom_affichage), cle(lieu.nom_simple))
        meme_telephone = lieu.pk in par_numero
        communs = lus & siens
        if not (meme_nom or meme_telephone or communs):
            continue
        memes_mots = bool(lus) and lus == siens
        if meme_nom:
            raison = "même nom"
        elif meme_telephone:
            raison = "même téléphone"
        elif memes_mots:
            raison = "mêmes mots dans le nom"
        else:
            raison = "nom proche"
        trouves.append(Homonyme(lieu, str(lieu), _details_lieu(lieu),
                                certain=meme_nom or meme_telephone,
                                proche=memes_mots, raison=raison))
    return sorted(trouves, key=lambda h: (not h.certain, not h.proche, cle(str(h.objet)),
                                          h.objet.pk))[:HOMONYMES_MAX]


def creer_lieu(form: FicheLieuForm, utilisateur) -> Lieu:
    donnees = form.cleaned_data
    lieu = Lieu(nom_affichage=donnees["nom"], type=donnees["type"],
                telephone=(donnees.get("telephone") or "").strip(),
                email=(donnees.get("email") or "").strip(),
                ville=(donnees.get("ville") or "").strip())
    lieu.full_clean()
    lieu.save()
    tracer("creation", lieu, utilisateur=utilisateur, source="assistant")
    return lieu


def rattacher_lieu(lieu: Lieu, cibles: dict, utilisateur, cree: bool) -> list[str]:
    """Rien à rattacher ici : la suite (demandes de bilan du message reçu) est faite par la
    boîte de réception, appelée pour la cible « message » (voir ``accepter``)."""
    return ["fiche créée : complétez l'adresse, les kilomètres et le mode de facturation"] \
        if cree else []


def _annonces_lieu(cibles: dict, valeurs: dict) -> list[str]:
    if cibles.get("message"):
        return ["Les demandes de bilan du message reçu seront créées pour cet établissement"]
    return []


def _resume_lieu(valeurs: dict) -> str:
    nom = str(valeurs.get("nom") or "").strip()
    telephone = str(valeurs.get("telephone") or "").strip()
    return nom + (f" (tél. {telephone})" if telephone else "")


GENRE_LIEU = GenreFiche(
    code="lieu", libelle="établissement", modele=Lieu, formulaire=_formulaire_lieu,
    homonymes=homonymes_lieu, creer=creer_lieu, rattacher=rattacher_lieu,
    annonces=_annonces_lieu, resume=_resume_lieu,
    url=lambda lieu: reverse("referentiels:lieu", args=[lieu.pk]),
    texte_lu="cet établissement, que le logiciel ne reconnaît pas avec certitude")

enregistrer_genre(GENRE_CONTACT)
enregistrer_genre(GENRE_PATIENT)
enregistrer_genre(GENRE_LIEU)


# --- Dépôt d'une fiche à relire ---------------------------------------------------------------


def _reference(objet) -> tuple[str, int | None]:
    if objet is None:
        return "", None
    return objet._meta.label_lower, objet.pk


def _utilisateur(utilisateur):
    return utilisateur if getattr(utilisateur, "is_authenticated", False) else None


def _texte(valeur) -> str:
    if valeur is None:
        return ""
    if isinstance(valeur, date):
        return valeur.isoformat()
    if isinstance(valeur, models.Model):
        return str(valeur.pk)
    return str(valeur).strip()


def _cibles_propres(cibles) -> dict[str, int]:
    propres = {}
    for nom, valeur in (cibles or {}).items():
        if nom not in CIBLES or valeur in (None, ""):
            continue
        if isinstance(valeur, models.Model):
            valeur = valeur.pk
        try:
            propres[nom] = int(valeur)
        except (TypeError, ValueError):
            continue
    return propres


def _ouvertes(reference: tuple | None = None, role: str | None = None):
    """Fiches à relire ouvertes ; `reference` : (objet_type, objet_id) de l'élément
    (("", None) : les fiches sans élément) ; None : toutes."""
    qs = Proposition.objects.filter(demande__competence=CODE,
                                    statut=StatutProposition.PROPOSEE)
    if reference is not None:
        objet_type, objet_id = reference
        qs = qs.filter(objet_type=objet_type, objet_id=objet_id)
    if role:
        qs = qs.filter(champ__startswith=PREFIXE_CHAMP, champ__endswith=f":{role}")
    return qs


def retirer(objet, role: str, *, utilisateur=None) -> int:
    """Les fiches à relire encore ouvertes de cet objet pour ce rôle passent « périmées »
    (gardées, jamais supprimées). Rend leur nombre."""
    n = _ouvertes(_reference(objet), role).update(statut=StatutProposition.PERIMEE,
                                      decidee_le=horloge.maintenant())
    if n:
        objet_type, objet_id = _reference(objet)
        tracer("ia_fiche_retiree", objet, utilisateur=utilisateur, role=role, propositions=n)
        logger.info("fiche_a_relire objet=%s#%s role=%s perimees=%d", objet_type or "-",
                    objet_id if objet_id is not None else "-", role, n)
    return n


def proposer(genre: str, valeurs: dict, *, objet=None, cibles: dict | None = None,
             role: str = "", explication: str = "", libelle: str = "",
             origine: DemandeIA | None = None, utilisateur=None) -> Proposition:
    """Dépose une fiche à relire (voir l'en-tête du module). Une fiche encore ouverte du
    même objet et du même rôle est remplacée (périmée). N'écrit aucune donnée métier."""
    g = genre_de(genre)
    role = (role or g.code).replace(":", "_")[:40]
    propres = {nom: _texte(valeur) for nom, valeur in (valeurs or {}).items()
               if isinstance(nom, str)}
    objet_type, objet_id = _reference(objet)
    instant = horloge.maintenant()
    with transaction.atomic():
        retirer(objet, role, utilisateur=utilisateur)
        demande = DemandeIA.objects.create(
            competence=CODE, objet_type=objet_type, objet_id=objet_id,
            entree={"genre": g.code, "role": role,
                    "origine": origine.pk if origine is not None else None},
            statut=StatutDemande.TERMINEE, cree_le=instant, debut_le=instant, fin_le=instant,
            duree_ms=0, resultat={"propositions": 1},
            simulee=bool(getattr(origine, "simulee", False)),
            cree_par=_utilisateur(utilisateur))
        proposition = Proposition.objects.create(
            demande=demande, objet_type=objet_type, objet_id=objet_id,
            champ=f"{PREFIXE_CHAMP}{g.code}:{role}"[:100],
            libelle=(libelle or f"Fiche à relire : {g.libelle}")[:200],
            valeur={"genre": g.code, "role": role, "valeurs": propres,
                    "cibles": _cibles_propres(cibles)},
            valeur_affichee=(g.resume(propres) or "")[:500],
            explication=(explication or "")[:300], cree_le=instant)
        tracer("ia_fiche_proposee", objet, utilisateur=utilisateur, genre=g.code, role=role,
               proposition=proposition.pk,
               origine=origine.pk if origine is not None else None)
    logger.info("fiche_a_relire proposee proposition=%s genre=%s role=%s", proposition.pk,
                g.code, role)
    return proposition


# --- Lecture d'une fiche à relire (écran) -----------------------------------------------------


@dataclass
class FicheARelire:
    """Ce que l'écran de relecture affiche pour une proposition."""

    proposition: Proposition
    genre: GenreFiche
    valeurs: dict
    cibles: dict
    role: str
    annonces: list[str] = field(default_factory=list)


def lire(proposition: Proposition) -> FicheARelire:
    """La fiche à relire d'une proposition ; LookupError si elle est illisible."""
    donnees = proposition.valeur if isinstance(proposition.valeur, dict) else {}
    g = genre_ou_none(donnees.get("genre"))
    if g is None:
        raise LookupError("genre inconnu")
    valeurs = donnees.get("valeurs") if isinstance(donnees.get("valeurs"), dict) else {}
    cibles = _cibles_propres(donnees.get("cibles"))
    return FicheARelire(proposition=proposition, genre=g, valeurs=dict(valeurs),
                        cibles=cibles, role=str(donnees.get("role") or g.code))


def initial(fiche: FicheARelire) -> dict:
    """Valeurs de départ du formulaire de relecture : ce que l'assistant a lu ; pour un
    patient, le lieu de vie proposé est l'établissement visé."""
    depart = {nom: valeur for nom, valeur in fiche.valeurs.items() if valeur not in (None, "")}
    if fiche.genre.code == "patient" and "lieu_de_vie" not in depart and fiche.cibles.get("lieu"):
        depart["lieu_de_vie"] = fiche.cibles["lieu"]
    return depart


def valeurs_postees(fiche: FicheARelire, form) -> dict:
    """Valeurs relues, en texte, à partir d'un formulaire valide (pour la proposition)."""
    return {nom: _texte(form.cleaned_data.get(nom)) for nom in form.fields}


# --- Acceptation (seulement depuis l'écran de relecture) ----------------------------------------


def accepter(proposition: Proposition, utilisateur, valeur) -> None:
    """Fonction `accepter` de la compétence. `valeur` vient de l'écran de relecture :
    {"geste": "creer", "valeurs": {…}} ou {"geste": "reprendre", "id": pk}. Crée (ou
    reprend) la fiche, puis la rattache aux cibles. Lève ValidationError (message simple)."""
    if not isinstance(valeur, dict) or valeur.get("geste") not in (GESTE_CREER,
                                                                    GESTE_REPRENDRE):
        raise ValidationError(MESSAGE_RELIRE)
    try:
        fiche = lire(proposition)
    except LookupError:
        raise ValidationError(MESSAGE_ILLISIBLE) from None
    g = fiche.genre
    if valeur["geste"] == GESTE_CREER:
        donnees = valeur.get("valeurs") if isinstance(valeur.get("valeurs"), dict) else {}
        form = g.formulaire(data={f"fiche-{nom}": v for nom, v in donnees.items()})
        if not form.is_valid():
            raise ValidationError(_messages(form))
        objet = g.creer(form, utilisateur)
        cree = True
    else:
        objet = g.existant(valeur.get("id"))
        if objet is None:
            raise ValidationError(MESSAGE_DISPARUE)
        cree = False
    faits = g.rattacher(objet, fiche.cibles, utilisateur, cree)
    if fiche.cibles.get("message"):
        # Fiche lue dans un message de la boîte de réception (D75) : la boîte poursuit
        # (demandes créées pour l'établissement choisi, demandeur posé sur chacune).
        from apps.assistant import boite

        faits += boite.fiche_relue(fiche.cibles["message"], g.code, objet, utilisateur, cree)
    tracer("ia_fiche_relue", objet, utilisateur=utilisateur, genre=g.code, role=fiche.role,
           geste=valeur["geste"], proposition=proposition.pk, rattachements=len(faits))
    logger.info("fiche_a_relire relue proposition=%s geste=%s", proposition.pk, valeur["geste"])
    # Lus par la vue (même objet Python que celui passé à services.accepter).
    proposition.fiche = objet
    proposition.fiche_creee = cree
    proposition.rattachements = faits


# --- Compétence ---------------------------------------------------------------------------------


def _preparer(demande):
    raise ErreurDefinitive("Une fiche à relire ne se demande pas à l'assistant : elle est "
                           "déposée par une autre lecture.")


def _interpreter(demande, reponse):
    return []


def titre_objet(objet) -> str:
    """Titre de l'élément où la fiche s'affiche (écran « À vérifier »)."""
    label = objet._meta.label_lower
    if label == "ordonnances.ordonnance":
        jour = objet.date_ordonnance
        return f"Ordonnance de {objet.patient}" + (f" du {_jjmmaaaa(jour)}" if jour else "")
    if label == "actes.demande":
        return (f"Demande de bilan du {_jjmmaaaa(objet.date)} — "
                f"{objet.designation_patient}")
    if label == "assistant.messagerecu":
        from django.utils import timezone

        return f"Message reçu le {_jjmmaaaa(timezone.localtime(objet.recu_le).date())}"
    return f"Fiche à relire — {objet}"


ADRESSES_OBJET = {
    "ordonnances.ordonnance": "ordonnances:fiche",
    "actes.demande": "actes:demande",
    "assistant.messagerecu": "assistant:message",
    "referentiels.patient": "referentiels:patient",
    "referentiels.contact": "referentiels:contact",
    "referentiels.lieu": "referentiels:lieu",
}


def url_objet(objet) -> str:
    """Écran de l'élément où la fiche s'affiche (« Ouvrir »), ou « »."""
    if objet is None:
        return reverse("referentiels:fiches_a_relire")
    nom = ADRESSES_OBJET.get(objet._meta.label_lower)
    if nom is None:
        return ""
    try:
        return reverse(nom, args=[objet.pk])
    except NoReverseMatch:
        return ""


def url_relecture(proposition: Proposition) -> str:
    return reverse("referentiels:fiche_a_relire", args=[proposition.pk])


def url_retour(proposition: Proposition) -> str:
    """Après la relecture : l'élément d'origine (ordonnance, demande…), sinon la liste des
    fiches à relire."""
    objet = proposition.objet()
    return (url_objet(objet) if objet is not None else "") \
        or reverse("referentiels:fiches_a_relire")


def ouvertes(*, objet_type: str | None = None, objet=None):
    """Fiches à relire encore ouvertes (les plus anciennes d'abord)."""
    qs = _ouvertes(_reference(objet) if objet is not None else None).select_related("demande")
    if objet_type:
        qs = qs.filter(objet_type=objet_type)
    return qs.order_by("cree_le", "id")


COMPETENCE = Competence(
    code=CODE, libelle=LIBELLE, preparer=_preparer, interpreter=_interpreter,
    accepter=accepter, presentation="propre", titre_objet=titre_objet, url_objet=url_objet,
    relecture=url_relecture,
    description=("Quand l'assistant lit une personne absente du logiciel (médecin, "
                 "personne qui écrit, patient), il prépare sa fiche ; vous la relisez, "
                 "voyez les homonymes, puis la créez ou choisissez la fiche existante."))
