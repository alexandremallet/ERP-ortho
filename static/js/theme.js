/* Thème clair / sombre (proposition F acceptée le 14/11/2026).

   Chargé dans <head>, SANS defer et AVANT les feuilles de style (gabarit
   templates/socle/_theme_tete.html) : le thème mémorisé est posé sur <html> avant le
   premier affichage, sans éclair sombre. Fichier externe : la politique de contenu de
   l'application refuse tout script en ligne.

   - Choix mémorisé sur ce poste : localStorage, clé « ortho-theme » (« clair » ou
     « sombre ») ; sombre par défaut (décision D7).
   - Thème clair : attribut data-theme="clair" sur <html> (variables de theme.css).
   - Bouton : tout élément [data-bascule-theme] (templates/socle/_bouton_theme.html).
   - Aucun appel réseau. */
(function () {
  "use strict";

  var CLE = "ortho-theme";
  var CLAIR = "clair";
  var SOMBRE = "sombre";
  var racine = document.documentElement;

  function lire() {
    try { return window.localStorage.getItem(CLE) === CLAIR ? CLAIR : SOMBRE; }
    catch (e) { return SOMBRE; }
  }

  function ecrire(theme) {
    try { window.localStorage.setItem(CLE, theme); } catch (e) { /* stockage indisponible */ }
  }

  function courant() {
    return racine.getAttribute("data-theme") === CLAIR ? CLAIR : SOMBRE;
  }

  function actualiserBoutons(theme) {
    var boutons = document.querySelectorAll("[data-bascule-theme]");
    for (var i = 0; i < boutons.length; i++) {
      var bouton = boutons[i];
      var vers = theme === CLAIR ? SOMBRE : CLAIR;
      bouton.setAttribute("aria-label", vers === CLAIR ? "Passer en thème clair"
                                                       : "Passer en thème sombre");
      bouton.setAttribute("data-theme-vers", vers);
      var texte = bouton.querySelector(".bouton-theme-texte");
      if (texte) { texte.textContent = vers === CLAIR ? "Clair" : "Sombre"; }
    }
  }

  function appliquer(theme) {
    if (theme === CLAIR) { racine.setAttribute("data-theme", CLAIR); }
    else { racine.removeAttribute("data-theme"); }
    var couleur = document.querySelector('meta[name="theme-color"]');
    if (couleur) { couleur.setAttribute("content", theme === CLAIR ? "#f3f1ec" : "#0e1416"); }
    actualiserBoutons(theme);
  }

  // Avant le premier affichage.
  appliquer(lire());

  document.addEventListener("DOMContentLoaded", function () {
    appliquer(courant());
  });

  document.addEventListener("click", function (evenement) {
    var cible = evenement.target;
    var bouton = cible && cible.closest ? cible.closest("[data-bascule-theme]") : null;
    if (!bouton) { return; }
    var theme = courant() === CLAIR ? SOMBRE : CLAIR;
    ecrire(theme);
    appliquer(theme);
  });

  // Un autre onglet a changé de thème : on suit.
  window.addEventListener("storage", function (evenement) {
    if (evenement.key === CLE) { appliquer(lire()); }
  });
})();
