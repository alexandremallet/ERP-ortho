"""Comptes de l'application (brief §3 : orthophoniste et gestionnaire, jamais en même temps).

- Rôle : groupe « Orthophoniste » ou « Gestionnaire » (un seul par compte).
- Administrateur : `is_superuser` (et `is_staff`, pour l'administration technique) ; seul
  un administrateur gère les comptes. Le premier compte l'est d'office.
- Jamais de suppression : un compte se désactive (`is_active=False`), ce qui ferme aussi
  ses sessions ouvertes ; il se réactive. On ne peut désactiver ni soi-même, ni le
  dernier administrateur actif, ni retirer ce droit au dernier administrateur actif.
- Tout est tracé au journal d'audit ; jamais le mot de passe.
"""
from __future__ import annotations

from django.contrib.auth import get_user_model, update_session_auth_hash
from django.contrib.auth.models import Group
from django.db import transaction

from .journal import tracer
from .models import ROLES


class CompteRefuse(Exception):
    """Opération refusée sur un compte (message en français, affichable)."""


def est_administrateur(utilisateur) -> bool:
    return bool(getattr(utilisateur, "is_authenticated", False) and utilisateur.is_active
                and utilisateur.is_superuser)


def role_de(utilisateur) -> str:
    noms = list(utilisateur.groups.filter(name__in=ROLES).values_list("name", flat=True))
    return noms[0] if noms else ""


def comptes():
    return get_user_model().objects.order_by("-is_active", "username").prefetch_related("groups")


def _administrateurs_actifs():
    """Administrateurs actifs capables de se connecter (mot de passe utilisable) : le
    compte local du mode sans mot de passe ne compte pas."""
    from .middleware import comptes_avec_mot_de_passe

    return comptes_avec_mot_de_passe().filter(is_superuser=True)


def _poser_role(compte, role: str) -> None:
    if role not in ROLES:
        raise CompteRefuse("Rôle inconnu.")
    compte.groups.remove(*Group.objects.filter(name__in=ROLES).exclude(name=role))
    compte.groups.add(Group.objects.get(name=role))


def creer(*, nom: str, role: str, mot_de_passe: str, administrateur: bool, par):
    """Crée un compte (mot de passe déjà validé par le formulaire)."""
    if not est_administrateur(par):
        raise CompteRefuse("Seul un compte administrateur crée des comptes.")
    modele = get_user_model()
    with transaction.atomic():
        if modele.objects.filter(username__iexact=nom).exists():
            raise CompteRefuse("Un compte porte déjà ce nom.")
        compte = modele.objects.create_user(username=nom, password=mot_de_passe)
        compte.is_superuser = compte.is_staff = bool(administrateur)
        compte.save(update_fields=["is_superuser", "is_staff"])
        _poser_role(compte, role)
        tracer("compte_cree", compte, utilisateur=par, role=role,
               administrateur=bool(administrateur))
    return compte


def changer_role(compte, role: str, *, par) -> None:
    if not est_administrateur(par):
        raise CompteRefuse("Seul un compte administrateur change les rôles.")
    ancien = role_de(compte)
    if ancien == role:
        return
    with transaction.atomic():
        _poser_role(compte, role)
        tracer("compte_role", compte, utilisateur=par, de=ancien, vers=role)


def changer_administrateur(compte, administrateur: bool, *, par) -> None:
    if not est_administrateur(par):
        raise CompteRefuse("Seul un compte administrateur change ce droit.")
    administrateur = bool(administrateur)
    if compte.is_superuser == administrateur:
        return
    with transaction.atomic():
        if not administrateur:
            if compte.pk == par.pk:
                raise CompteRefuse("Vous ne pouvez pas vous retirer vous-même le droit "
                                   "d'administrer les comptes.")
            if compte.is_active and not _administrateurs_actifs().exclude(pk=compte.pk) \
                    .select_for_update().exists():
                raise CompteRefuse("C'est le dernier compte administrateur actif : ce droit "
                                   "ne peut pas lui être retiré.")
        compte.is_superuser = compte.is_staff = administrateur
        compte.save(update_fields=["is_superuser", "is_staff"])
        tracer("compte_administrateur", compte, utilisateur=par, administrateur=administrateur)


def desactiver(compte, *, par) -> None:
    if not est_administrateur(par):
        raise CompteRefuse("Seul un compte administrateur désactive un compte.")
    if compte.pk == par.pk:
        raise CompteRefuse("Vous ne pouvez pas désactiver votre propre compte.")
    if not compte.is_active:
        return
    with transaction.atomic():
        if compte.is_superuser and not _administrateurs_actifs().exclude(pk=compte.pk) \
                .select_for_update().exists():
            raise CompteRefuse("C'est le dernier compte administrateur actif : il ne peut pas "
                               "être désactivé.")
        compte.is_active = False
        compte.save(update_fields=["is_active"])
        tracer("compte_desactive", compte, utilisateur=par)


def reactiver(compte, *, par) -> None:
    if not est_administrateur(par):
        raise CompteRefuse("Seul un compte administrateur réactive un compte.")
    if compte.is_active:
        return
    compte.is_active = True
    compte.save(update_fields=["is_active"])
    tracer("compte_reactive", compte, utilisateur=par)


def changer_mot_de_passe(request, nouveau: str) -> None:
    """Nouveau mot de passe du compte connecté (ancien déjà vérifié par le formulaire).

    Le changement invalide l'empreinte de session : toutes les AUTRES sessions du compte
    sont fermées ; celle-ci est conservée (et son identifiant renouvelé).
    """
    compte = request.user
    compte.set_password(nouveau)
    compte.save(update_fields=["password"])
    update_session_auth_hash(request, compte)
    tracer("mot_de_passe_change", compte, utilisateur=compte)
