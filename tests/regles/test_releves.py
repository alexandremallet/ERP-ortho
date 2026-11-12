"""Lecture des relevés bancaires OFX et CSV (brief §6.6, §9 Relevé bancaire).

Relevés fictifs écrits ici : le format définitif se fixera sur un relevé anonymisé (§14).
"""

from dataclasses import FrozenInstanceError
from datetime import date
from decimal import Decimal

import pytest

from regles.releves import OperationReleve, ProfilCSV, ReleveIllisible, lire_csv, lire_ofx

D = Decimal

OFX_1 = """OFXHEADER:100
DATA:OFXSGML
VERSION:102
SECURITY:NONE
ENCODING:USASCII
CHARSET:1252

<OFX>
<SIGNONMSGSRSV1><SONRS><STATUS><CODE>0<SEVERITY>INFO</STATUS><DTSERVER>20260406</SONRS></SIGNONMSGSRSV1>
<BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>EUR
<BANKTRANLIST>
<DTSTART>20260330
<DTEND>20260406
<STMTTRN>
<TRNTYPE>CREDIT
<DTPOSTED>20260401
<TRNAMT>35.35
<FITID>FIT0001
<NAME>VIR SEPA TESTARD ODETTE
<MEMO>REF 2026-0042
</STMTTRN>
<STMTTRN>
<TRNTYPE>CREDIT
<DTPOSTED>20260402120000.000[+2:CEST]
<TRNAMT>203,24
<FITID>FIT0002
<NAME>VIR CPAM DU NORD
</STMTTRN>
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20260403
<TRNAMT>-54.10
<FITID>FIT0003
<NAME>PRLV FOURNISSEUR &amp; CIE
<MEMO>PRLV FOURNISSEUR &amp; CIE
</STMTTRN>
</BANKTRANLIST>
<LEDGERBAL><BALAMT>1234.56<DTASOF>20260406</LEDGERBAL>
</STMTRS></STMTTRNRS></BANKMSGSRSV1>
</OFX>
"""

OFX_2 = """﻿<?xml version="1.0" encoding="UTF-8" standalone="no"?>
<?OFX OFXHEADER="200" VERSION="220" SECURITY="NONE" OLDFILEUID="NONE" NEWFILEUID="NONE"?>
<OFX>
  <BANKMSGSRSV1>
    <STMTTRNRS>
      <STMTRS>
        <CURDEF>EUR</CURDEF>
        <BANKTRANLIST>
          <DTSTART>20260330</DTSTART>
          <DTEND>20260406</DTEND>
          <STMTTRN>
            <TRNTYPE>CREDIT</TRNTYPE>
            <DTPOSTED>20260401</DTPOSTED>
            <TRNAMT>+88.37</TRNAMT>
            <FITID>X-1</FITID>
            <NAME>VIR LEFÈVRE ÉLISE</NAME>
          </STMTTRN>
          <STMTTRN><TRNTYPE>CREDIT</TRNTYPE><DTPOSTED>20260405</DTPOSTED><TRNAMT>123.72</TRNAMT><FITID>X-2</FITID><NAME>REMISE CHEQUES</NAME><MEMO>BORDEREAU 0001234</MEMO></STMTTRN>
        </BANKTRANLIST>
      </STMTRS>
    </STMTTRNRS>
  </BANKMSGSRSV1>
</OFX>
"""


def test_lire_ofx_1_sgml():
    assert lire_ofx(OFX_1) == (
        OperationReleve(date(2026, 4, 1), "VIR SEPA TESTARD ODETTE REF 2026-0042", D("35.35"), "FIT0001"),
        OperationReleve(date(2026, 4, 2), "VIR CPAM DU NORD", D("203.24"), "FIT0002"),
        OperationReleve(date(2026, 4, 3), "PRLV FOURNISSEUR & CIE", D("-54.10"), "FIT0003"),
    )


def test_lire_ofx_2_xml():
    assert lire_ofx(OFX_2) == (
        OperationReleve(date(2026, 4, 1), "VIR LEFÈVRE ÉLISE", D("88.37"), "X-1"),
        OperationReleve(date(2026, 4, 5), "REMISE CHEQUES BORDEREAU 0001234", D("123.72"), "X-2"),
    )


def test_ofx_montants_en_decimal():
    for operation in lire_ofx(OFX_1) + lire_ofx(OFX_2):
        assert isinstance(operation.montant, Decimal)


