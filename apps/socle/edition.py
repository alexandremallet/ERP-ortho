"""Édition en ligne réutilisable (brief §3).

Pas de bouton « modifier » : chaque champ s'enregistre seul à la perte de focus
(événement `change`), avec une confirmation visuelle ; un champ important vide est
signalé en gris.

1. Déclarer les champs éditables d'un modèle, par exemple dans `AppConfig.ready()` :

       from apps.socle.edition import enregistrer_modele
       enregistrer_modele(Lieu, champs=["nom", "km_aller_retour"], importants=["nom"])

2. Dans un gabarit : `{% load edition %}` puis `{% champ lieu "nom" %}`
   (options : `libelle="…"`, `aide="…"`).

La vue `POST /edition/<app_label>/<modele>/<pk>/<champ>/` valide ce seul champ par un
ModelForm construit à la volée, enregistre, trace au journal (nom du champ, jamais la
valeur) et renvoie le fragment HTML du champ : 200 « Enregistré ✓ » (avec l'en-tête
`HX-Trigger: champ-enregistre`), 422 avec le
message d'erreur et la valeur saisie conservée, 409 si l'objet n'est plus modifiable
(`modifiable=lambda objet: …`, par exemple une facture émise), 404 pour un modèle ou un
champ non déclaré.
"""
import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from django import forms
from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured
from django.db import models, transaction
from django.forms import modelform_factory
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_POST

from .journal import tracer

logger = logging.getLogger("ortho.edition")


@dataclass(frozen=True)
class ConfigEdition:
    modele: type[models.Model]
    champs: tuple[str, ...]
    importants: frozenset[str]
    modifiable: Callable[[models.Model], bool] | None = None


_registre: dict[tuple[str, str], ConfigEdition] = {}


def enregistrer_modele(modele: type[models.Model], champs: Iterable[str],
                       importants: Iterable[str] = (), *,
                       modifiable: Callable[[models.Model], bool] | None = None
                       ) -> ConfigEdition:
    """Déclare les champs éditables en ligne d'un modèle (un nouvel appel remplace)."""
    champs = tuple(champs)
    importants = frozenset(importants)
    meta = modele._meta
    for nom in champs:
        try:
            champ = meta.get_field(nom)
        except FieldDoesNotExist as exc:
            raise ImproperlyConfigured(f"{meta.label}.{nom} n'existe pas.") from exc
        if (not getattr(champ, "editable", False) or champ.primary_key
                or champ.many_to_many or champ.one_to_many or champ.auto_created):
            raise ImproperlyConfigured(f"{meta.label}.{nom} ne s'édite pas en ligne.")
    if not importants <= set(champs):
        raise ImproperlyConfigured("Les champs importants doivent être éditables.")
    config = ConfigEdition(modele, champs, importants, modifiable)
    _registre[(meta.app_label, meta.model_name)] = config
    return config


def config_pour(app_label: str, nom_modele: str) -> ConfigEdition | None:
    return _registre.get((app_label, nom_modele))


def _config_de(objet: models.Model) -> ConfigEdition:
    config = config_pour(objet._meta.app_label, objet._meta.model_name)
    if config is None:
        raise ImproperlyConfigured(f"{objet._meta.label} n'est pas déclaré pour l'édition.")
    return config


# --- Formulaire d'un seul champ -----------------------------------------------

def _widget(champ: models.Field):
    if champ.choices or isinstance(champ, models.ForeignKey):
        return None  # liste déroulante par défaut
    if isinstance(champ, models.BooleanField) and not champ.null:
        return forms.CheckboxInput
    if isinstance(champ, models.DateTimeField):
        return forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")
    if isinstance(champ, models.DateField):
        return forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    if isinstance(champ, (models.DecimalField, models.FloatField)):
        return forms.TextInput(attrs={"inputmode": "decimal"})
    if isinstance(champ, models.IntegerField):
        return forms.NumberInput(attrs={"inputmode": "numeric"})
    if isinstance(champ, models.EmailField):
        return forms.EmailInput(attrs={"inputmode": "email", "autocomplete": "off"})
    if isinstance(champ, models.TextField):
        return forms.Textarea(attrs={"rows": 3})
    return forms.TextInput(attrs={"autocomplete": "off"})


def formulaire(objet: models.Model, nom_champ: str, data=None) -> forms.ModelForm:
    modele = type(objet)
    champ = modele._meta.get_field(nom_champ)
    widget = _widget(champ)
    classe = modelform_factory(
        modele,
        fields=[nom_champ],
        widgets={nom_champ: widget} if widget else None,
        # Virgule décimale à la française (« 88,37 »).
        localized_fields=[nom_champ] if isinstance(
            champ, (models.DecimalField, models.FloatField)) else None,
    )
    return classe(data=data, instance=objet, auto_id=f"{_prefixe(objet)}-%s")


def _prefixe(objet: models.Model) -> str:
    meta = objet._meta
    return f"ed-{meta.app_label}-{meta.model_name}-{objet.pk}"


def url_edition(objet: models.Model, nom_champ: str) -> str:
    meta = objet._meta
    return reverse("socle:edition", kwargs={"app_label": meta.app_label,
                                            "modele": meta.model_name,
                                            "pk": objet.pk, "champ": nom_champ})


