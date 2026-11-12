/* Référentiels : mémorise les lieux dépliés de l'arborescence (localStorage).
   Pendant une recherche, l'ouverture vient du serveur et n'est pas mémorisée. */
(function () {
  "use strict";
  var CLE = "referentiels.arbre.ouverts";

  function lire() {
    try {
      var v = JSON.parse(window.localStorage.getItem(CLE) || "[]");
      return Array.isArray(v) ? v : [];
    } catch (e) { return []; }
  }
  function ecrire(liste) {
    try { window.localStorage.setItem(CLE, JSON.stringify(liste)); } catch (e) { /* stockage indisponible */ }
  }
  function enRecherche() {
    var q = document.getElementById("arbre-q");
    return !!(q && q.value.trim());
  }
  function restaurer() {
    if (enRecherche()) { return; }
    var ouverts = lire();
    var noeuds = document.querySelectorAll("#arbre-liste details[data-lieu]");
    for (var i = 0; i < noeuds.length; i++) {
      if (ouverts.indexOf(noeuds[i].getAttribute("data-lieu")) >= 0) { noeuds[i].open = true; }
    }
  }

  document.addEventListener("toggle", function (evt) {
    var d = evt.target;
    if (!d || !d.matches || !d.matches("#arbre-liste details[data-lieu]") || enRecherche()) { return; }
    var id = d.getAttribute("data-lieu");
    var liste = lire().filter(function (x) { return x !== id; });
    if (d.open) { liste.push(id); }
    ecrire(liste);
  }, true);

  document.addEventListener("htmx:afterSwap", function (evt) {
    if (evt.detail && evt.detail.target && evt.detail.target.id === "arbre-liste") { restaurer(); }
  });
  restaurer();
})();
