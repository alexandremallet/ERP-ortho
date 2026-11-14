/* « Ma journée » : l'arborescence des dossiers est repliée d'office à l'arrivée, pour laisser
   toute la largeur aux patients du jour. La préférence mémorisée par socle.js n'est pas
   modifiée : le bouton « Dossiers » rouvre l'arborescence comme d'habitude.
   Chargé avec « defer » après socle.js (même ordre que dans la page). */
(function () {
  "use strict";
  var cadre = document.getElementById("maitre-detail");
  var bouton = document.getElementById("bouton-arbre");
  if (!cadre || !bouton || !document.getElementById("journee")) { return; }
  cadre.classList.add("arbre-replie");
  bouton.setAttribute("aria-expanded", "false");
})();
