/* Assistant : rafraîchit les blocs « L'assistant propose » au retour sur la page.
   Une tablette mise en veille arrête ses minuteries ; au réveil, on redemande l'état
   (événement « assistant-change », écouté par les blocs et par les zones des pages).
   Aucun appel réseau hors de l'application (127.0.0.1). */
(function () {
  "use strict";

  function prevenir() {
    if (window.htmx && document.querySelector(
        ".assistant-bloc, .assistant-bouton, .assistant-pastille, .assistant-resume, .a-verifier-etat")) {
      window.htmx.trigger(document.body, "assistant-change");
    }
  }

  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible") { prevenir(); }
  });
})();
