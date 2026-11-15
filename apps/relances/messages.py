"""Textes des relances et de la mise en demeure (brief §6.7 « Contenu », §7 « Référence de
paiement », règle 6 de relance, annexe G).

Les modèles viennent de ``ParametresRelances`` ; seules les variables de
``models.VARIABLES_*`` y sont permises. Chaque message porte la référence « NOM Prénom du
patient – n° de facture », le montant, la date de la facture et les moyens de paiement ;
aucun intitulé d'acte, aucune note de séance ni donnée clinique (brief §7 Factures,
règle 3). Les lettres (relance par courrier, mise en demeure) sont rendues en HTML
autonome depuis ``templates/relances/pdf/``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.template.loader import render_to_string

from apps.documents.envois import adresse_postale_du_contact
from apps.facturation.messages import date_fr, euros, iban_lisible, signature
from apps.socle.models import ParametresCabinet
from regles.relances import CodeEtape, CodeRappel, code_etape

from .models import ParametresRelances


@dataclass(frozen=True)
class Message:
    objet: str
    corps: str


def _une_ligne(texte: str) -> str:
    """Une seule ligne ; les espaces insécables des montants sont gardés."""
    return re.sub(r"[ \t\r\n]+", " ", texte).strip()


class ReferenceAbsente(ValueError):
    """Garde-fou : la référence de paiement manque dans un message (§7, règle 1)."""


def variables(facture, solde: Decimal, *, cabinet: ParametresCabinet | None = None,
              parametres: ParametresRelances | None = None, date_lettre: date | None = None,
              date_limite: date | None = None, delai_jours: int | None = None) -> dict[str, str]:
    """Valeurs des variables des modèles : rien que la facture, son solde et le cabinet."""
    cabinet = cabinet or ParametresCabinet.charger()
    parametres = parametres or ParametresRelances.charger()
    total = Decimal(facture.total)
    return {
        "reference": facture.reference_paiement,
        "numero": facture.numero,
        "date_facture": date_fr(facture.date_emission),
        "montant": euros(total),
        "solde": euros(solde),
        "deja_regle": euros(total - Decimal(solde)),
        "echeance": date_fr(facture.echeance),
        "iban": iban_lisible(cabinet.iban),
        "bic": (cabinet.bic or "").upper(),
        "ordre_cheque": cabinet.ordre_cheques,
        "signature": signature(cabinet),
        "telephone": parametres.telephone_rappel or cabinet.telephone,
        "date_lettre": date_fr(date_lettre),
        "date_limite": date_fr(date_limite),
        "delai_jours": str(delai_jours) if delai_jours is not None else "",
    }


def _exiger_reference(facture, *textes: str) -> None:
    reference = facture.reference_paiement
    if not reference or any(reference not in t for t in textes):
        raise ReferenceAbsente("La référence de paiement manque dans le message.")


ETAPES_A_MESSAGE = (CodeEtape.RELANCE_1, CodeEtape.RELANCE_2, CodeEtape.RELANCE_3,
                    CodeRappel.RAPPEL)


def message_relance(facture, code, solde: Decimal,
                    parametres: ParametresRelances | None = None, *,
                    succession: bool = False) -> Message:
    """Objet et corps de l'e-mail (ou du courrier) d'une relance 1, 2, 3 ou d'un rappel
    périodique. ``succession`` : patient décédé, message au notaire chargé de la
    succession (décision D45), quel que soit le rang de la relance."""
    code = code_etape(code)
    if code not in ETAPES_A_MESSAGE:
        raise ValueError("Seules les relances 1 à 3 et les rappels ont un message de relance.")
    parametres = parametres or ParametresRelances.charger()
    if succession:
        modele_objet, modele_corps = parametres.modeles_succession()
    else:
        modele_objet, modele_corps = parametres.modeles_etape(code)
    valeurs = variables(facture, solde, parametres=parametres)
    objet = _une_ligne(modele_objet.format(**valeurs))
    corps = modele_corps.format(**valeurs)
    _exiger_reference(facture, objet, corps)
    return Message(objet=objet, corps=corps)


def texte_sms(facture, solde: Decimal, parametres: ParametresRelances | None = None) -> str:
    """SMS : référence et montant seulement, aucune donnée de santé."""
    parametres = parametres or ParametresRelances.charger()
    valeurs = {"reference": facture.reference_paiement, "solde": euros(solde),
               "montant": euros(facture.total)}
    texte = _une_ligne(parametres.texte_sms.format(**valeurs))
    _exiger_reference(facture, texte)
    return texte


def _cabinet(cabinet: ParametresCabinet) -> dict:
    identite = " ".join(p for p in (cabinet.civilite, cabinet.prenom, cabinet.nom) if p)
    ville = " ".join(p for p in (cabinet.code_postal, cabinet.ville) if p)
    return {
        "identite": identite,
        "adresse": [l for l in (cabinet.adresse_ligne1, cabinet.adresse_ligne2, ville) if l],
        "telephone": cabinet.telephone,
        "email": cabinet.email,
        "adeli": cabinet.numero_adeli,
        "rpps": cabinet.numero_rpps,
        "ville": cabinet.ville,
        "signature": cabinet.signature_comptes_rendus or signature(cabinet),
    }


def _destinataire(contact) -> dict:
    """Bloc destinataire d'une lettre : un contact, ou ``{"nom", "adresse": [lignes]}``
    déjà prêt (établissement destinataire d'une facture d'établissement)."""
    if isinstance(contact, dict):
        return {"nom": contact.get("nom", ""), "adresse": list(contact.get("adresse", []))}
    adresse = adresse_postale_du_contact(contact) if contact is not None else None
    if adresse is None:
        nom = str(contact) if contact is not None else ""
        return {"nom": nom, "adresse": []}
    lignes = adresse.en_texte().splitlines()
    return {"nom": lignes[0], "adresse": lignes[1:]}


def _rappel_facture(facture, solde: Decimal, cabinet: ParametresCabinet) -> dict:
    """Résumé de la facture, sans ses lignes : aucun intitulé d'acte (§7 Factures, règle 3)."""
    total = Decimal(facture.total)
    return {
        "numero": facture.numero,
        "reference": facture.reference_paiement,
        "date": date_fr(facture.date_emission),
        "echeance": date_fr(facture.echeance),
        "montant": euros(total),
        "deja_regle": euros(total - Decimal(solde)),
        "solde": euros(solde),
        "iban": iban_lisible(cabinet.iban),
        "bic": (cabinet.bic or "").upper(),
        "ordre_cheques": cabinet.ordre_cheques,
    }


