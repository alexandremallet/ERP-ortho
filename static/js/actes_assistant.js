/* Assistant des demandes et des visites (apps/actes/vues_assistant.py).
   - Photo de l'agenda : la photo choisie ou prise part tout de suite (le bouton
     « Envoyer » reste pour les navigateurs sans script).
   - Tableau de validation de l'agenda : « Chercher un lieu » filtre la liste déroulante de
     sa ligne et y choisit le premier lieu qui correspond.
   Chargé par plusieurs fragments : n'agit qu'une fois. */
(function () {
  "use strict";
  if (window.__actesAssistant) { return; }
  window.__actesAssistant = true;

  function simplifier(texte) {
    return (texte || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  }

  document.addEventListener("input", function (evenement) {
    var champ = evenement.target;
    if (!champ.matches || !champ.matches("input[data-filtre-lieu]")) { return; }
    var liste = document.getElementById(champ.getAttribute("data-filtre-lieu"));
    if (!liste) { return; }
    var mots = simplifier(champ.value).split(/\s+/).filter(Boolean);
    var premier = null;
    Array.prototype.forEach.call(liste.options, function (option) {
      if (!option.value) { return; }
      var texte = simplifier(option.textContent);
      var correspond = mots.every(function (mot) { return texte.indexOf(mot) >= 0; });
      option.hidden = !correspond;
      if (correspond && !premier) { premier = option; }
    });
    if (premier && mots.length) { liste.value = premier.value; }
  });

  document.addEventListener("change", function (evenement) {
    var champ = evenement.target;
    if (!champ.matches || !champ.matches("input[type=file][data-envoi-auto]")) { return; }
    if (champ.files && champ.files.length && champ.form) {
      if (champ.form.requestSubmit) { champ.form.requestSubmit(); } else { champ.form.submit(); }
    }
  });
})();