def test_ofx_balises_en_minuscules():
    texte = "<ofx><stmttrn><dtposted>20260401<trnamt>1.00<name>VIR</stmttrn></ofx>"
    assert lire_ofx(texte) == (OperationReleve(date(2026, 4, 1), "VIR", D("1.00"), ""),)


def test_ofx_1_sans_balise_fermante_de_transaction():
    texte = (
        "<OFX><BANKTRANLIST>\n<STMTTRN>\n<DTPOSTED>20260401\n<TRNAMT>1.00\n<NAME>A\n"
        "<STMTTRN>\n<DTPOSTED>20260402\n<TRNAMT>2.00\n<NAME>B\n</BANKTRANLIST></OFX>"
    )
    assert [o.montant for o in lire_ofx(texte)] == [D("1.00"), D("2.00")]


@pytest.mark.parametrize(
    "texte",
    [
        "",
        "OFXHEADER:100\n<OFX><BANKTRANLIST></BANKTRANLIST></OFX>",
        "Date;Libellé;Montant\n01/04/2026;VIR;12,00\n",
    ],
)
def test_ofx_sans_transaction_illisible(texte):
    with pytest.raises(ReleveIllisible):
        lire_ofx(texte)


@pytest.mark.parametrize(
    ("bloc", "rang_attendu"),
    [
        ("<DTPOSTED>2026-04-01<TRNAMT>1.00", 2),  # date mal formée
        ("<DTPOSTED>20261301<TRNAMT>1.00", 2),  # mois 13
        ("<TRNAMT>1.00", 2),  # sans date
        ("<DTPOSTED>20260401<TRNAMT>abc", 2),
        ("<DTPOSTED>20260401<TRNAMT>1,234.56", 2),  # milliers ambigus
        ("<DTPOSTED>20260401", 2),  # sans montant
    ],
)
def test_ofx_transaction_illisible_situee(bloc, rang_attendu):
    texte = (
        "<OFX><STMTTRN><DTPOSTED>20260401<TRNAMT>1.00<NAME>OK</STMTTRN>"
        f"<STMTTRN>{bloc}<NAME>KO</STMTTRN></OFX>"
    )
    with pytest.raises(ReleveIllisible) as erreur:
        lire_ofx(texte)
    assert erreur.value.numero_ligne == rang_attendu


# --- CSV ---------------------------------------------------------------------------------

PROFIL_MONTANT = ProfilCSV(
    separateur=";",
    colonne_date=0,
    format_date="%d/%m/%Y",
    colonne_libelle=1,
    colonne_montant=2,
    separateur_decimal=",",
    lignes_entete_a_ignorer=1,
)

CSV_MONTANT = (
    "﻿Date;Libellé;Montant\r\n"
    "01/04/2026;VIR SEPA TESTARD ODETTE;35,35\r\n"
    "\r\n"
    '02/04/2026;"VIR CPAM; DU NORD";1 203,24\r\n'
    "03/04/2026;PRLV FOURNISSEUR;-54,10\r\n"
    "04/04/2026;FRAIS;− 1.234,50\r\n"
    ";;\r\n"
)


def test_lire_csv_colonne_montant_unique():
    assert lire_csv(CSV_MONTANT, PROFIL_MONTANT) == (
        OperationReleve(date(2026, 4, 1), "VIR SEPA TESTARD ODETTE", D("35.35")),
        OperationReleve(date(2026, 4, 2), "VIR CPAM; DU NORD", D("1203.24")),
        OperationReleve(date(2026, 4, 3), "PRLV FOURNISSEUR", D("-54.10")),
        OperationReleve(date(2026, 4, 4), "FRAIS", D("-1234.50")),
    )


PROFIL_DEBIT_CREDIT = ProfilCSV(
    separateur=",",
    colonne_date=1,
    format_date="%Y-%m-%d",
    colonne_libelle=(2, 3),
    colonne_debit=4,
    colonne_credit=5,
    separateur_decimal=".",
    lignes_entete_a_ignorer=3,
)

