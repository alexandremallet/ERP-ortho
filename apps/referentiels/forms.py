"""Formulaires de création rapide (brief §3 : on crée le minimum, puis on complète la
fiche en ligne) et détection des doublons probables."""
import re

from django import forms
from django.db.models import Q

from .models import Contact, EntiteFacturation, Lieu, Patient, RoleContact, TypeContact
from .normalisation import cle


class _Tactile:
    """Contrôles sans autocomplétion du navigateur (poste partagé à deux)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for champ in self.fields.values():
            if isinstance(champ.widget, forms.TextInput):
                champ.widget.attrs.setdefault("autocomplete", "off")


class CreationLieuForm(_Tactile, forms.ModelForm):
    class Meta:
        model = Lieu
        fields = ["nom_affichage", "type"]


class CreationPatientForm(_Tactile, forms.ModelForm):
    class Meta:
        model = Patient
        fields = ["nom", "prenom", "lieu_de_vie", "date_naissance", "service"]
        labels = {"service": "Service (facultatif)"}
        widgets = {"date_naissance": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["lieu_de_vie"].queryset = Lieu.objects.actifs()


class CreationContactForm(_Tactile, forms.ModelForm):
    class Meta:
        model = Contact
        fields = ["nom", "prenom", "type"]


def formulaire_creation_assiste(champs, *args, **kwargs) -> CreationContactForm:
    """Création rapide d'un contact pré-remplie par l'assistant (texte collé) : le
    formulaire habituel, plus les champs que l'assistant a trouvés, à vérifier avant de
    créer. ``champs`` : noms de champs de la fiche (les autres sont ignorés)."""
    from .ia import CHAMPS_FICHE

    supplementaires = [c for c in CHAMPS_FICHE if c in champs and c not in ("nom", "prenom",
                                                                              "type")]

    class CreationContactAssisteForm(CreationContactForm):
        class Meta(CreationContactForm.Meta):
            fields = ["nom", "prenom", "type", *supplementaires]

    return CreationContactAssisteForm(*args, **kwargs)


class CreationNotaireForm(_Tactile, forms.ModelForm):
    """Création rapide du notaire chargé de la succession, depuis la fiche d'un patient
    décédé (décision D45) : le type « notaire » est posé d'office."""

    class Meta:
        model = Contact
        fields = ["nom", "prenom", "email", "telephone_fixe"]
        labels = {"nom": "Nom du notaire ou de l'étude", "prenom": "Prénom (facultatif)",
                  "email": "E-mail (facultatif)", "telephone_fixe": "Téléphone (facultatif)"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.type = TypeContact.NOTAIRE


class CreationMedecinForm(CreationContactForm):
    """Nouveau médecin (prescripteur, médecin traitant, destinataire d'un compte rendu) :
    nom et prénom ; le type « médecin » est posé d'office."""

    class Meta(CreationContactForm.Meta):
        fields = ["nom", "prenom"]
        labels = {"nom": "Nom du médecin", "prenom": "Prénom"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.type = TypeContact.MEDECIN


def est_un_portable(numero: str) -> bool:
    """Numéro français de téléphone portable (06, 07, ou +33 6 / +33 7)."""
    chiffres = re.sub(r"\D", "", numero or "")
    if chiffres.startswith("0033"):
        chiffres = "0" + chiffres[4:]
    elif chiffres.startswith("33") and len(chiffres) == 11:
        chiffres = "0" + chiffres[2:]
    return chiffres[:2] in ("06", "07")


class AjoutRapideContactForm(CreationContactForm):
    """Nouveau contact depuis la fenêtre « + » (décision D101) : nom, prénom, type,
    téléphone, e-mail ; le rôle auprès du patient (``roles``) ou la fonction sur place
    (``fonction``) quand on vient d'un écran de patient ou de lieu.

    Un seul champ « Téléphone » (décision D124 du 22/11/2026, confirmée) : un numéro en 06
    ou 07 va dans le téléphone portable de la fiche, tout autre numéro dans le téléphone
    fixe. Fiche existante choisie (« Utiliser celui-ci ») dont cet emplacement est déjà
    occupé par un autre numéro : il rejoint ses « Autres numéros »
    (``apps.referentiels.ajout_rapide``). Même forme que les autres numéros
    (``telephones.normaliser``).
    """

    telephone = forms.CharField(label="Téléphone (facultatif)", max_length=30, required=False)

    class Meta(CreationContactForm.Meta):
        fields = ["nom", "prenom", "type", "email"]
        labels = {"prenom": "Prénom (facultatif)", "email": "E-mail (facultatif)"}

    def __init__(self, *args, type_impose: str = "", roles=None, fonction: bool = False,
                 **kwargs):
        super().__init__(*args, **kwargs)
        if type_impose:
            self.instance.type = type_impose
            del self.fields["type"]
        else:
            self.fields["type"].label = "Qui est-ce ?"
        if roles:
            self.fields["role"] = forms.ChoiceField(label="Rôle auprès du patient",
                                                    choices=roles)
        # Refonte D141 : plus de « Fonction sur place » ; la fonction se choisit dans « Type »
        # (``fonction`` reste accepté pour les appels existants, sans effet).
        self.fields["telephone"].widget.attrs.update({"autocomplete": "off", "inputmode": "tel"})
        self.order_fields(["nom", "prenom", "type", "role", "fonction", "telephone", "email"])

    def clean_telephone(self):
        from .telephones import normaliser

        numero = (self.cleaned_data.get("telephone") or "").strip()
        return normaliser(numero) if numero else ""

    def save(self, commit=True):
        numero = self.cleaned_data.get("telephone") or ""
        if numero:
            if est_un_portable(numero):
                self.instance.telephone_portable = numero
            else:
                self.instance.telephone_fixe = numero
        return super().save(commit=commit)


class CreationContactLieForm(CreationContactForm):
    """Nouveau contact créé depuis une fiche patient, avec son rôle auprès du patient."""

    role = forms.ChoiceField(label="Rôle auprès du patient", choices=RoleContact.choices)


class CreationContactRattacheForm(AjoutRapideContactForm):
    """Nouveau contact créé depuis la fiche d'un établissement : nom, prénom, type (où se
    choisit sa fonction : IDEC, directeur, médecin coordonnateur…), téléphone et e-mail
    saisis tout de suite (refonte D141)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["type"].label = "Type"


class CreationPatientIciForm(_Tactile, forms.ModelForm):
    """Nouveau patient créé depuis la fiche d'un établissement : le lieu de vie est imposé."""

    class Meta:
        model = Patient
        fields = ["nom", "prenom", "date_naissance", "service", "lieu_de_vie"]
        labels = {"date_naissance": "Date de naissance (facultatif)",
                  "service": "Service (facultatif)"}
        widgets = {"date_naissance": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                   "lieu_de_vie": forms.HiddenInput()}


class LienPatientForm(forms.Form):
    contact = forms.ModelChoiceField(queryset=Contact.objects.actifs())
    role = forms.ChoiceField(label="Rôle", choices=RoleContact.choices)


class RattachementForm(forms.Form):
    contact = forms.ModelChoiceField(queryset=Contact.objects.actifs())
    fonction = forms.CharField(max_length=120, required=False)
    # Refonte D141 : l'e-mail se saisit au moment de rattacher, sans rouvrir la fiche.
    email = forms.EmailField(required=False)


def medecins_du_lieu(patient):
    """Médecins proposés comme médecin traitant (refonte D141) : ceux qui sont rattachés à
    l'établissement où vit le patient, plus le médecin déjà choisi. Patient à domicile
    (aucun médecin ne se rattache à un domicile) : tous les médecins actifs."""
    from .models import TypeLieu

    medecins = Contact.objects.filter(type=TypeContact.MEDECIN)
    actifs = Q(archive_le__isnull=True)
    lieu = patient.lieu_de_vie if patient.lieu_de_vie_id else None
    if lieu is not None and lieu.type != TypeLieu.DOMICILE:
        actifs &= Q(rattachements__lieu=lieu, rattachements__archive_le__isnull=True)
    return medecins.filter(actifs | Q(pk=patient.medecin_traitant_id)).distinct().order_by(
        "nom", "prenom", "pk")


class EntiteForm(_Tactile, forms.ModelForm):
    class Meta:
        model = EntiteFacturation
        fields = ["nom"]

    def __init__(self, *args, lieu=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.lieu = lieu

    def clean_nom(self):
        nom = self.cleaned_data["nom"].strip()
        if self.lieu is not None and EntiteFacturation.objects.filter(
                lieu=self.lieu, nom__iexact=nom).exists():
            raise forms.ValidationError("Ce lieu porte déjà une entité de ce nom.")
        return nom


# --- Entité de facturation d'un patient (décision D12) --------------------------------

def entites_actives(lieu) -> list:
    """Entités de facturation actives du lieu, par nom."""
    return list(EntiteFacturation.objects.filter(lieu=lieu, archive_le__isnull=True)
                .order_by("nom", "pk"))


def entites_a_choisir(patient, lieu=None) -> list:
    """Entités entre lesquelles il faut choisir pour ce patient dans ce lieu (D12).

    Vide si le lieu porte zéro ou une entité active, ou si le patient est déjà rattaché à
    une entité active de ce lieu. ``lieu`` : par défaut, le lieu de vie du patient.
    """
    lieu = lieu if lieu is not None else patient.lieu_de_vie
    entites = entites_actives(lieu)
    if len(entites) < 2:
        return []
    if patient.entite_facturation_id is not None and any(
            e.pk == patient.entite_facturation_id for e in entites):
        return []
    return entites


def question_entite(lieu, entites, designation: str) -> str:
    """« Résidence X facture séparément : EHPAD, SMR. À laquelle rattacher DUPONT Jeanne ? »"""
    noms = ", ".join(e.nom for e in entites)
    return f"{lieu} facture séparément : {noms}. À laquelle rattacher {designation} ?"


def entite_postee(donnees, lieu):
    """Entité active du lieu choisie dans la fenêtre (champ « entite »), ou None."""
    valeur = str(donnees.get("entite") or "").strip()
    if not valeur.isdigit() or lieu is None:
        return None
    return EntiteFacturation.objects.filter(pk=int(valeur), lieu=lieu,
                                            archive_le__isnull=True).first()


def champs_a_reposter(donnees, exclus=("csrfmiddlewaretoken", "entite")) -> list[tuple[str, str]]:
    """Saisie à renvoyer telle quelle avec le choix de la fenêtre (champs cachés)."""
    return [(nom, valeur) for nom in donnees if nom not in exclus
            for valeur in donnees.getlist(nom)]


# --- Doublons probables ---------------------------------------------------------------

def doublons_probables(objet):
    """Objets existants (archivés compris) de même clé de rapprochement que `objet`.

    DÉCISION PROVISOIRE : les parties de la clé que la création rapide ne demande pas
    (code postal d'un lieu, date de naissance absente d'un patient) ne départagent pas.
    """
    if isinstance(objet, Lieu):
        nom = cle(objet.nom_simple or objet.nom_affichage)
        return Lieu.objects.filter(cle_rapprochement__startswith=f"{nom}|")
    if isinstance(objet, Patient):
        debut = f"{cle(objet.nom)}|{cle(objet.prenom)}|"
        qs = Patient.objects.filter(cle_rapprochement__startswith=debut)
        if objet.date_naissance:
            qs = qs.filter(Q(cle_rapprochement=debut + objet.date_naissance.isoformat())
                           | Q(cle_rapprochement=debut))
        return qs.select_related("lieu_de_vie")
    if isinstance(objet, Contact):
        return Contact.objects.filter(cle_rapprochement=objet.calculer_cle())
    raise TypeError(type(objet))

