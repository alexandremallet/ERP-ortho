/* Dictée à la voix : un micro sur chaque champ de texte libre (décision D105).

   Le mode vient des Paramètres du cabinet, posé par base.html sur <body data-dictee="…"> :
   - « appareil » (défaut) : reconnaissance sur la tablette SEULEMENT (processLocally) ; le
     son ne quitte jamais le poste. Si ce Chrome ne sait pas le faire, un message le dit et
     RIEN n'est lancé : jamais de bascule silencieuse vers la reconnaissance en ligne ;
   - « en_ligne » : reconnaissance ordinaire de Chrome (le son part chez Google), seulement
     si l'utilisateur l'a choisie dans les Paramètres ;
   - « eteinte », ou attribut absent : aucun micro.

   Champs équipés : <textarea> et <input type="text"> (ou sans type), modifiables. Exclus :
   recherche, mot de passe, e-mail, téléphone, nombres, dates, champs en lecture seule ou
   désactivés, champs marqués data-sans-dictee (ou dans un bloc marqué), et champs
   d'identifiants ou de codes (IBAN, n° de sécurité sociale, RPPS, ADELI, code postal…),
   reconnus à leur nom, à leur type de clavier (inputmode), à leur saisie automatique
   (autocomplete), à un motif imposé (pattern) ou à une longueur maximale courte.

   Le bouton est posé juste après le champ, en position absolue ancrée sur le champ
   (CSS anchor positioning) : il ne prend aucune place dans la mise en page. Les champs
   arrivés plus tard (HTMX) sont équipés par un MutationObserver.

   Un toucher démarre, un autre arrête ; une seule dictée à la fois ; aller dans un autre
   champ, changer de page ou d'onglet arrête la dictée. Le texte reconnu s'écrit à la
   place du curseur (à la fin si le champ n'a pas le focus) ; les résultats provisoires
   sont remplacés, jamais ajoutés. À la fin : événements « input » puis « change », ce
   qu'écoute l'édition en ligne (apps/socle/edition.py, hx-trigger="change") : le texte
   dicté est enregistré comme une saisie au clavier.

   Rien n'est journalisé ni envoyé à l'application par ce script : le texte reste dans le
   champ jusqu'à son enregistrement normal. */