def _paragraphes(texte: str) -> list[str]:
    return [p.strip() for p in texte.split("\n\n") if p.strip()]


def html_courrier_relance(facture, code, solde: Decimal, destinataire, *,
                          date_lettre: date,
                          parametres: ParametresRelances | None = None,
                          succession: bool = False) -> str:
    """Lettre de relance et rappel de la facture, rendus ensemble : un seul PDF par
    courrier (``apps.documents.envois`` : un courrier porte exactement un PDF)."""
    parametres = parametres or ParametresRelances.charger()
    cabinet = ParametresCabinet.charger()
    message = message_relance(facture, code, solde, parametres, succession=succession)
    return render_to_string("relances/pdf/relance.html", {
        "cabinet": _cabinet(cabinet),
        "destinataire": _destinataire(destinataire),
        "date_lettre": date_fr(date_lettre),
        "objet": message.objet,
        "paragraphes": _paragraphes(message.corps),
        "rappel": _rappel_facture(facture, solde, cabinet),
        "pied_de_page": cabinet.pied_de_page_factures,
    })


SALUTATION_ORDINAIRE = "Madame, Monsieur,"
SALUTATION_NOTAIRE = "Maître,"


def adresser_au_notaire(texte: str) -> str:
    """Après un décès, les messages vont au notaire (D45) : « Madame, Monsieur, » en tête
    d'un texte devient « Maître, »."""
    if texte.startswith(SALUTATION_ORDINAIRE):
        return SALUTATION_NOTAIRE + texte[len(SALUTATION_ORDINAIRE):]
    return texte


