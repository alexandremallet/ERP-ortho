/* Soins 2000 (lot 8) : bouton « Copier » de la fiche de saisie. Écrit à la main, sans
   bibliothèque ni appel hors de l'application. navigator.clipboard d'abord ; à défaut,
   la valeur est sélectionnée et copiée par execCommand, sinon laissée sélectionnée pour
   Ctrl+C. Rien n'est envoyé au serveur. */
(function () {
  "use strict";

  function confirmer(bouton, etat, ok, texte) {
    if (etat) {
      etat.textContent = texte;
      etat.classList.toggle("erreur", !ok);
    }
    bouton.classList.toggle("copie-ok", ok);
    window.setTimeout(function () {
      if (etat) { etat.textContent = ""; }
      bouton.classList.remove("copie-ok");
    }, 2500);
  }

  function selectionner(element) {
    var selection = window.getSelection();
    var plage = document.createRange();
    plage.selectNodeContents(element);
    selection.removeAllRanges();
    selection.addRange(plage);
  }

  document.addEventListener("click", function (evt) {
    var bouton = evt.target.closest ? evt.target.closest("[data-copier]") : null;
    if (!bouton) { return; }
    var bloc = bouton.closest("[data-valeur]");
    var source = bloc ? bloc.querySelector("[data-texte]") : null;
    var etat = bloc ? bloc.querySelector(".copie-etat") : null;
    if (!source) { return; }
    var texte = source.textContent.trim();

    function repli() {
      selectionner(source);
      var copie = false;
      try { copie = document.execCommand("copy"); } catch (e) { copie = false; }
      confirmer(bouton, etat, copie, copie ? "copié" : "sélectionné : Ctrl+C");
    }

    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(texte).then(function () {
        confirmer(bouton, etat, true, "copié");
      }, repli);
    } else {
      repli();
    }
  });
})();
