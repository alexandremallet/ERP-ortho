/* Compte rendu de bilan sur deux pages A4 au plus (décision D133).

   Deux usages, un seul fichier :

   1. Dans le compte rendu lui-même (corps data-document="crbo") : le document est fait de
      morceaux insécables (attribut data-insecable : une ligne de tableau, un défaut, une
      stratégie…). Le script simule la mise en page, page par page, et place lui-même les
      sauts de page (classe « saut-avant ») :
        - un morceau « titre » (titre de bloc, en-tête de tableau) reste avec ce qui le suit :
          jamais un titre seul en bas de page ;
        - un morceau « suite » (commentaire d'une ligne, mentions et signature) reste avec ce
          qui le précède : jamais la signature seule en haut de la page 2.
      Le texte est aux tailles du modèle (échelle 1). S'il faut plus de pages que permis
      (data-pages-max), la taille baisse pas à pas (variable CSS --e) jusqu'au plancher
      lisible (data-echelle-min), juste assez pour tenir. Au plancher, si cela ne tient
      toujours pas, data-depasse="oui" : l'écran prévient, et la finalisation refuse le PDF.
      Le PDF est imprimé après ce réglage. Dans un cadre de l'application, le résultat est
      transmis à la page parente.
   2. Sur la page du bilan : un cadre caché (#mesure-crbo) charge le compte rendu ; sa
      réponse affiche ou masque l'alerte « dépasse deux pages ». Le cadre est rechargé après
      chaque enregistrement.

   Aucun appel réseau, aucune donnée transmise hors de la page. */
(function () {
  "use strict";

  var MM = 96 / 25.4;
  var PAS = 0.02;
  var TITRE = "titre";
  var SUITE = "suite";

  function morceaux() {
    var liste = document.querySelectorAll("[data-insecable]");
    var resultat = [];
    for (var i = 0; i < liste.length; i++) {
      // Un morceau masqué (attribut hidden) ne prend pas de place.
      if (liste[i].getClientRects().length) { resultat.push(liste[i]); }
    }
    return resultat;
  }

  /* Mise en page simulée : {pages, coupures} ; coupures = index des morceaux qui
     commencent une nouvelle page. dispo : hauteur utile d'une page (px). */
  function paginer(liste, dispo) {
    var page = document.querySelector(".page-crbo");
    var haut = [], bas = [], sorte = [];
    for (var i = 0; i < liste.length; i++) {
      var r = liste[i].getBoundingClientRect();
      // Un morceau qui ouvre une page perd sa marge du haut (classe « saut-avant ») : la
      // page commence au bord de sa boîte.
      haut.push(r.top);
      bas.push(r.bottom);
      sorte.push(liste[i].getAttribute("data-insecable") || "");
    }
    var debut = page.getBoundingClientRect().top;
    var premier = 0;
    var pages = 1;
    var coupures = [];
    var n = liste.length;
    var j = 0;
    while (j < n) {
      if (bas[j] - debut <= dispo) { j++; continue; }
      if (j === premier) {
        // Plus haut qu'une page à lui seul : le navigateur le coupe entre deux lignes.
        debut += dispo;
        pages++;
        continue;
      }
      var b = j;
      while (b > premier + 1 && (sorte[b - 1] === TITRE || sorte[b] === SUITE)) { b--; }
      coupures.push(b);
      pages++;
      debut = haut[b];
      premier = b;
      j = b;
    }
    // Fin du document (bordures, marges sous le dernier morceau).
    var fin = page.getBoundingClientRect().bottom;
    while (fin - debut > dispo + 0.5 * MM) { debut += dispo; pages++; }
    return {pages: pages, coupures: coupures};
  }

  function ajuster() {
    var corps = document.body;
    var page = document.querySelector(".page-crbo");
    if (!corps || !page) { return; }
    var racine = document.documentElement;
    var dispo = parseFloat(corps.getAttribute("data-hauteur-utile-mm")) * MM;
    if (!(dispo > 0)) { return; }
    var minimum = parseFloat(corps.getAttribute("data-echelle-min")) || 1;
    var maximum = parseInt(corps.getAttribute("data-pages-max"), 10) || 2;
    var liste = morceaux();
    for (var i = 0; i < liste.length; i++) { liste[i].classList.remove("saut-avant"); }
    function regler(e) { racine.style.setProperty("--e", String(e)); }

    var e = 1;
    regler(e);
    var mise = paginer(liste, dispo);
    while (mise.pages > maximum && e > minimum + 1e-6) {
      e = Math.max(minimum, Math.round((e - PAS) * 1000) / 1000);
      regler(e);
      mise = paginer(liste, dispo);
    }
    var depasse = mise.pages > maximum;
    for (var k = 0; k < mise.coupures.length; k++) {
      liste[mise.coupures[k]].classList.add("saut-avant");
    }
    corps.setAttribute("data-echelle", String(e));
    corps.setAttribute("data-pages", String(mise.pages));
    corps.setAttribute("data-depasse", depasse ? "oui" : "non");
    var alerte = document.getElementById("alerte-depassement");
    if (alerte) { alerte.hidden = !depasse; }
    if (window.parent && window.parent !== window) {
      try {
        // « / » : seulement vers une page de la même origine (l'application).
        window.parent.postMessage({type: "crbo-mesure", depasse: depasse, pages: mise.pages,
                                   echelle: e}, "/");
      } catch (erreur) { /* document imprimé hors de l'application */ }
    }
  }

  function surveillerLaPageDuBilan() {
    var cadre = document.getElementById("mesure-crbo");
    var alerte = document.getElementById("alerte-deux-pages");
    if (!cadre || !alerte) { return; }
    window.addEventListener("message", function (evenement) {
      if (evenement.origin !== window.location.origin) { return; }
      if (evenement.source !== cadre.contentWindow) { return; }
      var d = evenement.data;
      if (!d || d.type !== "crbo-mesure") { return; }
      alerte.hidden = !d.depasse;
      alerte.setAttribute("data-mesure", d.depasse ? "depasse" : "deux-pages");
    });
    var minuterie = null;
    document.body.addEventListener("htmx:afterRequest", function (evenement) {
      var cible = evenement.detail && evenement.detail.elt;
      if (cible && cible.closest && cible.closest("#envoi, #assistant-notes")) { return; }
      window.clearTimeout(minuterie);
      minuterie = window.setTimeout(function () {
        alerte.setAttribute("data-mesure", "en-cours");
        cadre.setAttribute("src", cadre.getAttribute("data-src") + "&t=" + Date.now());
      }, 600);
    });
  }

  if (document.body && document.body.getAttribute("data-document") === "crbo") {
    ajuster();
    // Les polices intégrées peuvent finir de se charger après la première mesure.
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(ajuster);
    }
  } else if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", surveillerLaPageDuBilan);
  } else {
    surveillerLaPageDuBilan();
  }
})();