CSV_DEBIT_CREDIT = (
    "Compte fictif 0000\n"
    "Export du 06/04/2026\n"
    "Ref,Date,Libelle,Detail,Debit,Credit\n"
    "1,2026-04-01,VIR SEPA,LEFEVRE ELISE,,88.37\n"
    "2,2026-04-02,PRLV,FOURNISSEUR,54.10,\n"
    "3,2026-04-03,PRLV,ASSURANCE,-12.00,0.00\n"
    '4,2026-04-05,REMISE CHEQUES,,,"1,123.72"\n'
    "\n"
)


def test_lire_csv_debit_credit():
    assert lire_csv(CSV_DEBIT_CREDIT, PROFIL_DEBIT_CREDIT) == (
        OperationReleve(date(2026, 4, 1), "VIR SEPA LEFEVRE ELISE", D("88.37")),
        OperationReleve(date(2026, 4, 2), "PRLV FOURNISSEUR", D("-54.10")),
        OperationReleve(date(2026, 4, 3), "PRLV ASSURANCE", D("-12.00")),
        OperationReleve(date(2026, 4, 5), "REMISE CHEQUES", D("1123.72")),
    )


@pytest.mark.parametrize(
    ("ligne_fautive", "numero"),
    [
        ("32/04/2026;VIR;10,00", 3),  # date impossible
        ("2026-04-02;VIR;10,00", 3),  # mauvais format de date
        ("02/04/2026;VIR;dix euros", 3),
        ("02/04/2026;VIR;12.50", 3),  # point lu avec la virgule décimale : refusé, pas 1250
        ("02/04/2026;VIR;", 3),  # montant vide
        ("02/04/2026;VIR", 3),  # colonne absente
    ],
)
def test_csv_ligne_illisible_avec_son_numero(ligne_fautive, numero):
    texte = "Date;Libellé;Montant\n01/04/2026;OK;1,00\n" + ligne_fautive + "\n03/04/2026;OK;2,00\n"
    with pytest.raises(ReleveIllisible) as erreur:
        lire_csv(texte, PROFIL_MONTANT)
    assert erreur.value.numero_ligne == numero
    assert f"ligne {numero}" in str(erreur.value)


def test_csv_le_message_ne_cite_pas_le_libelle():
    texte = "Date;Libellé;Montant\n01/04/2026;VIR TESTARD ODETTE;illisible\n"
    with pytest.raises(ReleveIllisible) as erreur:
        lire_csv(texte, PROFIL_MONTANT)
    assert "TESTARD" not in str(erreur.value)


@pytest.mark.parametrize(
    ("ligne_fautive", "numero"),
    [
        ("9,2026-04-06,VIR,X,10.00,10.00", 4),  # débit et crédit
        ("9,2026-04-06,VIR,X,,", 4),  # ni l'un ni l'autre
        ("9,2026-04-06,VIR,X,0.00,0.00", 4),
    ],
)
def test_csv_debit_credit_illisible(ligne_fautive, numero):
    texte = "a\nb\nc\n" + ligne_fautive + "\n"
    with pytest.raises(ReleveIllisible) as erreur:
        lire_csv(texte, PROFIL_DEBIT_CREDIT)
    assert erreur.value.numero_ligne == numero


def test_csv_vide_rend_un_tuple_vide():
    assert lire_csv("﻿Date;Libellé;Montant\n\n", PROFIL_MONTANT) == ()


@pytest.mark.parametrize(
    "changements",
    [
        {"colonne_montant": None},  # ni montant ni débit/crédit
        {"colonne_debit": 3},  # montant et débit
        {"colonne_montant": None, "colonne_debit": 3},  # débit sans crédit
        {"separateur": ";;"},
        {"separateur_decimal": " "},
        {"colonne_date": -1},
        {"colonne_libelle": ()},
        {"lignes_entete_a_ignorer": True},
        {"format_date": ""},
    ],
)
def test_profil_invalide_refuse(changements):
    valeurs = {
        "separateur": ";",
        "colonne_date": 0,
        "format_date": "%d/%m/%Y",
        "colonne_libelle": 1,
        "colonne_montant": 2,
    }
    valeurs.update(changements)
    with pytest.raises(ValueError):
        ProfilCSV(**valeurs)


def test_operation_gelee_et_typee():
    operation = OperationReleve(date(2026, 4, 1), "VIR", D("1.00"))
    with pytest.raises(FrozenInstanceError):
        operation.montant = D("2.00")
    with pytest.raises(TypeError):
        OperationReleve(date(2026, 4, 1), "VIR", 1.0)