(function () {
  "use strict";

  var corps = document.body;
  if (!corps) { return; }

  var LANGUE = "fr-FR";
  var MODES = { appareil: true, en_ligne: true, eteinte: true };
  var LONGUEUR_MINIMALE = 16;       // maxlength plus court : un code, pas un texte
  var DELAI_SECURITE_MS = 5000;     // arrêt forcé si Chrome ne signale pas la fin

  var MESSAGES = {
    ecoute: "J'écoute… Parlez, puis touchez de nouveau le micro pour arrêter.",
    telechargement: "Téléchargement de la reconnaissance vocale en français (une seule fois)…",
    indisponible: "La dictée sur la tablette n'est pas disponible dans ce Chrome. Vous pouvez "
      + "utiliser la dictée de Windows (touche Windows + H) ou autoriser la dictée en ligne "
      + "dans les Paramètres.",
    absente: "La dictée n'est pas disponible dans ce navigateur. Vous pouvez utiliser la "
      + "dictée de Windows (touche Windows + H).",
    refus: "Le micro est refusé. Pour l'autoriser : touchez le cadenas ou le menu ⋮ en haut "
      + "de la fenêtre, puis « Paramètres du site », et réglez « Micro » sur « Autoriser ». "
      + "Vérifiez aussi Windows : Paramètres, Confidentialité et sécurité, Microphone.",
    pasDeMicro: "Aucun micro n'a été trouvé. Vérifiez que le micro de la tablette est allumé "
      + "(Windows : Paramètres, Système, Son).",
    rienEntendu: "Je n'ai rien entendu. Touchez le micro, puis parlez tout de suite, près de "
      + "la tablette.",
    reseau: "La dictée en ligne a besoin d'Internet : vérifiez la connexion, puis réessayez.",
    enLigneRefusee: "Chrome refuse la dictée en ligne sur ce poste. Vous pouvez utiliser la "
      + "dictée de Windows (touche Windows + H).",
    geste: "Touchez de nouveau le micro pour lancer le téléchargement de la reconnaissance "
      + "vocale.",
    trop: "Le champ est limité : la fin de la dictée n'a pas pu être écrite.",
    autre: "La dictée s'est arrêtée sur un problème. Touchez le micro pour réessayer."
  };

  // Mots qui, dans le nom d'un champ, désignent un identifiant, un code, un nombre ou
  // une adresse électronique : pas de micro (la dictée y ferait plus de mal que de bien).
  var MOTS_EXCLUS = {
    iban: 1, bic: 1, nir: 1, secu: 1, securite: 1, insee: 1, nss: 1, rpps: 1, adeli: 1,
    finess: 1, siret: 1, siren: 1, postal: 1, cp: 1, telephone: 1, tel: 1, portable: 1,
    fixe: 1, fax: 1, mobile: 1, email: 1, mail: 1, courriel: 1, apicrypt: 1, mssante: 1,
    montant: 1, prix: 1, tarif: 1, coefficient: 1, coef: 1, km: 1, kilometres: 1,
    date: 1, heure: 1, numero: 1, num: 1, reference: 1, ref: 1, code: 1, cotation: 1,
    identifiant: 1, username: 1, login: 1, password: 1, mdp: 1, url: 1, lien: 1, q: 1,
    recherche: 1, csrfmiddlewaretoken: 1
  };
  var MORCEAUX_EXCLUS = /iban|rpps|adeli|siret|finess|apicrypt|mssante|telephone|password|courriel|email/;
  var CLAVIERS_EXCLUS = { numeric: 1, decimal: 1, tel: 1, email: 1, url: 1, search: 1 };
  var SAISIE_AUTO_EXCLUE = /(^|\s)(username|current-password|new-password|one-time-code|email|tel(-[a-z-]+)?|postal-code|cc-[a-z-]+|bday(-[a-z]+)?|url|impp|transaction-amount)(\s|$)/;

  var Reconnaissance = window.SpeechRecognition || window.webkitSpeechRecognition || null;
  var ancrageCss = !!(window.CSS && CSS.supports && CSS.supports("anchor-name", "--dictee"));
  if (ancrageCss) { document.documentElement.classList.add("dictee-ancrage"); }

  var compteur = 0;
  var session = null;       // dictée en cours
  var sortante = null;      // dictée dont l'arrêt est demandé, en attente de « end »
  var preparation = null;   // vérification « sur la tablette » en cours (avant le démarrage)
  var ecritureInterne = false;

  function mode() {
    var valeur = corps.getAttribute("data-dictee") || "";
    return MODES[valeur] ? valeur : "eteinte";
  }

  /* --- Quels champs ? ------------------------------------------------------------- */

  function nomExclu(nom) {
    var texte = (nom || "").toLowerCase();
    if (!texte) { return false; }
    if (MORCEAUX_EXCLUS.test(texte)) { return true; }
    var mots = texte.split(/[^a-z0-9]+/);
    for (var i = 0; i < mots.length; i++) {
      if (MOTS_EXCLUS[mots[i]]) { return true; }
    }
    return false;
  }

  function admissible(champ) {
    if (!champ || champ.nodeType !== 1 || !champ.isConnected) { return false; }
    if (champ.tagName === "INPUT") {
      var type = (champ.getAttribute("type") || "text").toLowerCase();
      if (type !== "text") { return false; }
    } else if (champ.tagName !== "TEXTAREA") {
      return false;
    }
    if (champ.readOnly || champ.disabled || champ.matches(":disabled") || champ.hidden) {
      return false;
    }
    if (champ.closest("[data-sans-dictee], [role=search], [data-recherche-unique]")) {
      return false;
    }
    var role = (champ.getAttribute("role") || "").toLowerCase();
    if (role === "combobox" || role === "searchbox") { return false; }
    if (CLAVIERS_EXCLUS[(champ.getAttribute("inputmode") || "").toLowerCase()]) { return false; }
    if (SAISIE_AUTO_EXCLUE.test((champ.getAttribute("autocomplete") || "").toLowerCase())) {
      return false;
    }
    if (champ.hasAttribute("pattern")) { return false; }
    if (champ.maxLength > 0 && champ.maxLength < LONGUEUR_MINIMALE) { return false; }
    if (nomExclu(champ.getAttribute("name")) || nomExclu(champ.id)) { return false; }
    return true;
  }

  /* --- Bouton micro ------------------------------------------------------------------- */

  var SVG = "http://www.w3.org/2000/svg";

  function icone() {
    var svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", "24");
    svg.setAttribute("height", "24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    var trace = document.createElementNS(SVG, "path");
    trace.setAttribute("fill", "currentColor");
    trace.setAttribute("d", "M12 14a3 3 0 0 0 3-3V5a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3zm5-3a5 5 0 0 1-10 0H5"
      + "a7 7 0 0 0 6 6.92V21H8v2h8v-2h-3v-3.08A7 7 0 0 0 19 11h-2z");
    svg.appendChild(trace);
    return svg;
  }

  function texteSansChamps(noeud) {
    var morceaux = [];
    for (var i = 0; i < noeud.childNodes.length; i++) {
      var enfant = noeud.childNodes[i];
      if (enfant.nodeType === 3) { morceaux.push(enfant.nodeValue); continue; }
      if (enfant.nodeType !== 1) { continue; }
      if (/^(INPUT|TEXTAREA|SELECT|BUTTON|SCRIPT|STYLE)$/.test(enfant.tagName)) { continue; }
      if (enfant.classList.contains("dictee-message")) { continue; }
      morceaux.push(texteSansChamps(enfant));
    }
    return morceaux.join(" ");
  }

  function libelleDe(champ) {
    var texte = champ.getAttribute("aria-label") || "";
    if (!texte && champ.labels && champ.labels.length) { texte = texteSansChamps(champ.labels[0]); }
    if (!texte) { texte = champ.getAttribute("placeholder") || ""; }
    texte = texte.replace(/\s+/g, " ").trim();
    if (texte.length > 60) { texte = texte.slice(0, 59) + "…"; }
    return texte;
  }

  function etiqueter(bouton, champ, ecoute) {
    var libelle = libelleDe(champ);
    var action = ecoute ? "Arrêter la dictée" : "Dicter à la voix";
    bouton.setAttribute("aria-label", libelle ? action + " : " + libelle : action);
    bouton.title = ecoute ? "Arrêter la dictée"
      : (mode() === "en_ligne" ? "Dicter (reconnaissance en ligne, chez Google)"
                               : "Dicter (reconnaissance sur la tablette)");
  }

  function equiper(champ) {
    if (champ._dicteeBouton && champ._dicteeBouton.isConnected) { return; }
    var bouton = document.createElement("button");
    bouton.type = "button";
    bouton.className = "dictee-micro";
    bouton.setAttribute("aria-pressed", "false");
    if (champ.id) { bouton.setAttribute("aria-controls", champ.id); }
    bouton.appendChild(icone());
    bouton._dicteeChamp = champ;
    champ._dicteeBouton = bouton;
    etiqueter(bouton, champ, false);
    champ.classList.add("dictee-champ");
    if (ancrageCss) {
      compteur += 1;
      var ancre = "--dictee-" + compteur;
      champ.style.setProperty("anchor-name", ancre);
      bouton.style.setProperty("position-anchor", ancre);
      // Le bouton se place par rapport au parent du champ, dans le même cadre de
      // défilement : il suit le champ et ne déborde pas sur la barre du haut.
      var parent = champ.parentElement;
      if (parent && window.getComputedStyle(parent).position === "static") {
        parent.classList.add("dictee-porteur");
      }
    }
    champ.insertAdjacentElement("afterend", bouton);
  }

  function retirer(champ) {
    var bouton = champ._dicteeBouton;
    if (session && session.champ === champ) { abandonnerSession(session); }
    if (sortante && sortante.champ === champ) { abandonnerSession(sortante); }
    if (bouton && bouton.parentNode) { bouton.parentNode.removeChild(bouton); }
    effacerMessage(champ);
    champ._dicteeBouton = null;
    champ.classList.remove("dictee-champ", "dictee-champ-ecoute");
    champ.style.removeProperty("anchor-name");
  }

  function balayer(racine) {
    if (!racine || racine.nodeType !== 1) { return; }
    var actif = mode() !== "eteinte";
    var champs = [];
    if (racine.matches("input, textarea")) { champs.push(racine); }
    var trouves = racine.querySelectorAll("input, textarea");
    for (var i = 0; i < trouves.length; i++) { champs.push(trouves[i]); }
    for (var j = 0; j < champs.length; j++) {
      var champ = champs[j];
      if (actif && admissible(champ)) { equiper(champ); }
      else if (champ._dicteeBouton) { retirer(champ); }
    }
  }

  /* --- Messages près du champ ------------------------------------------------------- */

  function afficher(champ, texte, genre) {
    effacerMessage(champ);
    if (!champ.isConnected) { return; }
    var message = document.createElement("p");
    message.className = "dictee-message dictee-message-" + genre;
    message.setAttribute("role", genre === "erreur" ? "alert" : "status");
    message.textContent = texte;
    champ._dicteeMessage = message;
    var apres = champ._dicteeBouton && champ._dicteeBouton.isConnected ? champ._dicteeBouton : champ;
    apres.insertAdjacentElement("afterend", message);
  }

  function effacerMessage(champ) {
    var message = champ && champ._dicteeMessage;
    if (message && message.parentNode) { message.parentNode.removeChild(message); }
    if (champ) { champ._dicteeMessage = null; }
  }

  function messageErreur(code) {
    switch (code) {
      case "not-allowed": return MESSAGES.refus;
      case "audio-capture": return MESSAGES.pasDeMicro;
      case "no-speech": return MESSAGES.rienEntendu;
      case "network": return MESSAGES.reseau;
      case "language-not-supported": return MESSAGES.indisponible;
      case "service-not-allowed":
        return mode() === "en_ligne" ? MESSAGES.enLigneRefusee : MESSAGES.indisponible;
      default: return MESSAGES.autre;
    }
  }

  /* --- Mise en forme du texte reconnu --------------------------------------------- */

  function majusculeInitiale(texte) {
    return texte.replace(/^(\s*)(\S)/, function (tout, blanc, lettre) {
      return blanc + lettre.toLocaleUpperCase("fr-FR");
    });
  }

  function mettreEnForme(brut, avant, apres) {
    var texte = (brut || "").replace(/\s+/g, " ").trim();
    if (!texte) { return ""; }
    // Majuscule après un point, un point d'interrogation ou d'exclamation dictés.
    texte = texte.replace(/([.!?…]\s+)(\S)/g, function (tout, ponctuation, lettre) {
      return ponctuation + lettre.toLocaleUpperCase("fr-FR");
    });
    var debutDePhrase = /^\s*$/.test(avant) || /[.!?…]\s*$/.test(avant) || /\n\s*$/.test(avant);
    if (debutDePhrase) { texte = majusculeInitiale(texte); }
    if (avant && !/[\s(«'’"\/-]$/.test(avant) && !/^[,.]/.test(texte)) { texte = " " + texte; }
    if (apres && !/^[\s.,;:!?)»…]/.test(apres)) { texte = texte + " "; }
    return texte;
  }

  function texteReconnu(resultats) {
    var morceaux = [];
    for (var i = 0; i < resultats.length; i++) {
      var resultat = resultats[i];
      var alternative = resultat && resultat[0];
      var transcription = alternative && alternative.transcript ? String(alternative.transcript) : "";
      if (transcription.trim()) { morceaux.push(transcription.trim()); }
    }
    return morceaux.join(" ");
  }

  function signaler(champ, nom) {
    ecritureInterne = true;
    try { champ.dispatchEvent(new Event(nom, { bubbles: true })); }
    finally { ecritureInterne = false; }
  }

  function ecrire(s, brut) {
    var champ = s.champ;
    if (!champ.isConnected) { abandonnerSession(s); return; }
    var valeur = champ.value;
    var longueur = s.ecrit ? s.insere.length : s.remplace;
    if (s.ecrit && valeur.substr(s.debut, s.insere.length) !== s.insere) {
      // Le champ a changé sous la dictée (saisie au clavier ailleurs) : on s'arrête là.
      arreterSession(s);
      return;
    }
    var avant = valeur.slice(0, s.debut);
    var apres = valeur.slice(s.debut + longueur);
    var texte = mettreEnForme(brut, avant, apres);
    if (champ.maxLength > 0 && avant.length + texte.length + apres.length > champ.maxLength) {
      texte = texte.slice(0, Math.max(0, champ.maxLength - avant.length - apres.length));
      s.tronque = true;
    }
    if (s.ecrit && texte === s.insere) { return; }
    champ.setRangeText(texte, s.debut, s.debut + longueur, "end");
    s.insere = texte;
    s.ecrit = true;
    if (document.activeElement !== champ && champ.tagName === "TEXTAREA"
        && s.debut + texte.length >= champ.value.length) {
      champ.scrollTop = champ.scrollHeight;
    }
    signaler(champ, "input");
  }

  /* --- Démarrer, arrêter ------------------------------------------------------------- */

  function etatEcoute(champ, bouton, ecoute) {
    if (bouton) {
      bouton.setAttribute("aria-pressed", ecoute ? "true" : "false");
      bouton.classList.toggle("dictee-ecoute", ecoute);
      etiqueter(bouton, champ, ecoute);
    }
    champ.classList.toggle("dictee-champ-ecoute", ecoute);
  }

  function lancer(champ, bouton, surAppareil) {
    if (!champ.isConnected || !admissible(champ)) { return; }
    var reco;
    try {
      reco = new Reconnaissance();
      reco.lang = LANGUE;
      reco.continuous = true;
      reco.interimResults = true;
      reco.maxAlternatives = 1;
      if (surAppareil) {
        reco.processLocally = true;
        if (reco.processLocally !== true) {  // propriété ignorée : refuser plutôt qu'envoyer
          afficher(champ, MESSAGES.indisponible, "erreur");
          return;
        }
      } else if ("processLocally" in reco) {
        reco.processLocally = false;
      }
    } catch (erreur) {
      afficher(champ, surAppareil ? MESSAGES.indisponible : MESSAGES.absente, "erreur");
      return;
    }
    var focalise = document.activeElement === champ;
    var debut = focalise ? champ.selectionStart : champ.value.length;
    var fin = focalise ? champ.selectionEnd : champ.value.length;
    var s = {
      champ: champ, bouton: bouton, reco: reco, debut: debut, remplace: Math.max(0, fin - debut),
      insere: "", ecrit: false, erreur: null, fini: false, minuteur: null, tronque: false
    };
    session = s;
    // Une dictée arrêtée reçoit encore ses derniers résultats, puis « end » : elle se
    // termine d'elle-même, même si une autre a déjà commencé ailleurs.
    reco.onresult = function (evenement) {
      if (s.fini) { return; }
      ecrire(s, texteReconnu(evenement.results));
    };
    reco.onerror = function (evenement) {
      if (s.fini || !evenement || evenement.error === "aborted") { return; }
      s.erreur = evenement.error || "inconnue";
    };
    reco.onend = function () { finir(s); };
    etatEcoute(champ, bouton, true);
    afficher(champ, MESSAGES.ecoute, "info");
    try {
      reco.start();
    } catch (erreur) {
      s.erreur = "demarrage";
      finir(s);
    }
  }

  function finir(s) {
    if (s.fini) { return; }
    s.fini = true;
    if (s.minuteur) { window.clearTimeout(s.minuteur); }
    if (session === s) { session = null; }
    if (sortante === s) { sortante = null; }
    s.reco.onresult = s.reco.onerror = s.reco.onend = null;
    etatEcoute(s.champ, s.bouton, false);
    if (s.erreur) { afficher(s.champ, messageErreur(s.erreur), "erreur"); }
    else if (s.tronque) { afficher(s.champ, MESSAGES.trop, "erreur"); }
    else { effacerMessage(s.champ); }
    if (s.ecrit && s.champ.isConnected) {
      // Comme une saisie au clavier : « change » déclenche l'enregistrement en ligne.
      signaler(s.champ, "change");
    }
  }

  function arreterSession(s) {
    if (!s || s.fini) { return; }
    if (session === s) { session = null; }  // une seule dictée à la fois, dès maintenant
    sortante = s;
    try { s.reco.stop(); } catch (erreur) { finir(s); return; }
    if (!s.minuteur) {
      s.minuteur = window.setTimeout(function () {
        try { s.reco.abort(); } catch (erreur) { /* déjà arrêtée */ }
        finir(s);
      }, DELAI_SECURITE_MS);
    }
  }

  function abandonnerSession(s) {
    if (!s || s.fini) { return; }
    try { s.reco.abort(); } catch (erreur) { /* déjà arrêtée */ }
    finir(s);
  }

  function arreter() { arreterSession(session); }
  function abandonner() { abandonnerSession(session); abandonnerSession(sortante); }

  function demarrer(champ, bouton) {
    if (session) {
      // Même micro : arrêt normal (Chrome rend ses derniers résultats). Autre micro : la
      // dictée en cours s'arrête tout de suite, son texte déjà écrit reste et s'enregistre.
      if (session.champ === champ) { arreter(); return; }
      abandonnerSession(session);
    }
    if (sortante && !sortante.fini) {
      // Une dictée finit de s'arrêter : un toucher de plus sur son micro ne relance rien ;
      // sur un autre micro, elle s'arrête tout de suite (jamais deux micros ouverts).
      if (sortante.champ === champ) { return; }
      abandonnerSession(sortante);
    }
    if (preparation) {
      var memePreparation = preparation.champ === champ;
      preparation = null;
      effacerMessage(champ);
      if (memePreparation) { return; }
    }
    effacerMessage(champ);
    var choix = mode();
    if (choix === "eteinte") { return; }
    if (!Reconnaissance) {
      afficher(champ, choix === "appareil" ? MESSAGES.indisponible : MESSAGES.absente, "erreur");
      return;
    }
    if (choix === "en_ligne") { lancer(champ, bouton, false); return; }

    // « Sur la tablette » : la reconnaissance sur l'appareil doit exister ET le français
    // y être disponible ; sinon on le dit, sans jamais passer par le service en ligne.
    if (typeof Reconnaissance.available !== "function"
        || !("processLocally" in Reconnaissance.prototype)) {
      afficher(champ, MESSAGES.indisponible, "erreur");
      return;
    }
    var options = { langs: [LANGUE], processLocally: true };
    var attente = { champ: champ };
    preparation = attente;
    bouton.setAttribute("aria-busy", "true");
    var fin = function () {
      bouton.removeAttribute("aria-busy");
      if (preparation === attente) { preparation = null; }
    };
    var echec = function (erreur) {
      if (preparation !== attente) { return; }
      var sansGeste = erreur && erreur.name === "NotAllowedError";
      afficher(champ, sansGeste ? MESSAGES.geste : MESSAGES.indisponible, "erreur");
    };
    var etat;
    try { etat = Reconnaissance.available(options); } catch (erreur) { echec(erreur); fin(); return; }
    Promise.resolve(etat).then(function (disponibilite) {
      if (preparation !== attente) { return null; }
      if (disponibilite === "available") { fin(); lancer(champ, bouton, true); return null; }
      if ((disponibilite === "downloadable" || disponibilite === "downloading")
          && typeof Reconnaissance.install === "function") {
        afficher(champ, MESSAGES.telechargement, "info");
        // Appelé dans la foulée du toucher : Chrome exige un geste de l'utilisateur.
        return Promise.resolve(Reconnaissance.install(options)).then(function (installe) {
          if (preparation !== attente) { return; }
          if (installe === true) { fin(); lancer(champ, bouton, true); }
          else { afficher(champ, MESSAGES.indisponible, "erreur"); }
        });
      }
      afficher(champ, MESSAGES.indisponible, "erreur");
      return null;
    }).catch(echec).then(fin, fin);
  }

  /* --- Événements ------------------------------------------------------------------ */

  // Garder le focus dans le champ quand on touche le micro (sinon le champ le perd,
  // s'enregistre et peut être remplacé avant même que la dictée commence).
  document.addEventListener("mousedown", function (evenement) {
    var cible = evenement.target;
    if (cible && cible.closest && cible.closest(".dictee-micro")) { evenement.preventDefault(); }
  }, true);

  document.addEventListener("click", function (evenement) {
    var cible = evenement.target;
    var bouton = cible && cible.closest ? cible.closest(".dictee-micro") : null;
    if (!bouton) { return; }
    evenement.preventDefault();
    evenement.stopPropagation();
    var champ = bouton._dicteeChamp;
    if (!champ || !champ.isConnected) { return; }
    demarrer(champ, bouton);
  }, true);

  // Aller dans un autre champ (ou tout autre élément qui prend le focus) arrête la dictée.
  document.addEventListener("focusin", function (evenement) {
    if (!session) { return; }
    var cible = evenement.target;
    if (cible === session.champ || cible === session.bouton) { return; }
    arreter();
  });

  // Une saisie au clavier efface le dernier message d'erreur de la dictée.
  document.addEventListener("input", function (evenement) {
    if (ecritureInterne) { return; }
    var champ = evenement.target;
    if (champ && champ._dicteeMessage && !(session && session.champ === champ)) {
      effacerMessage(champ);
    }
  });

  document.addEventListener("visibilitychange", function () {
    if (document.hidden) { arreter(); }
  });
  window.addEventListener("pagehide", abandonner);

  // Réglage changé dans les Paramètres (réponse HTMX, en-tête HX-Trigger « dictee-mode »).
  document.addEventListener("dictee-mode", function (evenement) {
    var nouveau = evenement.detail && evenement.detail.mode;
    if (!MODES[nouveau]) { return; }
    abandonner();
    preparation = null;
    corps.setAttribute("data-dictee", nouveau);
  });

  /* --- Champs arrivés plus tard (HTMX) ---------------------------------------------- */

  function apresRetrait(noeud) {
    if (session && !session.champ.isConnected) { abandonnerSession(session); }
    if (sortante && !sortante.champ.isConnected) { abandonnerSession(sortante); }
    if (noeud.nodeType !== 1) { return; }
    var champs = noeud.matches("input, textarea") ? [noeud] : noeud.querySelectorAll("input, textarea");
    for (var i = 0; i < champs.length; i++) {
      var bouton = champs[i]._dicteeBouton;
      if (bouton && bouton.isConnected && !champs[i].isConnected) {
        bouton.parentNode.removeChild(bouton);  // le champ est parti seul : son micro aussi
      }
    }
  }

  // HTMX, en fin de remplacement (« settle »), remet sur les nouveaux éléments les
  // attributs envoyés par le serveur : la classe et l'ancre posées ici disparaissent
  // alors du champ (et la classe de son parent). On les repose.
  function reparer(champ) {
    var bouton = champ._dicteeBouton;
    if (!bouton || !bouton.isConnected) { return; }
    if (!champ.classList.contains("dictee-champ")) { champ.classList.add("dictee-champ"); }
    if (session && session.champ === champ && !champ.classList.contains("dictee-champ-ecoute")) {
      champ.classList.add("dictee-champ-ecoute");
    }
    if (!ancrageCss) { return; }
    var ancre = bouton.style.getPropertyValue("position-anchor");
    if (ancre && champ.style.getPropertyValue("anchor-name") !== ancre) {
      champ.style.setProperty("anchor-name", ancre);
    }
    var parent = champ.parentElement;
    if (parent && !parent.classList.contains("dictee-porteur")
        && window.getComputedStyle(parent).position === "static") {
      parent.classList.add("dictee-porteur");
    }
  }

  function reparerAutour(element) {
    if (element._dicteeBouton) { reparer(element); return; }
    var enfants = element.children || [];
    for (var i = 0; i < enfants.length; i++) {
      if (enfants[i]._dicteeBouton) { reparer(enfants[i]); }
    }
  }

  var observateur = new MutationObserver(function (mutations) {
    for (var i = 0; i < mutations.length; i++) {
      var mutation = mutations[i];
      if (mutation.type === "attributes") {
        var nom = mutation.attributeName;
        if (mutation.target === corps && nom === "data-dictee") { balayer(corps); continue; }
        if (nom === "class" || nom === "style") { reparerAutour(mutation.target); continue; }
        if (mutation.target !== corps) { balayer(mutation.target); }
        continue;
      }
      for (var j = 0; j < mutation.removedNodes.length; j++) { apresRetrait(mutation.removedNodes[j]); }
      for (var k = 0; k < mutation.addedNodes.length; k++) {
        var ajout = mutation.addedNodes[k];
        if (ajout.nodeType === 1 && !ajout.classList.contains("dictee-micro")
            && !ajout.classList.contains("dictee-message")) {
          balayer(ajout);
        }
      }
    }
  });
  observateur.observe(corps, {
    childList: true, subtree: true, attributes: true,
    attributeFilter: ["disabled", "readonly", "type", "hidden", "data-sans-dictee", "inputmode",
                      "name", "data-dictee", "class", "style"]
  });

  balayer(corps);
})();
