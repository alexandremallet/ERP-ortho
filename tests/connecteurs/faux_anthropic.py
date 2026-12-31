"""Faux module `anthropic` pour les tests : aucune connexion, aucun appel payant.

La vraie bibliothèque n'est pas installée sur ce poste ; ce module en reprend seulement ce
dont le connecteur se sert (d'après la documentation de la bibliothèque) : le client
`Anthropic(api_key=…, base_url=…, timeout=…, max_retries=…)`, `client.messages.create(**…)`
qui rend un message (`stop_reason`, `content` en blocs typés, `usage`, `model`), et les
erreurs typées (`APIConnectionError`, `APITimeoutError`, `APIStatusError` et ses filles).

Utilisation :

    module = fabriquer()                         # faux module neuf
    module.reponses.append(message_json({"a": 1}))   # réponse du prochain appel
    module.reponses.append(module.RateLimitError("…"))  # ou une erreur à lever
    ...
    module.appels   # paramètres de chaque messages.create
    module.clients  # paramètres de chaque Anthropic(...)
"""
from __future__ import annotations

import json
import types
from types import SimpleNamespace


def fabriquer() -> types.ModuleType:
    module = types.ModuleType("anthropic")
    module.appels = []
    module.clients = []
    module.reponses = []

    class APIError(Exception):
        def __init__(self, message="erreur"):
            super().__init__(message)
            self.message = message

    class APIConnectionError(APIError):
        pass

    class APITimeoutError(APIConnectionError):
        pass

    class APIStatusError(APIError):
        status_code = 0

        def __init__(self, message="erreur", status_code=None):
            super().__init__(message)
            if status_code is not None:
                self.status_code = status_code

    def statut(nom, code):
        return type(nom, (APIStatusError,), {"status_code": code})

    module.APIError = APIError
    module.APIConnectionError = APIConnectionError
    module.APITimeoutError = APITimeoutError
    module.APIStatusError = APIStatusError
    module.BadRequestError = statut("BadRequestError", 400)
    module.AuthenticationError = statut("AuthenticationError", 401)
    module.PermissionDeniedError = statut("PermissionDeniedError", 403)
    module.NotFoundError = statut("NotFoundError", 404)
    module.UnprocessableEntityError = statut("UnprocessableEntityError", 422)
    module.RateLimitError = statut("RateLimitError", 429)
    module.InternalServerError = statut("InternalServerError", 500)

    class Messages:
        def create(self, **parametres):
            module.appels.append(parametres)
            if not module.reponses:
                raise AssertionError("Faux anthropic : aucune réponse prévue pour cet appel.")
            reponse = module.reponses.pop(0)
            if isinstance(reponse, BaseException):
                raise reponse
            return reponse

    class Anthropic:
        def __init__(self, **options):
            module.clients.append(options)
            self.messages = Messages()

    module.Anthropic = Anthropic
    return module


def message(texte: str = "", *, stop_reason: str = "end_turn", entree: int = 120,
            sortie: int = 15, modele: str = "claude-haiku-5-5", blocs=None):
    """Message rendu par `messages.create` : blocs de contenu typés, raison de l'arrêt,
    jetons."""
    contenu = blocs if blocs is not None else [SimpleNamespace(type="text", text=texte)]
    return SimpleNamespace(content=contenu, stop_reason=stop_reason, model=modele,
                           usage=SimpleNamespace(input_tokens=entree, output_tokens=sortie))


def message_json(donnees: dict, **options):
    return message(json.dumps(donnees, ensure_ascii=False), **options)
