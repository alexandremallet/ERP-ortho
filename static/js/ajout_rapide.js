/* Bouton « + » : créer une fiche (patient, médecin, contact) sans quitter l'écran
   (décision D101). Gabarit du bouton : templates/referentiels/_ajout_rapide_bouton.html ;
   formulaire et règles : apps/referentiels/ajout_rapide.py.

   - Le bouton [data-ajout-rapide] ouvre UNE fenêtre ordinaire (<dialog>) par-dessus
     l'écran : jamais vide (titre et « Annuler » dès l'ouverture), fermée par « Annuler »,
     par Échap, ou après la création. Elle ne bloque rien : ce n'est pas une fenêtre de
     choix obligatoire (fenetre_choix.js).
   - Le formulaire est chargé par HTMX, le texte de la recherche voisine pré-remplit le nom.
   - Fiche créée (ou homonyme « Utiliser celui-ci ») : la page n'est PAS rechargée ; la
     fiche est choisie à la place de l'utilisateur selon data-mode (select, radios, bouton,
     aller, rafraichir), puis un message bref le confirme.
   Aucun script en ligne : la politique de contenu les refuse. */
(function () {
  "use strict";
  if (window.__ajoutRapideCharge) { return; }
  window.__ajoutRapideCharge = true;

  var ID = "fenetre-ajout-rapide";
  var origine = null;

  /* --- Fenêtre ------------------------------------------------------------------------ */

  function element(balise, classe, texte) {
    var e = document.createElement(balise);
    if (classe) { e.className = classe; }
    if (texte) { e.textContent = texte; }
    return e;
  }

  function boutonFermer(libelle) {
    var b = element("button", "bouton", libelle || "Annuler");
    b.type = "button";
    b.setAttribute("data-ajout-rapide-fermer", "");
    return b;
  }

  function fenetre() {
    var d = document.getElementById(ID);
    if (d) { return d; }
    d = document.createElement("dialog");
    d.id = ID;
    d.className = "fenetre-ajout-rapide";
    d.setAttribute("aria-labelledby", "ajout-rapide-titre");
    document.body.appendChild(d);
    d.addEventListener("click", function (evt) {
      var b = evt.target && evt.target.closest ? evt.target.closest("[data-ajout-rapide-fermer]") : null;
      if (b && d.contains(b)) { evt.preventDefault(); d.close(); }
    });
    d.addEventListener("close", function () {
      while (d.firstChild) { d.removeChild(d.firstChild); }
      if (origine && origine.isConnected && !d.dataset.sansRetour) { origine.focus(); }
      delete d.dataset.sansRetour;
    });
    return d;
  }

  /* Contenu provisoire, ou message d'erreur : toujours un titre et une sortie. */
  function remplir(d, titre, texte, alerte) {
    while (d.firstChild) { d.removeChild(d.firstChild); }
    var bloc = element("div", "ajout-rapide-contenu");
    var h = element("h2", "", titre);
    h.id = "ajout-rapide-titre";
    bloc.appendChild(h);
    var p = element("p", alerte ? "rappel rappel-alerte" : "aide", texte);
    if (alerte) { p.setAttribute("role", "alert"); }
    bloc.appendChild(p);
    var actions = element("div", "ajout-rapide-actions");
    actions.appendChild(boutonFermer(alerte ? "Fermer" : "Annuler"));
    bloc.appendChild(actions);
    d.appendChild(bloc);
  }

  function garantirSortie(d) {
    if (!d.textContent.trim()) {
      remplir(d, "Ajout impossible", "La fenêtre n'a pas pu se remplir : fermez-la et réessayez.", true);
      return;
    }
    if (!d.querySelector("[data-ajout-rapide-fermer]")) {
      var actions = element("div", "ajout-rapide-actions");
      actions.appendChild(boutonFermer("Fermer"));
      d.appendChild(actions);
    }
  }

  function premierChamp(d) {
    var champ = d.querySelector(".champ-erreur input:not([type=hidden]), .champ-erreur select, " +
                                "input:not([type=hidden]):not([type=radio]):not([type=checkbox]), select");
    if (champ) {
      champ.focus();
      if (champ.select && champ.value && champ.tagName === "INPUT") {
        try { champ.setSelectionRange(champ.value.length, champ.value.length); } catch (e) { /* type sans curseur */ }
      }
    }
  }

  function ouvrir(bouton) {
    if (!window.htmx) { return; }
    origine = bouton;
    var d = fenetre();
    remplir(d, bouton.getAttribute("aria-label") || "Ajouter", "Chargement du formulaire…", false);
    if (!d.open) { d.showModal(); }
    var url = bouton.getAttribute("data-ajout-rapide");
    var selecteur = bouton.getAttribute("data-recherche");
    var champ = selecteur ? document.querySelector(selecteur) : null;
    var texte = champ && champ.value ? champ.value.trim().slice(0, 120) : "";
    if (texte) { url += (url.indexOf("?") >= 0 ? "&" : "?") + "nom=" + encodeURIComponent(texte); }
    window.htmx.ajax("GET", url, { target: d, swap: "innerHTML" });
  }

  document.addEventListener("click", function (evt) {
    var bouton = evt.target && evt.target.closest ? evt.target.closest("[data-ajout-rapide]") : null;
    if (!bouton) { return; }
    evt.preventDefault();
    ouvrir(bouton);
  });

  function dansLaFenetre(evt) {
    var d = document.getElementById(ID);
    if (!d || !evt.detail) { return null; }
    var cible = evt.detail.target || evt.detail.elt;
    return cible && (cible === d || d.contains(cible)) ? d : null;
  }

  document.addEventListener("htmx:afterSettle", function (evt) {
    var d = dansLaFenetre(evt);
    if (!d) { return; }
    var resultat = d.querySelector("[data-ajout-rapide-resultat]");
    if (resultat) { appliquer(d, resultat); return; }
    garantirSortie(d);
    if (evt.detail.target === d) { premierChamp(d); }
  });

  function echec(evt) {
    var d = dansLaFenetre(evt);
    if (!d || !d.open) { return; }
    var bloc = d.querySelector(".ajout-rapide-contenu");
    if (!bloc || !d.querySelector("form")) {
      remplir(d, "Ajout impossible", "Le formulaire n'a pas pu s'ouvrir. Fermez la fenêtre et réessayez.", true);
      return;
    }
    var ancien = d.querySelector(".ajout-rapide-echec");
    if (ancien) { ancien.remove(); }
    var p = element("p", "rappel rappel-alerte ajout-rapide-echec",
                    "La fiche n'a pas pu être enregistrée. Réessayez, ou fermez la fenêtre.");
    p.setAttribute("role", "alert");
    bloc.insertBefore(p, bloc.children[1] || null);
  }
  document.addEventListener("htmx:responseError", echec);
  document.addEventListener("htmx:sendError", echec);

  /* --- Choisir la fiche sur l'écran d'origine ------------------------------------------ */

  function annoncer(texte) {
    var zone = document.getElementById("ajout-rapide-annonce");
    if (!zone) {
      zone = element("div", "ajout-rapide-annonce");
      zone.id = "ajout-rapide-annonce";
      zone.setAttribute("role", "status");
      zone.setAttribute("aria-live", "polite");
      document.body.appendChild(zone);
    }
    zone.textContent = texte;
    zone.classList.add("visible");
    window.clearTimeout(zone.minuteur);
    zone.minuteur = window.setTimeout(function () { zone.classList.remove("visible"); }, 5000);
  }

  function changer(controle) {
    controle.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function choisirDansListe(bouton, fiche) {
    var liste = document.querySelector(bouton.getAttribute("data-cible"));
    if (!liste || liste.tagName !== "SELECT") { return false; }
    var option = null;
    for (var i = 0; i < liste.options.length; i++) {
      if (liste.options[i].value === fiche.pk) { option = liste.options[i]; break; }
    }
    if (!option) {
      option = new Option(fiche.libelle, fiche.pk);
      liste.add(option);
    }
    liste.value = fiche.pk;
    changer(liste);
    return true;
  }

  function choisirRadio(bouton, fiche) {
    var conteneur = document.querySelector(bouton.getAttribute("data-cible"));
    if (!conteneur) { return false; }
    var nom = bouton.getAttribute("data-champ") || "patient";
    var radio = null;
    var radios = conteneur.querySelectorAll("input[type=radio]");
    for (var i = 0; i < radios.length; i++) {
      if (radios[i].name === nom && radios[i].value === fiche.pk) { radio = radios[i]; break; }
    }
    if (!radio) {
      var etiquette = element("label", "choix-patient choix-ajoute");
      radio = document.createElement("input");
      radio.type = "radio";
      radio.name = nom;
      radio.value = fiche.pk;
      etiquette.appendChild(radio);
      var texte = element("span", "choix-patient-texte");
      texte.appendChild(element("strong", "", fiche.libelle));
      if (fiche.detail) { texte.appendChild(document.createTextNode(" ")); texte.appendChild(element("span", "discret", fiche.detail)); }
      etiquette.appendChild(texte);
      var vide = conteneur.querySelector(".vide");
      if (vide) { vide.remove(); }
      conteneur.insertBefore(etiquette, conteneur.firstChild);
    }
    radio.checked = true;
    changer(radio);
    if (radio.scrollIntoView) { radio.scrollIntoView({ block: "nearest" }); }
    return true;
  }

  function envoyerAvecBouton(bouton, fiche) {
    var formulaire = document.getElementById(bouton.getAttribute("data-formulaire") || "");
    var conteneur = document.querySelector(bouton.getAttribute("data-cible"));
    if (!formulaire || !conteneur) { return false; }
    var envoi = element("button", "bouton bouton-patient", fiche.libelle);
    envoi.type = "submit";
    envoi.name = bouton.getAttribute("data-champ") || "patient";
    envoi.value = fiche.pk;
    envoi.setAttribute("form", formulaire.id);
    var liste = conteneur.querySelector("ul");
    if (!liste) {
      liste = element("ul", "journee-liste-patients");
      var vide = conteneur.querySelector(".vide");
      if (vide) { vide.remove(); }
      conteneur.insertBefore(liste, conteneur.firstChild);
    }
    var ligne = document.createElement("li");
    ligne.appendChild(envoi);
    liste.insertBefore(ligne, liste.firstChild);
    if (formulaire.checkValidity()) {
      formulaire.requestSubmit(envoi);
      return "envoye";
    }
    formulaire.reportValidity();
    return "incomplet";
  }

  function appliquer(d, resultat) {
    var fiche = {
      pk: resultat.getAttribute("data-pk") || "",
      lieu: resultat.getAttribute("data-lieu") || "",
      libelle: resultat.getAttribute("data-libelle") || "",
      detail: resultat.getAttribute("data-detail") || "",
      message: resultat.getAttribute("data-message") || "Fiche créée."
    };
    var bouton = origine;
    if (!d.open || !bouton || !bouton.isConnected) {
      if (d.open) { d.close(); }
      annoncer(fiche.message.replace(" et choisie", "") + " Choisissez-la dans la liste.");
      return;
    }
    var mode = bouton.getAttribute("data-mode") || "";
    var message = fiche.message;
    d.dataset.sansRetour = mode === "select" || mode === "radios" ? "1" : "";
    d.close();
    var fait = true;
    if (mode === "select") {
      fait = choisirDansListe(bouton, fiche);
    } else if (mode === "radios") {
      fait = choisirRadio(bouton, fiche);
    } else if (mode === "bouton") {
      var etat = envoyerAvecBouton(bouton, fiche);
      fait = !!etat;
      if (etat === "incomplet") {
        message = bouton.getAttribute("data-si-incomplet") || "Fiche créée : complétez le formulaire, puis choisissez-la.";
      }
    } else if (mode === "aller") {
      var adresse = bouton.getAttribute("data-aller") || "";
      if (adresse) {
        window.location.assign(adresse.replace("__pk__", encodeURIComponent(fiche.pk))
                                      .replace("__lieu__", encodeURIComponent(fiche.lieu)));
      }
    } else if (mode === "rafraichir") {
      /* Une ou plusieurs zones (« #bloc-succession, #contacts ») relues sur le serveur. */
      var zones = (bouton.getAttribute("data-cible") || "").split(",");
      for (var z = 0; z < zones.length; z++) {
        var zone = zones[z].trim();
        if (zone && document.querySelector(zone) && window.htmx) {
          window.htmx.ajax("GET", window.location.pathname + window.location.search,
                           { target: zone, select: zone, swap: "outerHTML" });
        }
      }
    }
    if (!fait) { message = fiche.message.replace(" et choisie", "") + " Choisissez-la dans la liste."; }
    annoncer(message);
  }

  /* --- Bouton aligné sur la liste voisine ---------------------------------------------- */
  /* Dans <div class="avec-ajout-rapide">champ + bouton</div>, le « + » se place à la
     hauteur du contrôle (sous son libellé), quelle que soit la taille du texte. */

  function aligner() {
    var boutons = document.querySelectorAll(".avec-ajout-rapide > [data-ajout-rapide]");
    for (var i = 0; i < boutons.length; i++) {
      var b = boutons[i];
      var cadre = b.parentElement;
      var controle = cadre.querySelector("select, textarea, input:not([type=hidden]):not([type=radio]):not([type=checkbox])");
      if (!controle || !controle.offsetParent) { b.style.marginTop = ""; continue; }
      var haut = controle.getBoundingClientRect().top - cadre.getBoundingClientRect().top;
      var ecart = (controle.offsetHeight - b.offsetHeight) / 2;
      b.style.marginTop = Math.max(0, Math.round(haut + ecart)) + "px";
    }
  }
  var attente = null;
  function alignerBientot() {
    window.cancelAnimationFrame(attente);
    attente = window.requestAnimationFrame(aligner);
  }
  document.addEventListener("htmx:afterSettle", alignerBientot);
  document.addEventListener("toggle", alignerBientot, true);
  window.addEventListener("resize", alignerBientot);
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", alignerBientot);
  } else {
    alignerBientot();
  }
})();
