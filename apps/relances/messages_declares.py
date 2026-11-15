"""Messages des relances déclarés à l'écran « Messages » (``apps.documents.modeles_messages``).

Les textes restent dans ``ParametresRelances`` ; la validation est celle de ses champs
(``models.valider_*``). L'aperçu passe par les fonctions de composition des vrais envois
(``messages.message_relance``, ``html_courrier_relance``, ``message_copie_mise_en_demeure``,
``html_mise_en_demeure``, ``message_declaration``, ``html_declaration``, ``texte_sms``),
avec une copie NON enregistrée des paramètres et l'exemple fictif de
``apps.documents.exemples`` : rien n'est écrit en base.
"""
from __future__ import annotations

from apps.documents import exemples
from apps.documents.modeles_messages import (
    PUBLIC_FAMILLE,
    ApercuMessage,
    ModeleMessage,
    Variable,
    champ_parametre,
    declarer,
    parametres_avec,
    parametres_sans_creer,
    validation_parametres,
)
from regles.relances import CodeEtape, CodeRappel, date_limite_mise_en_demeure

from . import messages
from .models import (
    VARIABLES_DECLARATION,
    VARIABLES_MESSAGE,
    VARIABLES_MISE_EN_DEMEURE,
    VARIABLES_SMS,
    ParametresRelances,
)

EXPLICATIONS = {
    "reference": "la référence à recopier par le payeur : NOM Prénom du patient – numéro de "
                 "facture",
    "numero": "le numéro de la facture",
    "date_facture": "la date de la facture",
    "montant": "le montant total de la facture",
    "solde": "ce qui reste à payer",
    "deja_regle": "ce qui a déjà été payé",
    "echeance": "la date limite de paiement imprimée sur la facture",
    "iban": "votre IBAN (paramètres du cabinet)",
    "bic": "votre BIC (paramètres du cabinet)",
    "ordre_cheque": "le nom à inscrire sur les chèques",
    "signature": "votre prénom et votre nom",
    "telephone": "votre numéro de téléphone",
    "date_lettre": "la date de la lettre",
    "date_limite": "la date limite laissée par la mise en demeure",
    "delai_jours": "le nombre de jours laissés pour payer",
    "defunt": "NOM Prénom de la personne décédée",
    "date_deces": "la date du décès",
    "total": "le total de toutes les factures dues",
    "nombre_factures": "le nombre de factures dues",
    "factures": "la liste des factures dues, une par ligne",
}
ORDRE = ("reference", "numero", "date_facture", "montant", "solde", "deja_regle", "echeance",
         "iban", "bic", "ordre_cheque", "signature", "telephone", "date_lettre", "date_limite",
         "delai_jours", "defunt", "date_deces", "total", "nombre_factures", "factures")


def _variables(permises, retenues=None) -> tuple[Variable, ...]:
    noms = set(permises) if retenues is None else set(retenues) & set(permises)
    return tuple(Variable(n, EXPLICATIONS[n]) for n in ORDRE if n in noms)


VARIABLES_OBJET = _variables(VARIABLES_MESSAGE, ("reference", "numero", "date_facture",
                                                 "montant", "solde", "echeance"))
VARIABLES_CORPS = _variables(VARIABLES_MESSAGE)
VARIABLES_OBJET_MED = _variables(VARIABLES_MISE_EN_DEMEURE,
                                 ("reference", "numero", "date_facture", "montant", "solde",
                                  "echeance", "date_lettre", "date_limite", "delai_jours"))
VARIABLES_MED = _variables(VARIABLES_MISE_EN_DEMEURE)
VARIABLES_DECL = _variables(VARIABLES_DECLARATION)
VARIABLES_TEXTO = _variables(VARIABLES_SMS)

AIDE_PAIEMENT = "Ce texte doit aussi rappeler un moyen de paiement : {iban} ou {ordre_cheque}."
OBLIGATOIRES_RELANCE = ("reference", "date_facture", "solde")

LIBELLES_CANAUX = {
    "email": "e-mail", "sms": "SMS", "courrier_simple": "courrier",
    "recommande_ar": "lettre recommandée avec avis de réception",
    "tache_appel": "appel téléphonique", "tache_decision": "décision à prendre",
}


def _quand(code: str, debut: str = "Proposée"):
    """Phrase « quand » lue dans le calendrier des relances (un paramètre)."""

    def phrase() -> str:
        parametres = parametres_sans_creer(ParametresRelances)
        for etape in parametres.calendrier or ():
            if isinstance(etape, dict) and etape.get("code") == code:
                canaux = [LIBELLES_CANAUX.get(c, c) for c in etape.get("canaux") or ()]
                return (f"{debut} {etape.get('jour')} jours après l'envoi de la facture, dans "
                        f"la revue de la semaine ; part par {', '.join(canaux) or 'e-mail'} "
                        "après votre validation.")
        return "Cette étape n'est pas dans le calendrier actuel des relances."

    return phrase