def est_vide(valeur) -> bool:
    return valeur is None or (isinstance(valeur, (str, list, dict, tuple)) and not valeur)


# --- Rendu ---------------------------------------------------------------------------

CLE_LIBELLE, CLE_AIDE = "_libelle_ecran", "_aide_ecran"


def _affichage_ecran(request) -> dict:
    """Libellé et aide de l'écran, renvoyés par le contrôle (voir ``rendre_champ``).

    Ce texte ne sert qu'à réafficher le champ ; il est échappé par le gabarit et borné.
    """
    libelle = (request.POST.get(CLE_LIBELLE) or "").strip()[:200]
    aide = (request.POST.get(CLE_AIDE) or "").strip()[:500]
    return {"libelle": libelle or None, "aide": aide}

def rendre_champ(objet: models.Model, nom_champ: str, *, form=None, etat: str = "",
                 erreurs: Iterable[str] = (), persistant: models.Model | None = None,
                 libelle: str | None = None, aide: str = "") -> str:
    """Fragment HTML d'un champ éditable.

    `persistant` : l'objet tel qu'en base, pour le marquage « important vide »
    quand `objet` porte une saisie refusée.
    """
    config = _config_de(objet)
    if nom_champ not in config.champs:
        raise ImproperlyConfigured(f"{objet._meta.label}.{nom_champ} n'est pas éditable.")
    form = form or formulaire(objet, nom_champ)
    lie = form[nom_champ]
    champ_modele = type(objet)._meta.get_field(nom_champ)
    id_bloc = f"champ-{_prefixe(objet)[3:]}-{nom_champ}"
    erreurs = list(erreurs) + list(lie.errors)
    attrs = {
        "hx-post": url_edition(objet, nom_champ),
        "hx-trigger": "change",
        "hx-target": f"#{id_bloc}",
        "hx-swap": "outerHTML",
        "hx-sync": "this:replace",
        "aria-describedby": f"{id_bloc}-etat",
        # Toujours un attribut « class » : sans lui, quand l'ancien contrôle portait un
        # style posé par un script, HTMX (remise des attributs après l'échange) laissait
        # sur le nouveau la classe « htmx-request » de l'ancien, et le champ affichait
        # « Enregistrement… » sans fin (22/11/2026). static/js/socle.js nettoie aussi.
        "class": "controle-champ",
    }
    if erreurs:
        attrs["aria-invalid"] = "true"
    if libelle or aide:
        # Libellé et aide propres à l'écran : renvoyés avec la saisie pour que le fragment
        # rendu après l'enregistrement (ou le refus) les garde. Sans cela, le libellé du
        # modèle remplaçait celui de l'écran et l'aide disparaissait.
        attrs["hx-vals"] = json.dumps({CLE_LIBELLE: libelle or "", CLE_AIDE: aide or ""},
                                      ensure_ascii=False)
    if config.modifiable and not config.modifiable(persistant or objet):
        attrs["disabled"] = True
    reference = persistant or objet
    important = nom_champ in config.importants
    contexte = {
        "id_bloc": id_bloc,
        "id_controle": lie.id_for_label,
        "libelle": libelle or (lie.label or nom_champ),
        "aide": aide,
        "controle": lie.as_widget(attrs=attrs),
        "est_case": isinstance(lie.field.widget, forms.CheckboxInput),
        "important": important,
        "vide_important": important and est_vide(champ_modele.value_from_object(reference)),
        "etat": etat,
        "erreurs": erreurs,
    }
    return mark_safe(render_to_string("socle/_champ.html", contexte))


# --- Vue générique -------------------------------------------------------------------

@require_POST
def vue_edition(request, app_label: str, modele: str, pk: int, champ: str) -> HttpResponse:
    config = config_pour(app_label, modele)
    if config is None or champ not in config.champs:
        raise Http404("Champ non éditable.")
    gestionnaire = config.modele._default_manager
    objet = get_object_or_404(gestionnaire, pk=pk)
    ecran = _affichage_ecran(request)

    if config.modifiable and not config.modifiable(objet):
        html = rendre_champ(objet, champ, etat="erreur",
                            erreurs=["Cet élément n'est plus modifiable."], **ecran)
        return HttpResponse(html, status=409)

    form = formulaire(objet, champ, data=request.POST)
    if not form.is_valid():
        # is_valid() peut avoir modifié l'objet en mémoire : l'état affiché vient de la base.
        persistant = gestionnaire.get(pk=pk)
        html = rendre_champ(objet, champ, form=form, etat="erreur", persistant=persistant,
                            **ecran)
        return HttpResponse(html, status=422)

    if form.has_changed():
        with transaction.atomic():
            form.save()
            tracer("modification", objet, utilisateur=request.user, champ=champ)
        logger.info("edition objet=%s#%s champ=%s", objet._meta.label_lower, objet.pk, champ)
    objet = gestionnaire.get(pk=pk)
    reponse = HttpResponse(rendre_champ(objet, champ, etat="ok", **ecran))
    # Événement « champ-enregistre » : une zone de la page qui dépend des valeurs (par
    # exemple la progression de la mise en route) se recharge avec
    # hx-trigger="champ-enregistre from:body".
    reponse["HX-Trigger"] = "champ-enregistre"
    return reponse
