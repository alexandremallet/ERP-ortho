"""Export complet des données d'un patient, pour répondre à une demande d'accès (brief §10
« Mesures à livrer »).

L'archive zip contient :
    donnees.json   la fiche du patient et tout ce qui s'y rattache, en clair et lisible
                   (libellés des champs, valeurs des listes de choix en toutes lettres) ;
    documents/     une copie de chaque fichier rattaché au patient, avec son empreinte ;
    LISEZ-MOI.txt  ce que contient l'archive et sa date.

C'est une demande d'accès : l'export contient VOLONTAIREMENT les données de santé (notes
de séance, comptes rendus, ordonnances). Il est tracé au journal d'audit sans contenu.

Découverte par introspection, sans liste d'applications : une application ajoutée plus
tard est exportée d'office. On part du patient et on suit les relations INVERSES
(clés étrangères, un-à-un, plusieurs-à-plusieurs, et le lien générique « objet_type /
objet_id » des envois et des tâches) de chaque objet retenu. Un objet découvert n'est
retenu que s'il appartient à CE patient et à lui seul :

- « appartenir » se lit en remontant ses clés étrangères (et plusieurs-à-plusieurs, et
  lien générique) : au premier niveau où l'on rencontre un patient, on ne doit trouver
  que celui-ci. Un acte (patient direct) est retenu ; la ligne d'une facture mensuelle
  d'établissement est retenue si son acte est de ce patient, celles des autres résidents
  non ; une visite n'est retenue que si l'acte qui porte son déplacement est de ce patient,
  et les actes des autres patients de la visite ne le sont jamais ;
- un objet à lien générique (envoi, tâche) n'est retenu que si l'objet dont il parle est
  lui-même retenu : le courrier unique d'un médecin, qui cite plusieurs patients, ne
  l'est pas ;
- on ne suit jamais les relations inverses d'un objet NON retenu : un contact partagé est
  exporté (ses coordonnées), pas ses autres patients.

Objets cités sans être retenus :
- modèles « neutres » (sans aucun chemin vers un patient : contacts, lieux, nomenclature,
  grilles…) : exportés en entier dans la section « références » ;
- comptes utilisateurs (applications django.contrib) : nom seul, jamais le mot de passe ;
- autres (facture mensuelle multi-patients, courrier au médecin, paiement groupé…) :
  type et numéro interne seulement.
  # DÉCISION PROVISOIRE : pas même leur libellé (`str`), car rien ne garantit qu'un
  # modèle futur n'y mette pas le nom d'un autre patient.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import zipfile
from collections import deque
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from django.apps import apps as registre_apps
from django.core.serializers.json import DjangoJSONEncoder
from django.db.models import ForeignObjectRel
from django.utils import timezone
from django.utils.text import capfirst

from apps.socle import horloge
from apps.socle.journal import tracer

from . import telephones
from .models import Contact, Lieu, Patient

logger = logging.getLogger("ortho.export")

FORMAT_EXPORT = 1
NOM_DONNEES = "donnees.json"
NOM_LISEZ_MOI = "LISEZ-MOI.txt"
DOSSIER_DOCUMENTS = "documents"
PROFONDEUR_MAX = 8
_TAILLE_LECTURE = 1 << 20

# Applications techniques : leurs objets ne sont cités que par leur libellé.
APPS_TECHNIQUES = frozenset({"admin", "auth", "contenttypes", "sessions", "messages"})
# DÉCISION PROVISOIRE : le journal d'audit n'est pas exporté (traces techniques des
# actions de l'application, codes et identifiants seulement).
MODELES_EXCLUS = frozenset({"socle.journal"})
CHAMPS_EXCLUS = frozenset({"password"})

Cle = tuple[str, object]


def nom_archive(patient: Patient, jour: date) -> str:
    """Nom du fichier, sans nom de patient : export-patient-<id>-<AAAA-MM-JJ>.zip."""
    return f"export-patient-{patient.pk}-{jour.isoformat()}.zip"


def _cle(objet) -> Cle:
    return (objet._meta.label_lower, objet.pk)


def _est_patient(objet) -> bool:
    return objet._meta.concrete_model is Patient


def _champs_generiques(modele) -> bool:
    noms = {f.name for f in modele._meta.concrete_fields}
    return {"objet_type", "objet_id"} <= noms


def _relations_directes(modele):
    """Clés étrangères et un-à-un portées par le modèle (sens direct)."""
    return [f for f in modele._meta.concrete_fields
            if f.is_relation and (f.many_to_one or f.one_to_one)]


def _modeles_rattaches() -> set:
    """Modèles d'où un chemin de relations directes (ou un lien générique) mène à un patient."""
    tous = [m for m in registre_apps.get_models() if not m._meta.auto_created]
    rattaches = {Patient} | {m for m in tous if _champs_generiques(m)}
    change = True
    while change:
        change = False
        for modele in tous:
            if modele in rattaches:
                continue
            cibles = [f.related_model for f in _relations_directes(modele)]
            cibles += [f.related_model for f in modele._meta.many_to_many]
            if any(c in rattaches for c in cibles):
                rattaches.add(modele)
                change = True
    return rattaches


