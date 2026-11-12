/* Paiements et relances (lot 4) : zone de dépôt du relevé, total de la répartition
   d'un rapprochement à la main. Aucun appel réseau, aucune décision prise ici : le
   serveur contrôle tout (montants, excédent, confirmations). */
(function () {
  "use strict";

  /* --- Glisser-déposer un fichier dans une zone de dépôt ----------------------------- */
  Array.prototype.forEach.call(document.querySelectorAll("[data-zone-depot]"), function (zone) {
    var champ = zone.querySelector("input[type=file]");
    var nom = zone.querySelector("[data-nom-fichier]");
    if (!champ) { return; }
    var afficher = function () {
      if (nom) { nom.textContent = champ.files && champ.files.length ? champ.files[0].name : ""; }
    };
    champ.addEventListener("change", afficher);
    ["dragenter", "dragover"].forEach(function (type) {
      zone.addEventListener(type, function (e) { e.preventDefault(); zone.classList.add("zone-survolee"); });
    });
    ["dragleave", "drop"].forEach(function (type) {
      zone.addEventListener(type, function () { zone.classList.remove("zone-survolee"); });
    });
    zone.addEventListener("drop", function (e) {
      e.preventDefault();
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
        champ.files = e.dataTransfer.files;
        afficher();
      }
    });
  });

  /* --- Rapprochement à la main : total réparti et reste, en centimes ---------------- */
  function centimes(texte) {
    var propre = String(texte || "").replace(/[\s  €]/g, "").replace(",", ".");
    if (!propre) { return 0; }
    var valeur = Number(propre);
    return isFinite(valeur) ? Math.round(valeur * 100) : NaN;
  }
  function euros(c) {
    var signe = c < 0 ? "-" : "";
    c = Math.abs(c);
    var entier = String(Math.floor(c / 100)).replace(/\B(?=(\d{3})+(?!\d))/g, " ");
    return signe + entier + "," + String(c % 100).padStart(2, "0") + " €";
  }
  Array.prototype.forEach.call(document.querySelectorAll("[data-repartition]"), function (form) {
    var montant = centimes(form.getAttribute("data-montant-ligne"));
    var total = form.querySelector("[data-total-reparti]");
    var reste = form.querySelector("[data-reste]");
    var calculer = function () {
      var somme = 0;
      Array.prototype.forEach.call(form.querySelectorAll(".champ-montant"), function (champ) {
        somme += centimes(champ.value);
      });
      if (isNaN(somme)) { total.textContent = "montant illisible"; reste.textContent = "—"; return; }
      total.textContent = euros(somme);
      reste.textContent = euros(montant - somme) + (montant - somme > 0 ? " (trop-perçu)" : "");
      reste.classList.toggle("depasse", somme > montant);
    };
    form.addEventListener("input", calculer);
    Array.prototype.forEach.call(form.querySelectorAll("[data-remplir]"), function (bouton) {
      bouton.addEventListener("click", function () {
        var champ = document.getElementById(bouton.getAttribute("data-remplir"));
        if (champ) { champ.value = champ.getAttribute("data-solde") || ""; calculer(); }
      });
    });
    calculer();
  });
})();
