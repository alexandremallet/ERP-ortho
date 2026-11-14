"""Faux serveur de l'assistant (API compatible OpenAI) sur 127.0.0.1, port libre.

Aucun vrai modèle, aucun réseau : un `http.server` dans un fil. Chaque requête reçue
est gardée (méthode, chemin, corps JSON) ; chaque réponse se règle par chemin.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODELE = "modele-test"


def reponse_chat(contenu: str, **extra) -> dict:
    return {"model": MODELE,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": contenu},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 3}, **extra}


class _Gestionnaire(BaseHTTPRequestHandler):
    def log_message(self, *args):  # silencieux
        pass

    def _traiter(self, methode: str):
        faux = self.server.faux
        longueur = int(self.headers.get("Content-Length") or 0)
        brut = self.rfile.read(longueur) if longueur else b""
        try:
            corps = json.loads(brut.decode("utf-8")) if brut else None
        except ValueError:
            corps = None
        faux.requetes.append({"methode": methode, "chemin": self.path, "corps": corps,
                              "entetes": dict(self.headers)})
        if faux.delai_s:
            time.sleep(faux.delai_s)
        reglage = faux.reponses.get(self.path)
        if callable(reglage):
            reglage = reglage(corps)
        statut, contenu, entetes = reglage if reglage is not None else (404, {"error": "?"}, {})
        donnees = contenu if isinstance(contenu, bytes) else json.dumps(contenu).encode("utf-8")
        self.send_response(statut)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(donnees)))
        for nom, valeur in (entetes or {}).items():
            self.send_header(nom, valeur)
        self.end_headers()
        try:
            self.wfile.write(donnees)
        except OSError:
            pass

    def do_GET(self):
        self._traiter("GET")

    def do_POST(self):
        self._traiter("POST")


class FauxServeurIA:
    def __init__(self):
        self.requetes: list[dict] = []
        self.delai_s = 0.0
        self.reponses = {
            "/v1/models": (200, {"data": [{"id": MODELE}, {"id": "autre-modele"}]}, {}),
            "/v1/chat/completions": (200, reponse_chat("OK"), {}),
        }
        self._serveur = ThreadingHTTPServer(("127.0.0.1", 0), _Gestionnaire)
        self._serveur.daemon_threads = True
        self._serveur.faux = self
        self._fil = threading.Thread(target=self._serveur.serve_forever, daemon=True)
        self._fil.start()

    @property
    def port(self) -> int:
        return self._serveur.server_address[1]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def repondre(self, chemin: str, statut: int, contenu, entetes: dict | None = None):
        self.reponses[chemin] = (statut, contenu, entetes or {})

    def arreter(self):
        self._serveur.shutdown()
        self._serveur.server_close()