class _Perimetre:
    """Objets retenus pour un patient, découverts par introspection."""

    def __init__(self, patient: Patient):
        self.patient = patient
        self._cache: dict[Cle, object] = {_cle(patient): patient}
        self._proprietaires: dict[Cle, frozenset] = {}
        self._rattaches = _modeles_rattaches()
        self._generiques = [m for m in registre_apps.get_models()
                            if not m._meta.auto_created and _champs_generiques(m)
                            and m._meta.label_lower not in MODELES_EXCLUS]
        self.retenus: dict[Cle, object] = {}

    # --- Lecture -------------------------------------------------------------------

    def charger(self, modele, valeur, champ_cible="pk"):
        if valeur is None:
            return None
        cle = (modele._meta.label_lower, valeur) if champ_cible == "pk" else None
        if cle is not None and cle in self._cache:
            return self._cache[cle]
        objet = modele._base_manager.filter(**{champ_cible: valeur}).first()
        if objet is not None:
            self._cache.setdefault(_cle(objet), objet)
            objet = self._cache[_cle(objet)]
        return objet

    def cible_generique(self, objet):
        type_, ident = getattr(objet, "objet_type", ""), getattr(objet, "objet_id", None)
        if not type_ or ident is None:
            return None
        try:
            modele = registre_apps.get_model(type_)
        except (LookupError, ValueError):
            return None
        return self.charger(modele, ident)

    def cible_directe(self, objet, champ):
        valeur = getattr(objet, champ.attname)
        if valeur is None:
            return None
        cible = champ.target_field
        if cible.primary_key:
            return self.charger(champ.related_model, valeur)
        return self.charger(champ.related_model, valeur, cible.name)

    def _cibles(self, objet):
        """Objets désignés par `objet` : clés étrangères, plusieurs-à-plusieurs, générique."""
        for champ in _relations_directes(type(objet)):
            cible = self.cible_directe(objet, champ)
            if cible is not None:
                yield cible
        for champ in objet._meta.many_to_many:
            yield from getattr(objet, champ.name).all()
        if _champs_generiques(type(objet)):
            cible = self.cible_generique(objet)
            if cible is not None:
                yield cible

    # --- Appartenance --------------------------------------------------------------

    def proprietaires(self, objet) -> frozenset:
        """Patients rencontrés au premier niveau qui en contient, en remontant les relations."""
        cle = _cle(objet)
        if _est_patient(objet):
            return frozenset({objet.pk})
        if cle in self._proprietaires:
            return self._proprietaires[cle]
        vus, niveau, trouves = {cle}, [objet], set()
        for _ in range(PROFONDEUR_MAX):
            suivant = []
            for x in niveau:
                for cible in self._cibles(x):
                    cle_cible = _cle(cible)
                    if cle_cible in vus:
                        continue
                    vus.add(cle_cible)
                    if _est_patient(cible):
                        trouves.add(cible.pk)
                    elif type(cible)._meta.concrete_model in self._rattaches                             and not self.technique(cible):
                        # Un modèle neutre (contact, lieu…) ne mène à aucun patient.
                        suivant.append(cible)
            if trouves or not suivant:
                break
            niveau = suivant
        self._proprietaires[cle] = frozenset(trouves)
        return self._proprietaires[cle]

    def _appartient(self, objet) -> bool | None:
        """True : retenu ; False : rejeté pour de bon ; None : à revoir (lien générique)."""
        if self.proprietaires(objet) != {self.patient.pk}:
            return False
        if _champs_generiques(type(objet)) and getattr(objet, "objet_type", ""):
            cible = self.cible_generique(objet)
            if cible is None:
                return False
            return True if _cle(cible) in self.retenus else None
        return True

    def _enfants(self, objet):
        for rel in objet._meta.get_fields(include_hidden=True):
            if not isinstance(rel, ForeignObjectRel):
                continue
            modele = rel.related_model
            meta = modele._meta
            if meta.auto_created or meta.label_lower in MODELES_EXCLUS \
                    or meta.app_label in APPS_TECHNIQUES:
                continue
            yield from modele._base_manager.filter(**{rel.field.name: objet}).order_by("pk")
        for modele in self._generiques:
            yield from modele._base_manager.filter(
                objet_type=objet._meta.label_lower, objet_id=objet.pk).order_by("pk")

    def decouvrir(self) -> dict[Cle, object]:
        self.retenus = {_cle(self.patient): self.patient}
        rejetes: set[Cle] = set()
        file = deque([self.patient])
        while file:
            courant = file.popleft()
            for candidat in self._enfants(courant):
                cle = _cle(candidat)
                if cle in self.retenus or cle in rejetes:
                    continue
                candidat = self._cache.setdefault(cle, candidat)
                verdict = self._appartient(candidat)
                if verdict:
                    self.retenus[cle] = candidat
                    file.append(candidat)
                elif verdict is False:
                    rejetes.add(cle)
        return self.retenus

    # --- Classement des objets cités --------------------------------------------------

    def technique(self, objet) -> bool:
        return objet._meta.app_label in APPS_TECHNIQUES

    def neutre(self, objet) -> bool:
        return type(objet)._meta.concrete_model not in self._rattaches and not self.technique(objet)