def html_mise_en_demeure(facture, solde: Decimal, destinataire, *, date_lettre: date,
                         date_limite: date, parametres: ParametresRelances | None = None,
                         succession: bool = False) -> str:
    """Lettre de mise en demeure (§7 Règles de relance, règle 6) : date, coordonnées du
    créancier et du débiteur, mention « MISE EN DEMEURE », résumé de la créance, demande
    de paiement, délai précis et date limite en clair, suite envisagée, signature."""
    parametres = parametres or ParametresRelances.charger()
    cabinet = ParametresCabinet.charger()
    delai = int(parametres.delai_mise_en_demeure_jours)
    valeurs = variables(facture, solde, cabinet=cabinet, parametres=parametres,
                        date_lettre=date_lettre, date_limite=date_limite, delai_jours=delai)
    demande = parametres.corps_mise_en_demeure.format(**valeurs)
    suite = parametres.suite_mise_en_demeure.format(**valeurs)
    objet = _une_ligne(parametres.objet_mise_en_demeure.format(**valeurs))
    _exiger_reference(facture, demande, objet)
    return render_to_string("relances/pdf/mise_en_demeure.html", {
        "cabinet": _cabinet(cabinet),
        "destinataire": _destinataire(destinataire),
        "date_lettre": date_fr(date_lettre),
        "objet": objet,
        "demande": _paragraphes(demande),
        "suite": _paragraphes(suite),
        "delai_jours": delai,
        "date_limite": date_fr(date_limite),
        "salutation": "Maître" if succession else "Madame, Monsieur",
        "rappel": _rappel_facture(facture, solde, cabinet),
        "pied_de_page": cabinet.pied_de_page_factures,
    })


def message_copie_mise_en_demeure(facture, solde: Decimal, *, date_lettre: date,
                                  date_limite: date,
                                  parametres: ParametresRelances | None = None,
                                  succession: bool = False) -> Message:
    parametres = parametres or ParametresRelances.charger()
    valeurs = variables(facture, solde, parametres=parametres, date_lettre=date_lettre,
                        date_limite=date_limite,
                        delai_jours=int(parametres.delai_mise_en_demeure_jours))
    objet = _une_ligne(parametres.objet_mise_en_demeure.format(**valeurs))
    corps = parametres.corps_copie_mise_en_demeure.format(**valeurs)
    if succession:
        corps = adresser_au_notaire(corps)
    _exiger_reference(facture, objet, corps)
    return Message(objet=objet, corps=corps)


# --- Déclaration de créance à la succession (décision du 14/11/2026) -----------------------


NUMEROS_MAX_REFERENCE = 3


def reference_succession(patient, factures) -> str:
    """Référence à rappeler, portée aussi par l'objet (décision D93 du 15/11/2026) :
    celle de la facture s'il n'y en a qu'une (« NOM Prénom – n° de facture »), sinon
    « NOM Prénom – n°1, n°2 » ; au-delà de trois numéros, « NOM Prénom – n°1, n°2, n°3
    et 2 autres » pour rester lisible (la liste complète est dans le texte)."""
    factures = list(factures)
    if len(factures) == 1 and factures[0].reference_paiement:
        return factures[0].reference_paiement
    numeros = [f.numero for f in factures]
    texte = ", ".join(numeros[:NUMEROS_MAX_REFERENCE])
    reste = len(numeros) - NUMEROS_MAX_REFERENCE
    if reste > 0:
        texte += f" et {reste} autre{'s' if reste > 1 else ''}"
    return f"{patient.reference} – {texte}"


