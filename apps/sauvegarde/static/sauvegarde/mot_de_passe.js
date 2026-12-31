/* Bouton « Copier » du mot de passe fabriqué par le logiciel (décision D113).

   Fichier externe : la politique de contenu refuse tout script en ligne. Aucun appel
   réseau ; le mot de passe n'est ni journalisé ni gardé par ce script.
   navigator.clipboard d'abord (127.0.0.1 est un contexte sûr) ; à défaut, sélection du
   champ et copie classique ; en dernier recours, le champ reste sélectionné et un message
   invite à faire Ctrl + C. */
(function () {
  "use strict";

  function etat(bouton, texte) {
    var bloc = bouton.closest("form");
    var zone = bloc ? bloc.querySelector(".mdp-etat") : null;
    if (zone) { zone.textContent = texte; }
  }

  function selectionner(champ) {
    champ.focus();
    champ.select();
    champ.setSelectionRange(0, champ.value.length);
  }

  function repli(bouton, champ) {
    selectionner(champ);
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    etat(bouton, ok ? "Copié. Collez-le maintenant dans KeePass (Ctrl + V)."
                    : "Le mot de passe est sélectionné : faites Ctrl + C, puis collez-le dans KeePass.");
  }

  document.addEventListener("click", function (evenement) {
    var cible = evenement.target;
    var bouton = cible && cible.closest ? cible.closest("[data-copier-mot-de-passe]") : null;
    if (!bouton) { return; }
    var champ = document.querySelector(bouton.getAttribute("data-copier-mot-de-passe"));
    if (!champ) { return; }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(champ.value).then(function () {
        selectionner(champ);
        etat(bouton, "Copié. Collez-le maintenant dans KeePass (Ctrl + V).");
      }, function () { repli(bouton, champ); });
    } else {
      repli(bouton, champ);
    }
  });

  // Un clic dans le champ le sélectionne en entier (copie à la main).
  document.addEventListener("focusin", function (evenement) {
    var champ = evenement.target;
    if (champ && champ.classList && champ.classList.contains("mdp-valeur")) { champ.select(); }
  });
})();
