"""Coordonnées manquantes → tâches de la liste « à faire » (brief §6.1 et §6.11).

- Payeur d'au moins un patient actif, sans e-mail ni adresse postale complète :
  tâche `coordonnees_manquantes`, clé `coordonnees:payeur:<id>`.
- Décision du 14/11/2026 : une relance est due pour ce contact (payeur, représentant
  légal, notaire d'une succession) et il n'a ni e-mail ni portable : la MÊME tâche (même
  clé, une seule par personne) devient « Trouver le téléphone ou l'e-mail de Mme Petit »
  (le nom y figure, à la demande de l'utilisateur) et mène à sa fiche, avec retour vers
  la revue hebdomadaire. La règle « relance due » est fournie par `apps.relances`
  (`enregistrer_regle_relance`) : ce module n'en dépend pas.
- Médecin traitant ou prescripteur habituel d'au moins un patient actif :
  sans e-mail ni adresse Apicrypt → `coordonnees_manquantes`, clé `coordonnees:medecin:<id>` ;
  sans numéro ADELI → `adeli_manquant`, clé `adeli:<id>`.

Chaque tâche se clôt d'elle-même dès que la coordonnée est renseignée, que le contact
est archivé ou qu'il n'est plus concerné (facture payée, annulée, relances arrêtées). Les
libellés citent le contact, jamais un patient (la liste « à faire » s'affiche à l'écran
d'accueil) ; la tâche « payeur » sans relance due ne cite pas même le contact.
"""
from collections.abc import Callable
from urllib.parse import quote

from django.db.models import Q
from django.urls import NoReverseMatch, reverse

from apps.socle import taches
from apps.socle.models import Tache

from .models import Contact, ContactPatient, Patient, RoleContact, TypeContact


def cle_payeur(contact_id: int) -> str:
    return f"coordonnees:payeur:{contact_id}"


def cle_medecin(contact_id: int) -> str:
    return f"coordonnees:medecin:{contact_id}"


def cle_adeli(contact_id: int) -> str:
    return f"adeli:{contact_id}"


# Règles « relance due pour ce contact, qui n'a ni e-mail ni portable » (apps.relances).
_REGLES_RELANCE: list[Callable[[Contact], bool]] = []


def enregistrer_regle_relance(regle: Callable[[Contact], bool]) -> None:
    """Inscrit une règle (une seule fois) : vraie si une relance est due pour le contact
    et qu'il n'a ni e-mail ni portable."""
    if regle not in _REGLES_RELANCE:
        _REGLES_RELANCE.append(regle)


def relance_sans_moyen(contact: Contact) -> bool:
    # Un portable parmi les « Autres numéros » compte aussi (D124).
    if contact.email or contact.a_un_portable:
        return False
    return any(regle(contact) for regle in _REGLES_RELANCE)


def appellation(contact: Contact) -> str:
    """« Mme Petit », « Maître Durand » ; sans civilité : « Jeanne Petit »."""
    civilite = (contact.civilite or "").strip()
    nom = (contact.nom or "").strip()
    if contact.type == TypeContact.NOTAIRE or civilite.lower().rstrip(".") in ("me", "maître",
                                                                              "maitre"):
        return f"Maître {nom}".strip()
    if civilite:
        return f"{civilite} {nom}".strip()
    return " ".join(p for p in ((contact.prenom or "").strip(), nom) if p)


def libelle_trouver(contact: Contact) -> str:
    return f"Trouver le téléphone ou l'e-mail de {appellation(contact)}"


def _url_revue() -> str:
    try:
        return reverse("relances:revue") + "?etape=4#a-preparer"
    except NoReverseMatch:
        return ""


def est_payeur(contact: Contact) -> bool:
    """Lié comme payeur (rôle ou payeur par défaut) à un patient actif, lien non archivé."""
    return ContactPatient.objects.filter(
        Q(role=RoleContact.PAYEUR) | Q(payeur_par_defaut=True),
        contact=contact, archive_le__isnull=True, patient__archive_le__isnull=True,
    ).exists()


def patients_du_medecin(contact: Contact):
    """Patients actifs dont le contact est médecin traitant ou prescripteur habituel."""
    return Patient.objects.actifs().filter(
        Q(medecin_traitant=contact) | Q(prescripteur_habituel=contact)
    )


