/* Socle : arborescence rétractable, minuteur de verrouillage, erreurs d'édition en ligne.
   Aucun appel réseau hors de l'application (127.0.0.1). */
(function () {
  "use strict";

  /* --- Colonne gauche rétractable, état mémorisé ------------------------------ */
  var CLE_ARBRE = "socle.arbre.replie";
  var cadre = document.getElementById("maitre-detail");
  var bouton = document.getElementById("bouton-arbre");

  function lireMemoire() {
    try { return window.localStorage.getItem(CLE_ARBRE) === "1"; } catch (e) { return false; }
  }
  function ecrireMemoire(replie) {
    try { window.localStorage.setItem(CLE_ARBRE, replie ? "1" : "0"); } catch (e) { /* stockage indisponible */ }
  }
  function appliquer(replie) {
    if (!cadre || !bouton) { return; }
    cadre.classList.toggle("arbre-replie", replie);
    bouton.setAttribute("aria-expanded", replie ? "false" : "true");
  }
  /* Écran étroit (tablette tenue debout) : les dossiers sont un volet posé par-dessus la
     zone de travail. Il est fermé à l'arrivée sur une page et se referme d'un toucher en
     dehors ; la préférence mémorisée ne vaut que pour l'écran large. */
  var etroit = window.matchMedia ? window.matchMedia("(max-width: 1023px)") : null;
  function estEtroit() { return !!(etroit && etroit.matches); }
  if (cadre && bouton) {
    appliquer(estEtroit() ? true : lireMemoire());
    bouton.addEventListener("click", function () {
      var replie = !cadre.classList.contains("arbre-replie");
      appliquer(replie);
      if (!estEtroit()) { ecrireMemoire(replie); }
    });
    cadre.addEventListener("click", function (evenement) {
      if (!estEtroit() || cadre.classList.contains("arbre-replie")) { return; }
      var arbre = document.getElementById("arbre");
      if (arbre && !arbre.contains(evenement.target)) { appliquer(true); }
    });
    if (etroit && etroit.addEventListener) {
      etroit.addEventListener("change", function () {
        appliquer(estEtroit() ? true : lireMemoire());
      });
    }
  }

  /* --- Verrouillage après inactivité ---------------------------------------------
     Le serveur verrouille la session après N minutes sans requête. Ici :
     - sans aucune interaction pendant N minutes, l'écran se verrouille de lui-même
       (rien ne reste affiché sur un poste laissé ouvert) ;
     - pendant une saisie longue sans requête, un signal d'activité part au plus
       une fois par minute, pour ne pas verrouiller au milieu d'une frappe. */
  var corps = document.body;
  var minutes = parseInt(corps.getAttribute("data-verrouillage-minutes") || "", 10);
  var urlActivite = corps.getAttribute("data-url-activite");
  var formVerrou = document.getElementById("form-verrouiller");

  if (minutes > 0 && formVerrou) {
    var delai = minutes * 60 * 1000;
    var derniereInteraction = Date.now();
    var dernierSignal = Date.now();
    var interagiDepuisSignal = false;

    var noter = function () { derniereInteraction = Date.now(); interagiDepuisSignal = true; };
    ["pointerdown", "keydown", "input", "wheel", "touchstart"].forEach(function (nom) {
      document.addEventListener(nom, noter, { passive: true, capture: true });
    });
    document.addEventListener("htmx:afterRequest", function () {
      dernierSignal = Date.now(); interagiDepuisSignal = false;
    });

    var jeton = function () {
      var champ = formVerrou.querySelector("input[name=csrfmiddlewaretoken]");
      return champ ? champ.value : "";
    };

    window.setInterval(function () {
      var instant = Date.now();
      if (instant - derniereInteraction >= delai) {
        formVerrou.submit();
        return;
      }
      if (urlActivite && interagiDepuisSignal && instant - dernierSignal >= 60 * 1000) {
        dernierSignal = instant; interagiDepuisSignal = false;
        window.fetch(urlActivite, {
          method: "POST", credentials: "same-origin",
          headers: { "X-CSRFToken": jeton(), "HX-Request": "true",
                     "HX-Current-URL": window.location.href }
        }).then(function (reponse) {
          var cible = reponse.headers.get("HX-Redirect");
          if (reponse.status === 401 && cible) { window.location.href = cible; }
        }).catch(function () { /* serveur arrêté : rien à faire */ });
      }
    }, 15 * 1000);
  }

  /* --- Listes qui soumettent leur formulaire dès qu'on change de valeur ----------
     Remplace l'attribut en ligne onchange="this.form.submit()" : la politique de
     contenu (CSP) de l'application refuse les scripts en ligne. */
  document.addEventListener("change", function (evt) {
    var cible = evt.target;
    if (cible && cible.hasAttribute && cible.hasAttribute("data-soumission-auto") && cible.form) {
      cible.form.submit();
    }
  });

  /* --- Édition en ligne : signaler un échec que HTMX ne remplace pas ------------ */
  function marquerEchec(evt) {
    var source = evt.detail && evt.detail.elt;
    var bloc = source && source.closest ? source.closest(".champ") : null;
    if (!bloc) { return; }
    bloc.classList.add("champ-non-enregistre");
    var etat = bloc.querySelector(".etat");
    if (etat) { etat.textContent = "Non enregistré : réessayez"; }
  }
  document.addEventListener("htmx:responseError", marquerEchec);
  document.addEventListener("htmx:sendError", marquerEchec);
})();
