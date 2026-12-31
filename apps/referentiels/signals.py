"""Signaux des référentiels : revérifier les coordonnées dès qu'un contact, un lien
contact-patient ou un patient change (y compris par l'édition en ligne)."""
from django.db.models.signals import post_save, pre_save

from . import coordonnees
from .models import Contact, ContactPatient, NumeroTelephone, Patient

_UID = "referentiels.coordonnees."


def _contact_enregistre(sender, instance, raw=False, **kwargs):
    if not raw:
        coordonnees.verifier_contact(instance)


def _lien_enregistre(sender, instance, raw=False, **kwargs):
    if not raw:
        coordonnees.verifier_contact(Contact.objects.filter(pk=instance.contact_id).first())


def _numero_enregistre(sender, instance, raw=False, **kwargs):
    """Un autre numéro ajouté, retiré ou remis (D124) : un portable compte pour la tâche
    « Trouver le téléphone ou l'e-mail »."""
    if not raw and instance.contact_id:
        coordonnees.verifier_contact(Contact.objects.filter(pk=instance.contact_id).first())


def _patient_avant(sender, instance, raw=False, **kwargs):
    """Mémorise l'état précédent pour revérifier aussi les médecins qui ne le sont plus."""
    instance._referentiels_avant = None
    if not raw and instance.pk:
        instance._referentiels_avant = (
            Patient.objects.filter(pk=instance.pk)
            .values("medecin_traitant_id", "prescripteur_habituel_id", "archive_le").first()
        )


def _patient_enregistre(sender, instance, raw=False, **kwargs):
    if raw:
        return
    avant = getattr(instance, "_referentiels_avant", None) or {}
    ids = {instance.medecin_traitant_id, instance.prescripteur_habituel_id,
           avant.get("medecin_traitant_id"), avant.get("prescripteur_habituel_id")}
    if avant and avant.get("archive_le") != instance.archive_le:
        # Archivage ou désarchivage du patient : ses payeurs sont concernés aussi.
        ids |= set(ContactPatient.objects.filter(patient=instance)
                   .values_list("contact_id", flat=True))
    ids.discard(None)
    for contact in Contact.objects.filter(pk__in=ids):
        coordonnees.verifier_contact(contact)


def brancher() -> None:
    post_save.connect(_contact_enregistre, sender=Contact, dispatch_uid=_UID + "contact")
    post_save.connect(_lien_enregistre, sender=ContactPatient, dispatch_uid=_UID + "lien")
    post_save.connect(_numero_enregistre, sender=NumeroTelephone,
                      dispatch_uid=_UID + "numero")
    pre_save.connect(_patient_avant, sender=Patient, dispatch_uid=_UID + "patient_avant")
    post_save.connect(_patient_enregistre, sender=Patient, dispatch_uid=_UID + "patient")
