/* Onglets des fiches (établissement, patient) : refonte du 01/01/2027.
   Tous les panneaux sont dans la page ; le serveur en montre un (?onglet=…). Ici, un toucher
   sur un onglet change de panneau sans recharger, et une adresse terminée par « #contacts »
   ouvre le panneau qui contient cette partie. Sans JavaScript, les onglets restent des liens. */
(function () {
  "use strict";
  var barre = document.querySelector("[data-onglets]");
  if (!barre) { return; }
  var onglets = barre.querySelectorAll("[data-onglet]");
  var panneaux = document.querySelectorAll("[data-panneau]");

  function montrer(nom, memoriser) {
    var trouve = false;
    panneaux.forEach(function (p) {
      var actif = p.getAttribute("data-panneau") === nom;
      p.hidden = !actif;
      trouve = trouve || actif;
    });
    if (!trouve) { return; }
    onglets.forEach(function (o) {
      if (o.getAttribute("data-onglet") === nom) { o.setAttribute("aria-current", "page"); }
      else { o.removeAttribute("aria-current"); }
    });
    if (memoriser && window.history && window.history.replaceState) {
      window.history.replaceState(null, "", "?onglet=" + encodeURIComponent(nom));
    }
  }

  function selonAncre() {
    var ancre = window.location.hash ? window.location.hash.slice(1) : "";
    if (!ancre) { return; }
    var cible = document.getElementById(ancre);
    var panneau = cible && cible.closest ? cible.closest("[data-panneau]") : null;
    if (panneau && panneau.hidden) {
      montrer(panneau.getAttribute("data-panneau"), false);
      cible.scrollIntoView();
    }
  }

  onglets.forEach(function (o) {
    o.addEventListener("click", function (evenement) {
      evenement.preventDefault();
      montrer(o.getAttribute("data-onglet"), true);
    });
  });
  window.addEventListener("hashchange", selonAncre);
  selonAncre();
})();
