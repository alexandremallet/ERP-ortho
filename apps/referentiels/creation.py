"""Création d'une fiche (lieu, patient, contact) : une seule règle pour la page
« Nouveau … », les créations rapides des fiches lieu et patient, et la fenêtre « + » posée
à côté des recherches (décision D101, ``ajout_rapide.py``).

Étapes, toujours dans cet ordre :
1. le formulaire est valide ;
2. homonymes (« Existe peut-être déjà ») : rien n'est créé tant que l'utilisateur n'a pas
   répondu « Créer quand même » (``creer_quand_meme=1``) ;
3. patient dont le lieu de vie facture plusieurs entités (EHPAD et SMR, décision D12) :
   rien n'est créé tant que l'entité n'est pas choisie (champ ``entite``) ;
4. création, trace au journal d'audit, puis l'action liée (lier au patient, rattacher au
   lieu…) dans la même transaction.

Aucun message à l'utilisateur ici : chaque écran annonce le résultat à sa façon.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from django.db import transaction

from apps.socle.journal import tracer

from .forms import doublons_probables, entite_postee, entites_a_choisir
from .models import Contact, ContactLieu, ContactPatient, Lieu, Patient, RoleContact

logger = logging.getLogger("ortho.referentiels")


@dataclass
class ResultatCreation:
    """``objet`` : la fiche créée (None si rien n'est créé). ``doublons`` : homonymes
    trouvés. ``entites`` : entités entre lesquelles choisir avant de créer (D12)."""

    objet: object | None = None
    doublons: list = field(default_factory=list)
    entites: list = field(default_factory=list)

    @property
    def cree(self) -> bool:
        return self.objet is not None


def creer_fiche(form, donnees, utilisateur, *,
                apres: Callable[[object], None] | None = None,
                **trace) -> ResultatCreation:
    """Crée la fiche du formulaire ``form`` (déjà lié à ``donnees``) en suivant les étapes
    du module. ``apres(objet)`` s'exécute dans la même transaction. ``trace`` : détails
    ajoutés à la ligne « creation » du journal (par exemple ``origine="ajout_rapide"``)."""
    if not form.is_valid():
        return ResultatCreation()
    doublons = list(doublons_probables(form.instance)[:10])
    if doublons and str(donnees.get("creer_quand_meme") or "") != "1":
        return ResultatCreation(doublons=doublons)
    entite = None
    if isinstance(form.instance, Patient):
        lieu = form.cleaned_data.get("lieu_de_vie")
        entites = entites_a_choisir(form.instance, lieu) if lieu is not None else []
        if entites:
            entite = entite_postee(donnees, lieu)
            if entite is None:
                return ResultatCreation(doublons=doublons, entites=entites)
            form.instance.entite_facturation = entite
    with transaction.atomic():
        objet = form.save()
        tracer("creation", objet, utilisateur=utilisateur, doublon_signale=bool(doublons),
               **trace)
        if entite is not None:
            tracer("patient_entite", objet, utilisateur=utilisateur, entite=entite.pk)
        if apres is not None:
            apres(objet)
    logger.info("creation objet=%s#%s", objet._meta.label_lower, objet.pk)
    return ResultatCreation(objet=objet, doublons=doublons)


# --- Actions liées à une fiche créée ou choisie -----------------------------------------


def lier_contact_patient(patient: Patient, contact: Contact, role: str,
                         utilisateur=None) -> tuple[ContactPatient, bool]:
    """Donne à ``contact`` le rôle ``role`` auprès du patient. Rend (lien, déjà présent).

    Un lien retiré auparavant est rétabli (unicité patient, contact, rôle). Le premier
    payeur ajouté devient le payeur par défaut (DÉCISION PROVISOIRE déjà en place)."""
    lien = ContactPatient.objects.filter(patient=patient, contact=contact, role=role).first()
    if lien is not None and lien.archive_le is None:
        return lien, True
    with transaction.atomic():
        sans_payeur = not patient.liens_contacts.filter(
            payeur_par_defaut=True, archive_le__isnull=True).exists()
        if lien is not None:
            lien.archive_le = None
            lien.save(update_fields=["archive_le"])
        else:
            lien = ContactPatient.objects.create(patient=patient, contact=contact, role=role)
        tracer("lien_contact", patient, utilisateur=utilisateur, lien_id=lien.pk, role=role)
        if role == RoleContact.PAYEUR and sans_payeur:
            lien.definir_payeur_par_defaut()
    return lien, False


def rattacher_contact_lieu(lieu: Lieu, contact: Contact, fonction: str = "",
                           utilisateur=None) -> tuple[ContactLieu, bool]:
    """Rattache ``contact`` au lieu. Rend (rattachement, créé)."""
    lien, cree = ContactLieu.objects.get_or_create(contact=contact, lieu=lieu,
                                                   defaults={"fonction": fonction})
    if cree:
        tracer("rattachement", lieu, utilisateur=utilisateur, contact_id=contact.pk)
    return lien, cree
