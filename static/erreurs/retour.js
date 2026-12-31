/* Pages d'erreur : bouton « Revenir à la page précédente ».

   Fichier externe : la politique de contenu de l'application refuse tout script en ligne.
   Le bouton est caché par défaut ; il n'apparaît que si la page précédente est une page
   du logiciel (même adresse de départ, ce que garantit aussi Referrer-Policy:
   same-origin) et qu'elle n'est pas la page d'erreur elle-même. Aucun appel réseau. */
(function () {
  "use strict";

  function montrer() {
    var lien = document.getElementById("lien-page-precedente");
    var precedente = document.referrer || "";
    if (!lien || !precedente) { return; }
    var origine = window.location.origin + "/";
    if (precedente.indexOf(origine) !== 0) { return; }
    if (precedente === window.location.href) { return; }
    lien.setAttribute("href", precedente);
    lien.hidden = false;
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", montrer);
  } else {
    montrer();
  }
})();