class _Serialiseur:
    def __init__(self, perimetre: _Perimetre):
        self.p = perimetre
        self.references: dict[Cle, object] = {}

    def reference(self, cible):
        if cible is None:
            return None
        cle = _cle(cible)
        modele = cible._meta.label_lower
        if cle in self.p.retenus:
            return {"modele": modele, "id": cible.pk, "libelle": str(cible)}
        if self.p.technique(cible):
            return {"modele": modele, "libelle": str(cible)}
        if self.p.neutre(cible):
            self.references.setdefault(cle, cible)
            return {"modele": modele, "id": cible.pk, "libelle": str(cible)}
        return {"modele": modele, "type": str(cible._meta.verbose_name), "id": cible.pk,
                "detail": "objet partagé avec d'autres dossiers : non exporté"}

    @staticmethod
    def scalaire(objet, champ):
        if champ.choices:
            return getattr(objet, f"get_{champ.name}_display")()
        valeur = getattr(objet, champ.attname)
        if isinstance(valeur, datetime):
            return (timezone.localtime(valeur) if timezone.is_aware(valeur) else valeur).isoformat()
        if isinstance(valeur, (date, time)):
            return valeur.isoformat()
        if isinstance(valeur, (Decimal, UUID)):
            return str(valeur)
        if isinstance(valeur, (bytes, bytearray, memoryview)):
            return f"(données binaires, {len(bytes(valeur))} octets)"
        if isinstance(valeur, Path):
            return str(valeur)
        return valeur

    def objet(self, objet) -> dict:
        champs: dict[str, object] = {}

        def ajouter(champ, valeur):
            libelle = capfirst(str(champ.verbose_name))
            if libelle in champs:
                libelle = f"{libelle} ({champ.name})"
            champs[libelle] = valeur

        for champ in objet._meta.concrete_fields:
            if champ.primary_key or champ.name in CHAMPS_EXCLUS:
                continue
            if champ.is_relation and (champ.many_to_one or champ.one_to_one):
                ajouter(champ, self.reference(self.p.cible_directe(objet, champ)))
            else:
                ajouter(champ, self.scalaire(objet, champ))
        for champ in objet._meta.many_to_many:
            ajouter(champ, [self.reference(c) for c in getattr(objet, champ.name).all().order_by("pk")])
        if _champs_generiques(type(objet)):
            champs["Objet concerné"] = self.reference(self.p.cible_generique(objet))
        if isinstance(objet, (Contact, Lieu)):
            # « Autres numéros » de la fiche (D124), retirés compris avec leur date.
            champs["Autres numéros de téléphone"] = telephones.pour_export(objet)
        return {"id": objet.pk, "libelle": str(objet), "champs": champs}

    @staticmethod
    def _grouper(paires) -> list[dict]:
        groupes: dict[str, dict] = {}
        for objet, fiche in paires:
            meta = objet._meta
            groupes.setdefault(meta.label_lower, {
                "modele": meta.label_lower,
                "titre": capfirst(str(meta.verbose_name_plural)),
                "objets": [],
            })["objets"].append(fiche)
        for section in groupes.values():
            section["objets"].sort(key=lambda fiche: str(fiche["id"]).zfill(20))
        return list(groupes.values())

    def sections(self, objets) -> list[dict]:
        return self._grouper([(objet, self.objet(objet)) for objet in objets])

    def sections_references(self) -> list[dict]:
        """Objets neutres cités ; une référence peut en citer d'autres (un contact cite
        ses lieux) : on sérialise jusqu'au point fixe."""
        faits: set[Cle] = set()
        paires = []
        while True:
            nouveaux = [(c, o) for c, o in list(self.references.items()) if c not in faits]
            if not nouveaux:
                break
            for cle, objet in nouveaux:
                faits.add(cle)
                paires.append((objet, self.objet(objet)))
        return self._grouper(paires)