def _quand_rappel() -> str:
    parametres = parametres_sans_creer(ParametresRelances)
    return (f"Rappel envoyé tous les {parametres.rappel_periode_jours} jours après la dernière "
            "étape, tant que la facture n'est pas payée et que vous n'avez pas arrêté les "
            "relances ; après votre validation.")


def _facture_et_solde():
    facture = exemples.facture()
    return facture, facture.total


PIECE_FACTURE = f"Facture {exemples.NUMERO} (PDF)"


def _apercu_relance(code, *, succession: bool = False):
    def apercu(valeurs: dict) -> ApercuMessage:
        parametres = parametres_avec(ParametresRelances, valeurs)
        facture, solde = _facture_et_solde()
        message = messages.message_relance(facture, code, solde, parametres,
                                           succession=succession)
        lettre = ""
        if code == CodeEtape.RELANCE_3:
            lettre = messages.html_courrier_relance(
                facture, code, solde, exemples.destinataire_lettre(),
                date_lettre=exemples.DATE_LETTRE, parametres=parametres)
        remarques = ()
        if succession:
            remarques = ("Après un décès, chaque relance va au notaire chargé de la "
                         "succession, avec ce texte, quel que soit son rang.",)
        return ApercuMessage(message.objet, message.corps, pieces=(PIECE_FACTURE,),
                             lettre_html=lettre, remarques=remarques)

    return apercu


def _apercu_mise_en_demeure(valeurs: dict) -> ApercuMessage:
    parametres = parametres_avec(ParametresRelances, valeurs)
    facture, solde = _facture_et_solde()
    date_lettre = exemples.DATE_LETTRE
    date_limite = date_limite_mise_en_demeure(date_lettre, parametres.vers_calendrier())
    copie = messages.message_copie_mise_en_demeure(
        facture, solde, date_lettre=date_lettre, date_limite=date_limite, parametres=parametres)
    lettre = messages.html_mise_en_demeure(
        facture, solde, exemples.destinataire_lettre(), date_lettre=date_lettre,
        date_limite=date_limite, parametres=parametres)
    return ApercuMessage(
        copie.objet, copie.corps,
        pieces=("Lettre de mise en demeure (PDF)", PIECE_FACTURE), lettre_html=lettre,
        remarques=("La lettre part en recommandé avec avis de réception ; l'e-mail ci-dessus "
                   "en est la copie. La lettre est datée du jour où vous touchez « Envoyer ».",))


def _apercu_declaration(valeurs: dict) -> ApercuMessage:
    parametres = parametres_avec(ParametresRelances, valeurs)
    lignes = [(exemples.facture(), exemples.MONTANT),
              (exemples.facture(exemples.NUMERO_SUIVANT, exemples.MONTANT_SUIVANT),
               exemples.MONTANT_SUIVANT)]
    patient = exemples.patient()
    message = messages.message_declaration(patient, lignes, parametres=parametres,
                                           date_lettre=exemples.DATE_LETTRE)
    lettre = messages.html_declaration(patient, lignes, exemples.notaire_lettre(),
                                       date_lettre=exemples.DATE_LETTRE, parametres=parametres)
    return ApercuMessage(message.objet, message.corps,
                         pieces=("Lettre de déclaration de créance (PDF)",), lettre_html=lettre,
                         remarques=("Exemple avec deux factures dues : 2026-0000 et "
                                    "2026-0001.",))


def _apercu_sms(valeurs: dict) -> ApercuMessage:
    parametres = parametres_avec(ParametresRelances, valeurs)
    facture, solde = _facture_et_solde()
    return ApercuMessage("", messages.texte_sms(facture, solde, parametres),
                         remarques=("Un SMS ne part que si l'option SMS est active dans les "
                                    "paramètres des relances.",))


def _champ(nom, libelle, variables, obligatoires=(), **options):
    return champ_parametre(ParametresRelances, nom, libelle, variables=variables,
                           obligatoires=obligatoires, **options)


def _relance(code_message, code_etape, libelle, quand, numero):
    return ModeleMessage(
        code=code_message, groupe="Relances", libelle=libelle, quand=quand,
        destinataire="le payeur (ou les contacts que vous cochez)",
        champs=(
            _champ(f"objet_{numero}", "Objet de l'e-mail", VARIABLES_OBJET, ("reference",),
                   reference=True),
            _champ(f"corps_{numero}", "Texte", VARIABLES_CORPS, OBLIGATOIRES_RELANCE,
                   reference=True, aide=AIDE_PAIEMENT),
        ),
        apercu=_apercu_relance(code_etape), valider=validation_parametres(ParametresRelances),
        public=PUBLIC_FAMILLE, exemple=exemples.DESCRIPTION_FACTURE,
    )


