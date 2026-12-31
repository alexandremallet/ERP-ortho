"""Boîte de réception : décisions D109, D110 et D111 du 22/11/2026.

- D109 (second numéro d'un établissement) est remplacée par D124 et D125 : voir
  ``tests/assistant/test_numeros_appris.py``.
- D110 : les messages à trier s'affichent un par un sur l'accueil (une dizaine au plus, puis
  « Voir les N autres ») ; classés ou écartés, ils en disparaissent.
- D111 : l'assistant lit tous les e-mails, même ceux d'un inconnu sans pièce jointe.

Boîte, transcription SIMULÉES ; faux modèle. Données fictives seulement. Aucun réseau.
"""
from datetime import timedelta

import pytest
from django.urls import reverse

from apps.assistant import boite
from apps.assistant.models import EtatMessage, GenreMessage, MessageRecu
from tests.assistant.test_boite import (  # noqa: F401 (fixtures)
    LE_14,
    allume,
    deposer,
    donnees,
)

pytestmark = pytest.mark.django_db


# --- D111 : tout est lu -----------------------------------------------------------------------


def test_e_mail_d_un_inconnu_sans_mot_cle_est_lu(donnees, allume):
    deposer(donnees, expediteur="Inconnu <z@exemple.invalid>", objet="Question",
            texte="Bonjour, pouvez-vous passer voir ma mère la semaine prochaine ?")
    boite.relever()
    message = MessageRecu.objects.get()
    assert message.genre == GenreMessage.ORDINAIRE
    assert message.etat == EtatMessage.EN_LECTURE and message.demande_ia is not None
    assert not hasattr(boite, "MOTS_DE_DEMANDE")


# --- D110 : les messages à trier, un par un ---------------------------------------------------


def _a_trier(n: int, **champs) -> list[MessageRecu]:
    cree = []
    for i in range(n):
        valeurs = {"identifiant": f"<a-trier-{i}@exemple.invalid>",
                   "expediteur_nom": f"Expéditeur fictif {i}",
                   "expediteur_adresse": f"exp{i}@exemple.invalid",
                   "objet": f"Objet fictif {i}", "recu_le": LE_14 + timedelta(minutes=i),
                   "texte": f"Début du texte fictif {i}.\nSuite sur une autre ligne.",
                   "etat": EtatMessage.A_TRIER}
        valeurs.update(champs)
        cree.append(MessageRecu.objects.create(**valeurs))
    return cree


def test_accueil_montre_chaque_message_a_trier(connecte):
    premier, second = _a_trier(2)
    html = connecte.get(reverse("socle:accueil")).content.decode()
    assert "2 messages à trier" in html
    for m in (premier, second):
        assert m.expediteur_nom in html and m.objet in html
        assert reverse("assistant:message", args=[m.pk]) in html
    assert "14/11/2026" in html
    assert "Début du texte fictif 0. Suite sur une autre ligne." in html    # une ligne
    assert "?a_trier=1" not in html                        # pas de « Voir les N autres »
    # Le plus récent d'abord.
    assert html.index(second.objet) < html.index(premier.objet)


def test_au_dela_d_une_dizaine_voir_les_autres(connecte):
    _a_trier(13)
    html = connecte.get(reverse("socle:accueil")).content.decode()
    assert "13 messages à trier" in html
    assert html.count('class="message-a-trier"') == boite.A_TRIER_SUR_L_ACCUEIL == 10
    assert "Voir les 3 autres" in html
    liste = connecte.get(reverse("assistant:boite") + "?a_trier=1").content.decode()
    assert "Messages à trier" in liste and liste.count("Objet fictif") == 13


def test_message_ecarte_ou_classe_quitte_l_accueil(connecte, allume):
    ecarte, relu = _a_trier(2)
    connecte.post(reverse("assistant:message_traite", args=[ecarte.pk]), {"suite": "accueil"})
    connecte.post(reverse("assistant:message_reprendre", args=[relu.pk]))
    html = connecte.get(reverse("socle:accueil")).content.decode()
    assert 'class="messages-a-trier"' not in html and "message à trier" not in html
    assert ecarte.objet not in html
    assert MessageRecu.objects.get(pk=relu.pk).etat == EtatMessage.EN_LECTURE


def test_apercu_coupe_et_sur_une_ligne():
    message = MessageRecu(texte="mot " * 100, genre=GenreMessage.ORDINAIRE)
    texte = boite.apercu(message)
    assert len(texte) == boite.LONGUEUR_APERCU and texte.endswith("…")
    vocal = MessageRecu(texte="Message vocal joint.", transcription="Bonjour\n\nici",
                        genre=GenreMessage.VOCAL)
    assert boite.apercu(vocal) == "Bonjour ici"