def _lignes_factures(lignes) -> list[dict]:
    """Une entrée par facture due : numéro, date, montant, déjà réglé, reste à payer.
    Rien d'autre (aucun intitulé d'acte : §7 Factures, règle 3)."""
    resultat = []
    for facture, solde in lignes:
        total = Decimal(facture.total)
        resultat.append({
            "numero": facture.numero, "date": date_fr(facture.date_emission),
            "montant": euros(total), "deja_regle": euros(total - Decimal(solde)),
            "solde": euros(solde),
        })
    return resultat


def variables_declaration(patient, lignes, *, cabinet: ParametresCabinet | None = None,
                          parametres: ParametresRelances | None = None,
                          date_lettre: date | None = None) -> dict[str, str]:
    cabinet = cabinet or ParametresCabinet.charger()
    parametres = parametres or ParametresRelances.charger()
    lignes = list(lignes)
    total = sum((Decimal(s) for _, s in lignes), Decimal("0.00"))
    texte_factures = "\n".join(
        f"- facture n° {l['numero']} du {l['date']} : {l['montant']}, reste à payer "
        f"{l['solde']}" for l in _lignes_factures(lignes))
    return {
        "defunt": patient.reference,
        "date_deces": date_fr(patient.date_deces),
        "reference": reference_succession(patient, [f for f, _ in lignes]),
        "total": euros(total),
        "nombre_factures": str(len(lignes)),
        "factures": texte_factures,
        "iban": iban_lisible(cabinet.iban),
        "bic": (cabinet.bic or "").upper(),
        "ordre_cheque": cabinet.ordre_cheques,
        "signature": signature(cabinet),
        "telephone": parametres.telephone_rappel or cabinet.telephone,
        "date_lettre": date_fr(date_lettre),
    }


def message_declaration(patient, lignes, *, parametres: ParametresRelances | None = None,
                        date_lettre: date | None = None) -> Message:
    """Objet et texte de la déclaration de créance (e-mail ; même texte dans la lettre)."""
    parametres = parametres or ParametresRelances.charger()
    valeurs = variables_declaration(patient, lignes, parametres=parametres,
                                    date_lettre=date_lettre)
    modele_objet, modele_corps = parametres.modeles_declaration()
    objet = _une_ligne(modele_objet.format(**valeurs))
    corps = modele_corps.format(**valeurs)
    # Décision D93 : la référence figure dans l'objet comme dans le texte.
    if valeurs["reference"] not in corps or valeurs["reference"] not in objet:
        raise ReferenceAbsente("La référence de paiement manque dans le message.")
    return Message(objet=objet, corps=corps)


def html_declaration(patient, lignes, destinataire, *, date_lettre: date,
                     parametres: ParametresRelances | None = None) -> str:
    """Lettre de déclaration de créance : date, coordonnées du cabinet et du notaire,
    objet, texte (factures dues), tableau des factures et total, moyens de paiement,
    référence à rappeler, signature. Aucune donnée clinique."""
    parametres = parametres or ParametresRelances.charger()
    cabinet = ParametresCabinet.charger()
    lignes = list(lignes)
    message = message_declaration(patient, lignes, parametres=parametres,
                                  date_lettre=date_lettre)
    valeurs = variables_declaration(patient, lignes, cabinet=cabinet, parametres=parametres,
                                    date_lettre=date_lettre)
    return render_to_string("relances/pdf/declaration.html", {
        "cabinet": _cabinet(cabinet),
        "destinataire": _destinataire(destinataire),
        "date_lettre": date_fr(date_lettre),
        "objet": message.objet,
        "paragraphes": _paragraphes(message.corps),
        "factures": _lignes_factures(lignes),
        "total": valeurs["total"],
        "reference": valeurs["reference"],
        "iban": valeurs["iban"],
        "bic": valeurs["bic"],
        "ordre_cheques": cabinet.ordre_cheques,
        "pied_de_page": cabinet.pied_de_page_factures,
    })