def declarer_messages() -> None:
    """Appelé par ``RelancesConfig.ready``."""
    declarer(_relance("relances.relance_1", CodeEtape.RELANCE_1, "Première relance",
                      _quand("relance_1"), "relance_1"))
    declarer(_relance("relances.relance_2", CodeEtape.RELANCE_2, "Deuxième relance",
                      _quand("relance_2"), "relance_2"))
    declarer(_relance("relances.relance_3", CodeEtape.RELANCE_3,
                      "Troisième relance (courrier)", _quand("relance_3"), "relance_3"))
    declarer(_relance("relances.rappel", CodeRappel.RAPPEL, "Rappel périodique",
                      _quand_rappel, "rappel"))
    declarer(ModeleMessage(
        code="relances.mise_en_demeure", groupe="Relances", libelle="Mise en demeure",
        quand=_quand("mise_en_demeure"),
        destinataire="le payeur, ou son représentant légal",
        champs=(
            _champ("objet_mise_en_demeure", "Objet de l'e-mail de copie", VARIABLES_OBJET_MED,
                   ("reference",), reference=True),
            _champ("corps_copie_mise_en_demeure", "Texte de l'e-mail de copie", VARIABLES_MED,
                   ("reference",), reference=True),
            _champ("corps_mise_en_demeure", "Lettre : demande de paiement", VARIABLES_MED,
                   ("reference", "date_facture", "solde", "delai_jours", "date_limite"),
                   reference=True),
            _champ("suite_mise_en_demeure", "Lettre : suite envisagée", VARIABLES_MED),
        ),
        apercu=_apercu_mise_en_demeure, valider=validation_parametres(ParametresRelances),
        public=PUBLIC_FAMILLE, exemple=exemples.DESCRIPTION_FACTURE,
    ))
    declarer(ModeleMessage(
        code="relances.notaire", groupe="Relances", libelle="Relance au notaire (succession)",
        quand=("Après un décès, une fois la déclaration de créance envoyée : les relances "
               "reprennent de zéro avec le notaire, selon son propre calendrier (plus "
               "rapide), avec ce texte quel que soit leur rang."),
        destinataire="le notaire chargé de la succession",
        champs=(
            _champ("objet_succession", "Objet de l'e-mail", VARIABLES_OBJET, ("reference",),
                   reference=True),
            _champ("corps_succession", "Texte", VARIABLES_CORPS, OBLIGATOIRES_RELANCE,
                   reference=True, aide=AIDE_PAIEMENT),
        ),
        apercu=_apercu_relance(CodeEtape.RELANCE_1, succession=True),
        valider=validation_parametres(ParametresRelances), public=PUBLIC_FAMILLE,
        exemple=exemples.DESCRIPTION_FACTURE,
    ))
    declarer(ModeleMessage(
        code="relances.declaration", groupe="Relances",
        libelle="Déclaration de créance à la succession",
        quand=("Premier message après un décès : regroupe toutes les factures dues. Part "
               "d'abord par e-mail seul, après votre validation ; si le notaire n'a pas "
               "répondu dans le délai réglé, la même lettre vous est proposée par courrier."),
        destinataire="le notaire chargé de la succession",
        champs=(
            _champ("objet_declaration", "Objet de l'e-mail", VARIABLES_DECL, ("reference",),
                   reference=True),
            _champ("corps_declaration", "Texte (e-mail et lettre)", VARIABLES_DECL,
                   ("defunt", "factures", "total", "reference"), reference=True,
                   aide=AIDE_PAIEMENT),
        ),
        apercu=_apercu_declaration, valider=validation_parametres(ParametresRelances),
        public=PUBLIC_FAMILLE, exemple="patient EXEMPLE Paul, décédé le 20/10/2026, deux "
                                       "factures dues",
    ))
    declarer(ModeleMessage(
        code="relances.sms", groupe="Relances", libelle="SMS de relance (option)",
        quand="Avec les relances 1 et 2, si l'option SMS est active et un portable connu.",
        destinataire="le payeur",
        champs=(
            _champ("texte_sms", "Texte du SMS", VARIABLES_TEXTO, ("reference",),
                   reference=True, aide="Il doit aussi contenir {solde} ou {montant}."),
        ),
        apercu=_apercu_sms, valider=validation_parametres(ParametresRelances),
        public=PUBLIC_FAMILLE, exemple=exemples.DESCRIPTION_FACTURE,
    ))
