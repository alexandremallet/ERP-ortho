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

  /* --- Édition en ligne : jamais « Enregistrement… » sans fin ----------------------
     Après un remplacement, HTMX recopie un moment sur le nouveau contrôle les attributs
     « class » et « style » de l'ancien, puis les remet. Quand l'ancien contrôle portait un
     style posé par un script et pas de classe, cette remise oublie la classe
     « htmx-request » : le champ restait affiché « Enregistrement… » alors que tout était
     enregistré (défaut vu le 22/11/2026). Après chaque remplacement, on retire cette classe
     des éléments qui n'ont aucune requête en cours. */
  var enCours = new WeakMap();
  function compter(element, pas) {
    if (!element) { return; }
    var n = (enCours.get(element) || 0) + pas;
    if (n > 0) { enCours.set(element, n); } else { enCours["delete"](element); }
  }
  document.addEventListener("htmx:beforeRequest", function (evt) {
    compter(evt.detail && evt.detail.elt, 1);
  });
  document.addEventListener("htmx:afterRequest", function (evt) {
    compter(evt.detail && evt.detail.elt, -1);
  });
  document.addEventListener("htmx:afterSettle", function () {
    var restes = document.querySelectorAll("input.htmx-request, select.htmx-request, "
                                           + "textarea.htmx-request");
    for (var i = 0; i < restes.length; i++) {
      if (!enCours.has(restes[i])) { restes[i].classList.remove("htmx-request"); }
    }
  });

  /* --- Bulles d'explication « ? » (balise {% terme %}, apps/socle/glossaire.py) -------
     Une bulle s'ouvre au toucher du « ? », se place sans sortir de l'écran (portrait
     compris), se ferme au toucher dehors, sur Échap ou en retouchant le « ? ». Une seule
     ouverte à la fois. Sans ce script, la bulle s'affiche tant que le « ? » a le focus. */
  racineDocument().classList.add("glossaire-js");

  function racineDocument() { return document.documentElement; }
  var MARGE = 8;

  function bulleDe(terme) { return terme.querySelector(".bulle"); }
  function boutonDe(terme) { return terme.querySelector(".terme-bouton"); }

  function placer(terme) {
    var bulle = bulleDe(terme);
    var bouton = boutonDe(terme);
    if (!bulle || !bouton) { return; }
    var largeurEcran = document.documentElement.clientWidth;
    var hauteurEcran = document.documentElement.clientHeight;
    bulle.style.maxWidth = Math.max(160, Math.min(360, largeurEcran - 2 * MARGE)) + "px";
    bulle.style.left = "0px";
    bulle.style.top = "0px";
    var zone = bouton.getBoundingClientRect();
    var taille = bulle.getBoundingClientRect();
    var gauche = zone.left + zone.width / 2 - taille.width / 2;
    gauche = Math.max(MARGE, Math.min(gauche, largeurEcran - taille.width - MARGE));
    var haut = zone.bottom + 6;
    if (haut + taille.height > hauteurEcran - MARGE && zone.top - 6 - taille.height >= MARGE) {
      haut = zone.top - 6 - taille.height;  // pas la place dessous : au-dessus
    }
    haut = Math.max(MARGE, Math.min(haut, hauteurEcran - taille.height - MARGE));
    bulle.style.left = Math.round(gauche) + "px";
    bulle.style.top = Math.round(haut) + "px";
  }

  function fermer(terme, rendreFocus) {
    if (!terme || !terme.classList.contains("terme-ouvert")) { return; }
    terme.classList.remove("terme-ouvert");
    var bouton = boutonDe(terme);
    if (bouton) {
      bouton.setAttribute("aria-expanded", "false");
      if (rendreFocus) { bouton.focus(); }
    }
  }

  function fermerTout(sauf) {
    var ouverts = document.querySelectorAll(".terme.terme-ouvert");
    for (var i = 0; i < ouverts.length; i++) {
      if (ouverts[i] !== sauf) { fermer(ouverts[i], false); }
    }
  }

  function ouvrir(terme) {
    fermerTout(terme);
    terme.classList.add("terme-ouvert");
    var bouton = boutonDe(terme);
    if (bouton) { bouton.setAttribute("aria-expanded", "true"); }
    placer(terme);
  }

  document.addEventListener("click", function (evt) {
    var cible = evt.target;
    var bouton = cible && cible.closest ? cible.closest(".terme-bouton") : null;
    if (bouton) {
      var terme = bouton.closest(".terme");
      evt.preventDefault();
      evt.stopPropagation();  // un « ? » dans un résumé repliable ne le replie pas
      if (terme.classList.contains("terme-ouvert")) { fermer(terme, false); }
      else { ouvrir(terme); }
      return;
    }
    if (cible && cible.closest && cible.closest(".terme.terme-ouvert .bulle")) { return; }
    fermerTout(null);
  }, true);

  document.addEventListener("keydown", function (evt) {
    if (evt.key !== "Escape") { return; }
    var ouvert = document.querySelector(".terme.terme-ouvert");
    if (ouvert) { evt.preventDefault(); fermer(ouvert, true); }
  });

  function replacerOuverts() {
    var ouverts = document.querySelectorAll(".terme.terme-ouvert");
    for (var i = 0; i < ouverts.length; i++) { placer(ouverts[i]); }
  }
  window.addEventListener("resize", replacerOuverts);
  // La zone de travail défile dans son propre cadre : on suit le « ? » ou on ferme.
  document.addEventListener("scroll", function () { fermerTout(null); }, true);

  /* --- Lexique : recherche au fil de la frappe (sans accents ni majuscules) ---------- */
  function normaliser(texte) {
    return (texte || "").normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase();
  }

  function filtrerLexique(champ) {
    var liste = document.querySelector(champ.getAttribute("data-filtre-lexique"));
    if (!liste) { return; }
    var mots = normaliser(champ.value).split(/\s+/).filter(Boolean);
    var entrees = liste.querySelectorAll(".lexique-entree");
    var visibles = 0;
    for (var i = 0; i < entrees.length; i++) {
      var texte = entrees[i].getAttribute("data-recherche") || "";
      var garde = mots.every(function (mot) { return texte.indexOf(mot) !== -1; });
      entrees[i].hidden = !garde;
      if (garde) { visibles += 1; }
    }
    var vide = document.getElementById("lexique-vide");
    if (vide) { vide.hidden = visibles > 0; }
    var compte = document.getElementById("compte-lexique");
    if (compte) {
      compte.textContent = visibles + (visibles > 1 ? " mots" : " mot") + " sur "
        + entrees.length + ".";
    }
  }

  document.addEventListener("input", function (evt) {
    var cible = evt.target;
    if (cible && cible.hasAttribute && cible.hasAttribute("data-filtre-lexique")) {
      filtrerLexique(cible);
    }
  });

  /* --- Recherche unique (templates/socle/_recherche.html) -----------------------------
     Le panneau arrive par HTMX (POST, 200 ms après la frappe). Ici : l'ouvrir et le
     fermer, « / » pour chercher, flèches pour choisir, Entrée pour ouvrir, Échap pour
     fermer ; au doigt, toucher un résultat suffit. En portrait, la loupe ouvre la case. */
  var racineRecherche = document.querySelector("[data-recherche-unique]");
  if (racineRecherche) { brancherRecherche(racineRecherche); }

  function brancherRecherche(racine) {
    var champ = racine.querySelector("#recherche-champ");
    var deroulant = racine.querySelector("#recherche-deroulant");
    var panneau = racine.querySelector("#recherche-panneau");
    var assistant = racine.querySelector("#recherche-assistant");
    var loupe = racine.querySelector("[data-recherche-loupe]");
    if (!champ || !deroulant || !panneau || !assistant) { return; }
    var actif = -1;
    var fermeParUtilisateur = false;

    function options() {
      var liste = panneau.querySelectorAll(".recherche-option");
      var reponses = assistant.querySelectorAll(".recherche-reponse-lien");
      return Array.prototype.slice.call(liste).concat(Array.prototype.slice.call(reponses));
    }
    function contenu() {
      return panneau.textContent.trim() !== "" || assistant.textContent.trim() !== "";
    }
    function surligner(rang) {
      var liste = options();
      liste.forEach(function (o) {
        o.classList.remove("recherche-actif");
        o.removeAttribute("aria-selected");
      });
      actif = rang;
      if (rang < 0 || rang >= liste.length) {
        actif = -1;
        champ.removeAttribute("aria-activedescendant");
        return;
      }
      var choisi = liste[rang];
      choisi.classList.add("recherche-actif");
      choisi.setAttribute("aria-selected", "true");
      if (choisi.id) { champ.setAttribute("aria-activedescendant", choisi.id); }
      if (choisi.scrollIntoView) { choisi.scrollIntoView({ block: "nearest" }); }
    }
    function montrer() {
      if (!contenu() || fermeParUtilisateur) { cacher(); return; }
      deroulant.hidden = false;
      champ.setAttribute("aria-expanded", "true");
    }
    function cacher() {
      deroulant.hidden = true;
      champ.setAttribute("aria-expanded", "false");
      surligner(-1);
    }
    function ouvrirSaisie() {
      racine.classList.add("recherche-ouverte");
      if (loupe) { loupe.setAttribute("aria-expanded", "true"); }
      champ.focus();
    }
    function fermerSaisie() {
      cacher();
      racine.classList.remove("recherche-ouverte");
      if (loupe) { loupe.setAttribute("aria-expanded", "false"); }
    }

    document.addEventListener("htmx:afterSettle", function (evt) {
      var cible = evt.target;
      if (!cible || !racine.contains(cible)) { return; }
      surligner(-1);
      montrer();
    });
    champ.addEventListener("input", function () {
      fermeParUtilisateur = false;
      if (champ.value.trim().length < 2) { panneau.innerHTML = ""; montrer(); }
    });
    champ.addEventListener("focus", function () {
      fermeParUtilisateur = false;
      montrer();
    });
    champ.addEventListener("keydown", function (evt) {
      var liste = options();
      if (evt.key === "ArrowDown") {
        evt.preventDefault();
        fermeParUtilisateur = false;
        montrer();
        if (liste.length) { surligner(actif + 1 >= liste.length ? 0 : actif + 1); }
      } else if (evt.key === "ArrowUp") {
        evt.preventDefault();
        if (liste.length) { surligner(actif <= 0 ? liste.length - 1 : actif - 1); }
      } else if (evt.key === "Enter") {
        // DÉCISION PROVISOIRE : Entrée sans résultat choisi mène à la page complète des
        // résultats (envoi normal du formulaire), pas au premier résultat.
        if (actif >= 0 && actif < liste.length && !deroulant.hidden) {
          evt.preventDefault();
          liste[actif].click();
        }
      } else if (evt.key === "Escape") {
        evt.preventDefault();
        fermeParUtilisateur = true;
        if (!deroulant.hidden) { cacher(); } else { fermerSaisie(); champ.blur(); }
      }
    });
    racine.addEventListener("keydown", function (evt) {
      if (evt.key === "Escape" && evt.target !== champ) {
        fermeParUtilisateur = true;
        cacher();
        champ.focus();
      }
    });
    if (loupe) {
      loupe.addEventListener("click", function () {
        if (racine.classList.contains("recherche-ouverte")) { fermerSaisie(); }
        else { ouvrirSaisie(); }
      });
    }
    // Toucher en dehors : le panneau se ferme (la case aussi, en portrait).
    document.addEventListener("pointerdown", function (evt) {
      if (racine.contains(evt.target)) { return; }
      cacher();
      if (racine.classList.contains("recherche-ouverte")) { fermerSaisie(); }
    });
    // « / » : chercher, sauf pendant une saisie dans un autre champ.
    document.addEventListener("keydown", function (evt) {
      if (evt.key !== "/" || evt.ctrlKey || evt.altKey || evt.metaKey) { return; }
      var cible = evt.target;
      var nom = cible && cible.tagName ? cible.tagName.toLowerCase() : "";
      if (nom === "input" || nom === "textarea" || nom === "select"
          || (cible && cible.isContentEditable)) { return; }
      evt.preventDefault();
      ouvrirSaisie();
      champ.select();
    });
  }
})();
