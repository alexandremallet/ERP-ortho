/* Écran « Messages » (apps/documents) : boutons qui insèrent une variable à l'endroit du
   curseur, liste des messages repliée en portrait. Aucun script en ligne (politique de
   contenu du socle) ; l'aperçu en direct est fait par HTMX (hx-trigger « input »). */
(function () {
  "use strict";

  var ETROIT = "(max-width: 1023px)";

  // Champs dont l'utilisatrice a déjà placé le curseur : sinon on insère à la fin.
  document.addEventListener("focusin", function (evenement) {
    var champ = evenement.target;
    if (champ && champ.closest && champ.closest("#form-message")
        && (champ.tagName === "TEXTAREA" || champ.tagName === "INPUT")) {
      champ.setAttribute("data-curseur-connu", "1");
    }
  });

  function inserer(bouton) {
    var cible = document.getElementById(bouton.getAttribute("data-cible"));
    var jeton = bouton.getAttribute("data-inserer") || "";
    if (!cible || !jeton) { return; }
    var longueur = cible.value.length;
    var connu = cible.getAttribute("data-curseur-connu") === "1";
    var debut = connu && typeof cible.selectionStart === "number" ? cible.selectionStart : longueur;
    var fin = connu && typeof cible.selectionEnd === "number" ? cible.selectionEnd : debut;
    cible.setRangeText(jeton, debut, fin, "end");
    cible.setAttribute("data-curseur-connu", "1");
    cible.focus();
    // L'aperçu se recalcule comme après une frappe.
    cible.dispatchEvent(new Event("input", { bubbles: true }));
  }

  document.addEventListener("click", function (evenement) {
    var bouton = evenement.target.closest ? evenement.target.closest("[data-inserer]") : null;
    if (!bouton) { return; }
    evenement.preventDefault();
    inserer(bouton);
  });

  // « Pour un établissement… » / « Pour un contact… » (décision D100) : un seul panneau
  // ouvert à la fois ; à l'ouverture, le champ de recherche prend le curseur (la liste se
  // charge aussitôt, sans clavier à ouvrir pour voir les premiers noms).
  document.addEventListener("toggle", function (evenement) {
    var panneau = evenement.target;
    if (!panneau.classList || !panneau.classList.contains("niveau-recherche") || !panneau.open) {
      return;
    }
    document.querySelectorAll(".niveau-recherche[open]").forEach(function (autre) {
      if (autre !== panneau) { autre.open = false; }
    });
    var champ = panneau.querySelector("input[type='search']");
    if (champ) { champ.focus(); }
  }, true);

  function replierEnPortrait() {
    var liste = document.querySelector("[data-replier-en-portrait]");
    if (liste && window.matchMedia(ETROIT).matches) { liste.open = false; }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", replierEnPortrait);
  } else {
    replierEnPortrait();
  }
})();
