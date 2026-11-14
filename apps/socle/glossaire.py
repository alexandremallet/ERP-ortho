"""Glossaire : les termes du métier expliqués en mots simples (proposition A acceptée le
14/11/2026). Un seul endroit pour toutes les explications :

- la balise ``{% load glossaire %}{% terme "ald" %}`` pose un petit « ? » à côté d'un
  terme ; on le touche, une bulle s'ouvre avec l'explication et un exemple ;
- la page « Lexique » (``socle:lexique``) liste tout, avec une recherche.

Les définitions reprennent le brief (§4 « Glossaire métier », §7 « Règles de gestion »),
reformulées pour quelqu'un qui n'est ni du métier ni informaticien. Les montants cités
sont des EXEMPLES tirés du brief (« par exemple 2,50 € ») : les valeurs en vigueur sont
dans les paramètres (grille des tarifs), jamais ici.

Règle tenue par les tests : un sigle (mot en majuscules) employé dans une explication a
lui-même sa fiche dans ce glossaire.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Terme:
    code: str
    libelle: str
    explication: str
    exemple: str = ""

    @property
    def court(self) -> str:
        """Libellé sans sa précision : « ALD », « Circuit A », « Ticket modérateur »."""
        return self.libelle.split(" (")[0].split(" — ")[0]

    @property
    def texte_recherche(self) -> str:
        return sans_accents(" ".join((self.libelle, self.explication, self.exemple)))


def sans_accents(texte: str) -> str:
    """Minuscules sans accents, pour une recherche qui ignore « é » / « e »."""
    decompose = unicodedata.normalize("NFKD", texte or "")
    return "".join(c for c in decompose if not unicodedata.combining(c)).casefold()


_TERMES = (
    # --- Assurance Maladie et prise en charge ----------------------------------------
    Terme("ald", "ALD (affection de longue durée)",
          "Maladie longue et coûteuse reconnue par l'Assurance Maladie, par exemple un "
          "diabète ou une maladie de Parkinson. Les soins liés à cette maladie sont "
          "remboursés à 100 %.",
          "Un bilan de déglutition lié à une maladie de Parkinson reconnue en ALD : "
          "l'Assurance Maladie paie tout, la famille ne reçoit aucune facture."),
    Terme("assurance_maladie", "Assurance Maladie (la « Sécu »)",
          "L'organisme public qui rembourse les soins. Il verse sa part directement à "
          "l'orthophoniste quand la carte Vitale ou l'attestation de droits est présente."),
    Terme("cpam", "CPAM",
          "Caisse primaire d'assurance maladie : le bureau local de l'Assurance Maladie, "
          "celui qui fait les virements."),
    Terme("part_obligatoire", "Part de l'Assurance Maladie",
          "Ce que l'Assurance Maladie verse elle-même pour un acte : en général 60 % du "
          "prix, et 100 % pour un soin lié à une ALD.",
          "Par exemple 53,02 € sur un bilan à 88,37 €."),
    Terme("ticket_moderateur", "Ticket modérateur (« part mutuelle »)",
          "La part du prix que l'Assurance Maladie ne paie pas, hors ALD (environ 40 %). "
          "Elle est facturée au payeur, qui se fait ensuite rembourser par sa mutuelle.",
          "Par exemple 35,35 € sur un bilan à 88,37 €."),
    Terme("carte_vitale", "Carte Vitale",
          "La carte verte d'assuré du patient. Lue dans Soins 2000, elle permet de faire "
          "payer l'Assurance Maladie."),
    Terme("attestation_droits", "Attestation de droits",
          "Papier de l'Assurance Maladie qui prouve que le patient est assuré. Il remplace "
          "la carte Vitale : avec l'un ou l'autre, on peut faire payer l'Assurance "
          "Maladie.",
          "Sans carte ni attestation le jour du bilan, la famille reçoit la facture du "
          "montant total."),
    Terme("feuille_soins", "Feuille de soins (papier)",
          "Formulaire envoyé au payeur après le paiement d'une facture du montant total, "
          "pour qu'il se fasse rembourser par l'Assurance Maladie."),
    Terme("dotation_globale", "Dotation globale",
          "L'établissement reçoit un budget pour payer lui-même les soins de ses "
          "résidents : c'est lui qu'on facture, pas l'Assurance Maladie ni la famille."),
    Terme("ehpad", "EHPAD",
          "Maison de retraite médicalisée (établissement d'hébergement pour personnes "
          "âgées dépendantes)."),
    Terme("smr", "SMR (soins médicaux et de réadaptation)",
          "Service de soins de suite, parfois dans le même bâtiment qu'un EHPAD, mais "
          "facturé à part."),
    Terme("entite_facturation", "Entité de facturation",
          "Destinataire séparé des factures sur un même site.",
          "Un EHPAD et un SMR à la même adresse reçoivent chacun leurs propres factures."),
    Terme("idec", "IDEC",
          "Infirmière coordinatrice d'un EHPAD : c'est souvent elle qui demande les bilans."),

    # --- Circuits de facturation -----------------------------------------------------
    Terme("circuit", "Circuit de facturation",
          "Le chemin du paiement d'un acte : qui paie, et quelle facture part. Le logiciel "
          "le choisit seul d'après le lieu, la carte Vitale ou l'attestation, l'ordonnance "
          "et l'ALD ; il y en a six, de A à F."),
    Terme("circuit_a", "Circuit A — établissement, facture par patient",
          "L'établissement paie lui-même les soins (dotation globale) et reçoit une facture "
          "par patient."),
    Terme("circuit_b", "Circuit B — établissement, facture du mois",
          "L'établissement paie lui-même les soins (dotation globale) et reçoit une seule "
          "facture par mois pour tous ses résidents."),
    Terme("circuit_c", "Circuit C — Assurance Maladie à 100 % (ALD)",
          "Carte Vitale ou attestation présente, ordonnance en règle, soin lié à une ALD : "
          "l'Assurance Maladie paie tout. Aucune facture à la famille."),
    Terme("circuit_d", "Circuit D — Assurance Maladie et ticket modérateur",
          "Carte Vitale ou attestation présente, ordonnance en règle, sans ALD : "
          "l'Assurance Maladie paie sa part et le payeur reçoit la facture du ticket "
          "modérateur."),
    Terme("circuit_e", "Circuit E — en attente",
          "Il manque quelque chose (ordonnance absente ou à corriger, ALD à préciser) : on "
          "écrit au médecin et on attend sa réponse avant de facturer."),
    Terme("circuit_f", "Circuit F — tout au payeur",
          "Ni carte Vitale ni attestation, ou ordonnance jamais corrigée : le payeur reçoit "
          "la facture du montant total et se fait rembourser ensuite."),

    # --- Actes et tarifs ---------------------------------------------------------------
    Terme("ngap", "NGAP (nomenclature)",
          "La liste officielle des actes de soins et de leur coefficient, publiée par "
          "l'Assurance Maladie. Le prix d'un acte en découle."),
    Terme("amo", "AMO (lettre-clé)",
          "Prix en euros d'un « point » d'acte d'orthophonie. Prix d'un acte = son "
          "coefficient × la valeur de l'AMO.",
          "Par exemple 33,99 × 2,60 € = 88,37 €."),
    Terme("cotation", "Cotation",
          "Le code et le coefficient d'un acte, tels qu'ils figurent dans la NGAP. "
          "C'est la cotation qui donne le prix.",
          "Par exemple « AMO 33,99 » pour un bilan de la déglutition."),
    Terme("bilan_initial", "Bilan initial",
          "Le premier bilan d'un patient pour un trouble donné."),
    Terme("bilan_renouvellement", "Bilan de renouvellement",
          "Un nouveau bilan qui fait suite à un premier. Son coefficient est environ 30 % "
          "plus bas.",
          "Par exemple 23,79 au lieu de 33,99, soit 61,85 € au lieu de 88,37 €."),
    Terme("crbo", "CRBO (compte rendu de bilan)",
          "Le compte rendu écrit après un bilan et envoyé au médecin."),
    Terme("if", "IF (indemnité forfaitaire de déplacement)",
          "Somme fixe pour le déplacement chez le patient, une seule fois par visite (même "
          "date, même lieu), quel que soit le nombre de patients vus. Il en existe trois : "
          "IFD, IFN et IFS."),
    Terme("ifd", "IFD",
          "L'indemnité forfaitaire de déplacement habituelle, appliquée par défaut.",
          "Par exemple 2,50 €."),
    Terme("ifn", "IFN",
          "Indemnité forfaitaire plus élevée, réservée à quelques actes précis de la NGAP.",
          "Par exemple 4 € pour les actes de cotation 15,6 et 15,7."),
    Terme("ifs", "IFS",
          "Indemnité forfaitaire plus élevée pour un patient qui sort de l'hôpital, pendant "
          "un temps limité.",
          "Par exemple 4 €, jusqu'au 35e jour après l'hospitalisation."),
    Terme("ik", "IK (indemnité kilométrique)",
          "Somme payée pour les kilomètres de l'aller-retour, après avoir retiré quelques "
          "kilomètres (l'abattement). Une seule fois par visite.",
          "Par exemple 30 km aller-retour, moins 4 km, à 0,38 € : 26 × 0,38 = 9,88 €."),
    Terme("deplacement", "Déplacement",
          "L'IF et les IK d'une visite. Ils sont facturés une seule fois par visite, sur un "
          "seul des actes de la journée dans ce lieu."),

    # --- Ordonnances et médecins -------------------------------------------------------
    Terme("prescripteur", "Prescripteur",
          "Le médecin qui a écrit l'ordonnance."),
    Terme("ordonnance_conforme", "Ordonnance conforme",
          "Ordonnance qui contient tout ce qu'il faut pour être remboursée : signature, "
          "date, nom du patient, bon intitulé de l'acte, mention ALD si besoin."),
    Terme("ordonnance_regularisation", "Ordonnance de régularisation",
          "Nouvelle ordonnance demandée au médecin pour corriger la première. Elle porte la "
          "date du jour où le médecin l'écrit, jamais une date passée."),
    Terme("a_domicile", "Mention « à domicile »",
          "Mots écrits par le médecin sur l'ordonnance pour dire que le soin se fait là où "
          "vit le patient. Il la faut pour facturer le déplacement, sur un seul acte par "
          "visite."),
    Terme("ordonnance_bizone", "Ordonnance bizone",
          "Ordonnance en deux parties : en haut les soins liés à l'ALD (remboursés à "
          "100 %), en bas les autres."),
    Terme("rpps", "RPPS",
          "Numéro national d'un professionnel de santé, à 11 chiffres."),
    Terme("adeli", "ADELI",
          "Ancien numéro d'un professionnel de santé, à 9 chiffres, remplacé peu à peu par "
          "le RPPS."),
    Terme("apicrypt", "Apicrypt",
          "Messagerie protégée qu'utilisent beaucoup de médecins pour recevoir des "
          "documents médicaux."),
    Terme("mssante", "MSSanté",
          "La messagerie protégée officielle des professionnels de santé."),
    Terme("dmp", "DMP (dossier médical partagé)",
          "Le dossier médical en ligne du patient, où l'on dépose ses comptes rendus."),
    Terme("soins2000", "Soins 2000",
          "Le logiciel agréé qui lit la carte Vitale et envoie les feuilles de soins "
          "électroniques à l'Assurance Maladie. Ce logiciel-ci ne le remplace pas : il "
          "prépare la saisie."),
    Terme("scor", "SCOR",
          "L'envoi de la photo de l'ordonnance à l'Assurance Maladie, fait dans Soins 2000, "
          "comme preuve de la prescription."),
    Terme("cps", "CPS (carte du professionnel de santé)",
          "La carte de l'orthophoniste, protégée par un code secret. Ce logiciel ne demande "
          "et ne garde jamais ce code."),

    # --- Patients et payeurs -------------------------------------------------------------
    Terme("payeur", "Payeur",
          "La personne qui reçoit la facture d'un patient : le patient lui-même, un proche "
          "ou son représentant légal."),
    Terme("mesure_protection", "Mesure de protection",
          "Tutelle, curatelle ou habilitation familiale : une personne désignée (le "
          "représentant légal) gère les affaires du patient. Factures et relances lui sont "
          "adressées."),
    Terme("representant_legal", "Représentant légal",
          "La personne désignée par le juge pour gérer les affaires d'un patient protégé "
          "(tuteur, curateur…)."),

    # --- Paiements et relances ----------------------------------------------------------
    Terme("creance", "Créance",
          "Une somme qu'on attend de quelqu'un (Assurance Maladie, payeur ou "
          "établissement) pour un acte, qu'une facture soit déjà partie ou non."),
    Terme("reste_du", "Reste dû",
          "Ce qu'il reste à payer sur une facture après les paiements déjà reçus.",
          "Par exemple, facture de 35,35 € et 20 € déjà reçus : reste dû 15,35 €."),
    Terme("anciennete", "Ancienneté",
          "Nombre de jours écoulés depuis la date de la facture."),
    Terme("reference_paiement", "Référence de paiement",
          "Le nom (en majuscules) et le prénom du patient, suivis du numéro de facture. Le "
          "payeur la recopie dans son virement : on sait ainsi quelle facture est payée."),
    Terme("rapprochement", "Rapprochement bancaire",
          "Relier une ligne du relevé de banque à la facture (ou aux factures) qu'elle "
          "paie."),
    Terme("remise_cheques", "Remise de chèques",
          "Plusieurs chèques déposés ensemble à la banque : ils n'apparaissent qu'en une "
          "seule ligne sur le relevé."),
    Terme("trop_percu", "Trop-perçu",
          "Argent reçu en plus de ce qui était dû, à rembourser ou à reporter sur une "
          "autre facture."),
    Terme("relance", "Relance",
          "Rappel envoyé quand une facture n'est pas payée à temps : e-mail, courrier ou "
          "appel."),
    Terme("mise_en_demeure", "Mise en demeure",
          "Dernier rappel, par lettre recommandée avec avis de réception, avant une action "
          "en justice. Il donne un délai précis pour payer.",
          "Par exemple 15 jours."),
    Terme("revue_hebdomadaire", "Revue de la semaine",
          "La séance hebdomadaire de suivi : importer le relevé de banque, relier les "
          "paiements, saisir les chèques, valider les relances, passer les appels."),
)

GLOSSAIRE: dict[str, Terme] = {t.code: t for t in _TERMES}


def terme(code: str) -> Terme | None:
    return GLOSSAIRE.get((code or "").strip().lower())


def tous() -> list[Terme]:
    """Toutes les fiches, par ordre alphabétique du libellé (sans tenir compte des accents)."""
    return sorted(GLOSSAIRE.values(), key=lambda t: sans_accents(t.libelle))


def chercher(texte: str) -> list[Terme]:
    """Fiches dont le libellé, l'explication ou l'exemple contient tous les mots cherchés."""
    mots = sans_accents(texte).split()
    if not mots:
        return tous()
    return [t for t in tous() if all(m in t.texte_recherche for m in mots)]
