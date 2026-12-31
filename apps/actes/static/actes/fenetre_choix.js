/* Fenêtres de choix obligatoire (décision D12 : entité de facturation d'un patient).

   Une <dialog data-fenetre-obligatoire open> rendue par le serveur s'affiche déjà dans la
   page sans JavaScript (page intermédiaire). Ici elle passe en modal (showModal) : le reste
   de l'écran est inaccessible, Échap ne la ferme pas, et une fermeture non voulue la
   rouvre. On n'en sort qu'en choisissant (envoi du formulaire) ou par le bouton
   d'annulation prévu (lien, ou bouton [data-fenetre-fermer] qui retire la fenêtre).
   Fonctionne aussi pour une fenêtre arrivée par HTMX (échange hors bande). */
(function () {
  "use strict";
  if (window.__fenetreChoixChargee) { return; }
  window.__fenetreChoixChargee = true;

  /* Jamais d'écran sans issue (retours du 22/11/2026) : une fenêtre vide ne s'ouvre pas, et
     une fenêtre sans aucun bouton ni lien pour en sortir reçoit « Fermer cette fenêtre ». */
  function aUneSortie(d) {
    return !!d.querySelector("button[type=submit], a[href], [data-fenetre-fermer]");
  }

  function ajouterSortie(d) {
    var ligne = document.createElement("p");
    ligne.className = "fenetre-annuler";
    var bouton = document.createElement("button");
    bouton.type = "button";
    bouton.className = "bouton";
    bouton.setAttribute("data-fenetre-fermer", "");
    bouton.textContent = "Fermer cette fenêtre";
    ligne.appendChild(bouton);
    d.appendChild(ligne);
  }

  function preparer(d) {
    if (d.dataset.fenetrePrete) { return; }
    d.dataset.fenetrePrete = "1";
    if (!d.textContent.trim()) {
      d.dataset.fenetreLibre = "1";
      if (d.open) { d.close(); }
      d.remove();
      return;
    }
    if (!aUneSortie(d)) { ajouterSortie(d); }
    d.addEventListener("cancel", function (evt) { evt.preventDefault(); });
    d.addEventListener("close", function () {
      if (d.isConnected && !d.dataset.fenetreLibre && !d.open) { d.showModal(); }
    });
    var fermer = d.querySelectorAll("[data-fenetre-fermer]");
    for (var i = 0; i < fermer.length; i++) {
      fermer[i].addEventListener("click", function () {
        d.dataset.fenetreLibre = "1";
        d.close();
        d.remove();
      });
    }
    if (d.open) { d.close(); }
    d.showModal();
    var premier = d.querySelector(".bouton-entite");
    if (premier) { premier.focus(); }
  }

  function ouvrir() {
    var fenetres = document.querySelectorAll("dialog[data-fenetre-obligatoire]");
    for (var i = 0; i < fenetres.length; i++) { preparer(fenetres[i]); }
  }

  document.addEventListener("htmx:afterSettle", ouvrir);
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", ouvrir);
  } else {
    ouvrir();
  }
})();