def _nom_dans_archive(document) -> str:
    from apps.documents.stockage import assainir_nom_fichier

    return f"{DOSSIER_DOCUMENTS}/{document.pk}-{assainir_nom_fichier(document.nom_fichier)}"


def _copier_document(archive: zipfile.ZipFile, document) -> dict:
    from apps.documents.models import CheminHorsDocuments

    fiche = {"document": document.pk, "nom_fichier": document.nom_fichier,
             "type": document.get_type_display(), "empreinte_enregistree": document.empreinte}
    try:
        source = document.chemin_absolu
    except CheminHorsDocuments:
        return {**fiche, "statut": "chemin invalide : fichier non copié"}
    if not source.is_file():
        return {**fiche, "statut": "fichier introuvable : non copié"}
    nom = _nom_dans_archive(document)
    info = zipfile.ZipInfo.from_file(source, nom)
    info.compress_type = zipfile.ZIP_DEFLATED
    empreinte = hashlib.sha256()
    with open(source, "rb") as entree, archive.open(info, "w", force_zip64=True) as sortie:
        while bloc := entree.read(_TAILLE_LECTURE):
            empreinte.update(bloc)
            sortie.write(bloc)
    sha = empreinte.hexdigest()
    return {**fiche, "chemin_dans_archive": nom, "sha256": sha,
            "statut": "copié, empreinte vérifiée" if sha == document.empreinte
            else "copié, empreinte DIFFÉRENTE de celle enregistrée"}


