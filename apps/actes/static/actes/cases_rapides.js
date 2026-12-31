/* Cases de l'acte touchées deux fois très vite (défaut du 22/11/2026, case « Facturer le
   déplacement (IK/IF) sur ce patient »).

   Chaque case envoie sa valeur dès qu'elle change, dans une file par écran
   (hx-sync « closest .zone-actes:queue all »). Deux touchers à moins de 30 ms : le second
   attend dans la file derrière le premier ; la réponse au premier remplace la case par
   celle du serveur, et HTMX abandonne ensuite la requête en file, partie d'une case qui
   n'est plus dans la page. La case restait donc dans l'état du premier toucher.

   Ici : on retient l'état voulu de chaque case touchée tant qu'il n'est pas parti au
   serveur ; après chaque remplacement, si la case a été remplacée et que celle remise par
   le serveur n'est pas dans cet état, on le lui redonne et on la renvoie. L'état final est
   toujours celui du dernier toucher. Une case désactivée (acte facturé) n'est jamais
   renvoyée, et une même saisie n'est rejouée que quelques fois au plus. */
(function () {
  "use strict";
  if (window.__casesRapidesChargees) { return; }
  window.__casesRapidesChargees = true;

  var SELECTEUR = "input[type=checkbox].controle-acte";
  var REJEUX_MAX = 3;
  // id de la case -> { etat touché, case touchée, rejeux } tant que l'état n'est pas parti.
  var voulus = new Map();

  function estCaseActe(element) {
    return element instanceof HTMLInputElement && element.matches(SELECTEUR) && !!element.id;
  }

  document.addEventListener("change", function (evenement) {
    var element = evenement.target;
    if (!estCaseActe(element)) { return; }
    var avant = voulus.get(element.id);
    voulus.set(element.id, {
      etat: element.checked,
      element: element,
      rejeux: evenement.isTrusted || !avant ? 0 : avant.rejeux,
    });
  }, true);

  document.body.addEventListener("htmx:beforeRequest", function (evenement) {
    var element = evenement.detail && evenement.detail.elt;
    if (!estCaseActe(element)) { return; }
    var voulu = voulus.get(element.id);
    if (voulu && voulu.element === element && voulu.etat === element.checked) {
      voulus.delete(element.id); // cet état part au serveur
    }
  });

  document.body.addEventListener("htmx:afterSettle", function () {
    voulus.forEach(function (voulu, id) {
      var element = document.getElementById(id);
      if (!element || element.disabled || voulu.rejeux >= REJEUX_MAX) {
        voulus.delete(id);
        return;
      }
      if (element === voulu.element) { return; } // pas remplacée : sa requête partira
      if (element.checked === voulu.etat) {
        voulus.delete(id); // le serveur a déjà cet état
        return;
      }
      // Case remplacée par la réponse à un toucher précédent : on rejoue le dernier.
      voulu.rejeux += 1;
      voulu.element = element;
      element.checked = voulu.etat;
      element.dispatchEvent(new Event("change", { bubbles: true }));
    });
  });
})();