def est_medecin_concerne(contact: Contact) -> bool:
    return contact.type == TypeContact.MEDECIN and patients_du_medecin(contact).exists()


def _ouvrir(type_, libelle: str, cle: str, contact: Contact, *, retour: str = "") -> None:
    # DÉCISION PROVISOIRE : une tâche close comme « faite » (coordonnée obtenue, puis
    # effacée) est rouverte ; une tâche « annulée » à la main ne l'est jamais.
    derniere = Tache.objects.filter(cle=cle).order_by("-cree_le", "-id").first()
    rouvrir = derniere is not None and derniere.statut == Tache.Statut.FAITE
    url = reverse("referentiels:contact", args=[contact.pk])
    if retour:
        url += "?retour=" + quote(retour, safe="/")
    tache = taches.ouvrir(type_, libelle, cle=cle, objet=contact, rouvrir=rouvrir,
                          url_cible=url)
    if tache.ouverte and (tache.libelle != libelle or tache.url_cible != url):
        # Même tâche, raison changée (relance due, ou plus due) : libellé et lien suivent.
        tache.libelle, tache.url_cible = libelle, url
        tache.save(update_fields=["libelle", "url_cible"])


def verifier_contact(contact: Contact) -> None:
    """Ouvre ou clôt les trois tâches de coordonnées du contact (idempotent)."""
    if contact is None or contact.pk is None:
        return
    actif = not contact.est_archive
    payeur = actif and est_payeur(contact)
    medecin = actif and est_medecin_concerne(contact)
    a_relancer = actif and relance_sans_moyen(contact)
    if a_relancer:
        # Décision du 14/11/2026 : le nom y figure, à la demande de l'utilisateur.
        libelle_payeur, retour = libelle_trouver(contact), _url_revue()
    else:
        # Sans le nom : un payeur porte souvent celui du patient, et la liste des tâches
        # s'affiche à l'accueil. La tâche mène à la fiche du contact.
        libelle_payeur, retour = "Obtenir l'e-mail ou l'adresse postale d'un payeur", ""
    regles = (
        (cle_payeur(contact.pk), Tache.Type.COORDONNEES_MANQUANTES,
         a_relancer or (payeur and not contact.joignable_comme_payeur), libelle_payeur),
        (cle_medecin(contact.pk), Tache.Type.COORDONNEES_MANQUANTES,
         medecin and not contact.joignable_comme_medecin,
         f"Obtenir l'e-mail, l'adresse Apicrypt ou l'adresse MSSanté du Dr {contact}"),
        (cle_adeli(contact.pk), Tache.Type.ADELI_MANQUANT,
         medecin and not contact.adeli,
         f"Obtenir le numéro ADELI du Dr {contact}"),
    )
    for cle, type_, requise, libelle in regles:
        if requise:
            _ouvrir(type_, libelle, cle, contact,
                    retour=retour if cle == cle_payeur(contact.pk) else "")
        else:
            # DÉCISION PROVISOIRE : une tâche sans objet (coordonnée obtenue, contact
            # archivé ou plus concerné) est close comme « faite ».
            taches.clore(cle)


def verifier_tout() -> int:
    """Rattrapage : revérifie tous les contacts (après un import, par exemple)."""
    n = 0
    for contact in Contact.objects.all().iterator():
        verifier_contact(contact)
        n += 1
    return n


def medecins_a_appeler():
    """Médecins actifs sans e-mail ni Apicrypt, avec le nombre de patients actifs
    concernés, triés par ce nombre (brief §6.11).

    DÉCISION PROVISOIRE : tri par nombre de patients ; le tri par nombre de demandes en
    attente viendra au lot 5, avec les demandes aux médecins.
    """
    from django.db.models import Func, IntegerField, OuterRef, Subquery, Value
    from django.db.models.functions import Coalesce

    nombre = (Patient.objects.actifs()
              .filter(Q(medecin_traitant=OuterRef("pk")) | Q(prescripteur_habituel=OuterRef("pk")))
              .order_by()
              .annotate(n=Func("pk", function="COUNT"))
              .values("n"))
    return (Contact.objects.actifs()
            .filter(type=TypeContact.MEDECIN, email="", adresse_apicrypt="")
            .annotate(nb_patients=Coalesce(Subquery(nombre, output_field=IntegerField()), Value(0)))
            .filter(nb_patients__gt=0)
            .order_by("-nb_patients", "nom", "prenom"))