def _lisez_moi(patient: Patient, instant: datetime, nb_objets: int, nb_fichiers: int,
               nb_absents: int) -> str:
    lignes = [
        "Export complet des données d'un patient (demande d'accès)",
        "",
        f"Date de l'export : {instant:%d/%m/%Y à %H:%M}",
        f"Patient : dossier n°{patient.pk}",
        "",
        "Contenu de l'archive :",
        f"- {NOM_DONNEES} : la fiche du patient et tout ce qui s'y rattache "
        f"({nb_objets} élément(s)) : contacts et leurs rôles, actes, notes de séance,",
        "  ordonnances, demandes aux médecins, bilans et comptes rendus, factures et leurs",
        "  lignes, créances, paiements, relances, envois, documents. Les champs portent leur",
        "  libellé et les choix sont écrits en toutes lettres. La section « références »",
        "  reprend les contacts, lieux et actes de la nomenclature cités.",
        f"- {DOSSIER_DOCUMENTS}/ : copie de {nb_fichiers} fichier(s) rattaché(s) au patient ;",
        "  la liste « fichiers » de donnees.json donne pour chacun son empreinte SHA-256.",
    ]
    if nb_absents:
        lignes.append(f"  {nb_absents} fichier(s) enregistré(s) n'ont pas pu être copiés "
                      "(voir leur statut dans donnees.json).")
    lignes += [
        "",
        "Les objets partagés avec d'autres dossiers (facture mensuelle d'établissement,",
        "courrier groupé à un médecin, paiement groupé) ne sont cités que par leur numéro :",
        "seules les lignes propres à ce patient sont exportées.",
        "",
        "CONFIDENTIEL : cette archive contient des données de santé. Remettez-la au seul",
        "patient ou à son représentant légal, par un moyen sûr.",
        "",
    ]
    return "\r\n".join(lignes)


def construire(patient: Patient, instant: datetime) -> tuple[dict, list]:
    """(contenu de donnees.json sans les fichiers, documents à copier)."""
    from apps.documents.models import Document

    perimetre = _Perimetre(patient)
    retenus = list(perimetre.decouvrir().values())
    serialiseur = _Serialiseur(perimetre)
    sections = serialiseur.sections(retenus)
    references = serialiseur.sections_references()
    documents = sorted((o for o in retenus if isinstance(o, Document)), key=lambda d: d.pk)
    donnees = {
        "format": FORMAT_EXPORT,
        "application": "OrthoGestion",
        "nature": "Export complet des données d'un patient (demande d'accès)",
        "date_export": instant.isoformat(timespec="seconds"),
        "patient": {"id": patient.pk},
        "nombre_objets": len(retenus),
        "donnees": sections,
        "references": references,
    }
    return donnees, documents


def exporter_patient(patient: Patient, destination: Path, utilisateur=None) -> Path:
    """Écrit `destination/export-patient-<id>-<date>.zip` (écriture atomique) et le renvoie.

    `destination` est un dossier existant. Le fichier n'apparaît sous son nom définitif
    qu'une fois complet (fichier temporaire voisin, puis `os.replace`).
    """
    destination = Path(destination)
    if not destination.is_dir():
        raise FileNotFoundError("Dossier de destination de l'export introuvable.")
    patient = Patient.objects.get(pk=patient.pk)
    instant = horloge.maintenant()
    instant = timezone.localtime(instant) if timezone.is_aware(instant) else instant
    final = destination / nom_archive(patient, instant.date())
    donnees, documents = construire(patient, instant)

    fd, nom_temporaire = tempfile.mkstemp(dir=destination, prefix=f".{final.name}.",
                                          suffix=".partiel")
    temporaire = Path(nom_temporaire)
    try:
        with os.fdopen(fd, "wb") as flux:
            with zipfile.ZipFile(flux, "w", compression=zipfile.ZIP_DEFLATED,
                                 allowZip64=True) as archive:
                fichiers = [_copier_document(archive, d) for d in documents]
                donnees["fichiers"] = fichiers
                archive.writestr(NOM_DONNEES, json.dumps(
                    donnees, cls=DjangoJSONEncoder, ensure_ascii=False, indent=1))
                copies = sum(1 for f in fichiers if "sha256" in f)
                archive.writestr(NOM_LISEZ_MOI, _lisez_moi(
                    patient, instant, donnees["nombre_objets"], copies, len(fichiers) - copies))
            flux.flush()
            os.fsync(flux.fileno())
        os.replace(temporaire, final)
    except BaseException:
        temporaire.unlink(missing_ok=True)
        raise

    tracer("export_patient", patient, utilisateur=utilisateur,
           objets=donnees["nombre_objets"], fichiers=copies)
    # Journal technique : identifiants et nombres seulement.
    logger.info("export patient=%s objets=%d fichiers=%d", patient.pk,
                donnees["nombre_objets"], copies)
    return final
