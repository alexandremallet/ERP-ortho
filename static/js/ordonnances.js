/* Ordonnances (lot 5) : photo par la caméra, glisser-déposer, redressement dans un
   <canvas>, copie dans le presse-papiers, rafraîchissement de la zone d'envoi après une
   saisie de la fiche d'appel. Écrit à la main, sans bibliothèque ni appel hors de
   l'application (127.0.0.1). Le fichier d'origine part tel quel ; l'image redressée est
   envoyée à part, comme document distinct. */
(function () {
  "use strict";

  function afficher(element, texte, erreur) {
    if (!element) { return; }
    element.textContent = texte || "";
    element.classList.toggle("erreur", !!erreur);
  }

  function jetonCsrf(racine) {
    var champ = (racine || document).querySelector("input[name=csrfmiddlewaretoken]");
    return champ ? champ.value : "";
  }

  /* --- Capture : caméra, choix de fichier, glisser-déposer ------------------------- */
  var TYPES = /^(image\/(png|jpeg|webp)|application\/pdf)$/;
  var EXTENSIONS = /\.(png|jpe?g|webp|pdf)$/i;

  function brancherCapture(bloc) {
    var input = bloc.querySelector("input[type=file]");
    if (!input) { return; }
    bloc.classList.add("js-capture");
    var message = bloc.querySelector("[data-capture-message]");
    var figure = bloc.querySelector("[data-capture-apercu]");
    var image = bloc.querySelector("[data-capture-image]");
    var legende = bloc.querySelector("[data-capture-nom]");
    var video = bloc.querySelector("[data-camera-video]");
    var activer = bloc.querySelector("[data-camera-activer]");
    var photo = bloc.querySelector("[data-camera-photo]");
    var arreter = bloc.querySelector("[data-camera-arreter]");
    var depot = bloc.querySelector("[data-depot]");
    var flux = null;
    var urlApercu = null;

    function montrer(fichier) {
      if (urlApercu) { URL.revokeObjectURL(urlApercu); urlApercu = null; }
      figure.hidden = false;
      if (/^image\//.test(fichier.type)) {
        urlApercu = URL.createObjectURL(fichier);
        image.src = urlApercu;
        image.hidden = false;
      } else {
        image.hidden = true;
        image.removeAttribute("src");
      }
      legende.textContent = fichier.name + " (" + Math.round(fichier.size / 1024) + " Ko)";
    }

    function definir(fichier) {
      if (!fichier) { return; }
      if (!TYPES.test(fichier.type) && !EXTENSIONS.test(fichier.name)) {
        afficher(message, "Type de fichier non pris en charge : image (PNG, JPEG, WebP) ou PDF.", true);
        return;
      }
      try {
        var transfert = new DataTransfer();
        transfert.items.add(fichier);
        input.files = transfert.files;
      } catch (e) {
        afficher(message, "Ce navigateur ne permet pas le dépôt : utilisez « Choisir un fichier ».", true);
        return;
      }
      montrer(fichier);
      afficher(message, "Fichier prêt : vérifiez l'aperçu, puis enregistrez l'ordonnance.", false);
    }

    input.addEventListener("change", function () {
      if (input.files && input.files[0]) {
        montrer(input.files[0]);
        afficher(message, "Fichier prêt : vérifiez l'aperçu, puis enregistrez l'ordonnance.", false);
      }
    });

    if (depot) {
      ["dragenter", "dragover"].forEach(function (nom) {
        depot.addEventListener(nom, function (evt) { evt.preventDefault(); depot.classList.add("survol"); });
      });
      ["dragleave", "dragend"].forEach(function (nom) {
        depot.addEventListener(nom, function () { depot.classList.remove("survol"); });
      });
      depot.addEventListener("drop", function (evt) {
        evt.preventDefault();
        depot.classList.remove("survol");
        var fichiers = evt.dataTransfer && evt.dataTransfer.files;
        if (fichiers && fichiers.length > 1) {
          afficher(message, "Un seul fichier à la fois : le premier est retenu.", false);
        }
        definir(fichiers && fichiers[0]);
      });
    }

    function couper() {
      if (flux) { flux.getTracks().forEach(function (piste) { piste.stop(); }); flux = null; }
      if (video) { video.srcObject = null; video.hidden = true; }
      if (photo) { photo.hidden = true; }
      if (arreter) { arreter.hidden = true; }
      if (activer) { activer.hidden = false; }
    }

    if (!activer || !video) { return; }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      activer.disabled = true;
      afficher(message, "Caméra indisponible dans ce navigateur : choisissez un fichier ou glissez-le ici.", false);
      return;
    }
    activer.addEventListener("click", function () {
      afficher(message, "Ouverture de la caméra…", false);
      navigator.mediaDevices.getUserMedia({
        audio: false,
        video: { facingMode: { ideal: "environment" }, width: { ideal: 3840 }, height: { ideal: 2160 } }
      }).then(function (s) {
        flux = s;
        video.srcObject = s;
        video.hidden = false;
        photo.hidden = false;
        arreter.hidden = false;
        activer.hidden = true;
        return video.play();
      }).then(function () {
        afficher(message, "Cadrez l'ordonnance, puis « Prendre la photo ».", false);
      }).catch(function (erreur) {
        couper();
        var refus = erreur && (erreur.name === "NotAllowedError" || erreur.name === "SecurityError");
        afficher(message, refus
          ? "Accès à la caméra refusé : autorisez-la dans le navigateur, ou choisissez un fichier."
          : "Aucune caméra disponible : choisissez un fichier ou glissez-le ici.", true);
      });
    });
    photo.addEventListener("click", function () {
      if (!video.videoWidth) { afficher(message, "La caméra n'est pas encore prête.", true); return; }
      var toile = document.createElement("canvas");
      toile.width = video.videoWidth;
      toile.height = video.videoHeight;
      toile.getContext("2d").drawImage(video, 0, 0);
      toile.toBlob(function (blob) {
        if (!blob) { afficher(message, "La photo n'a pas pu être prise.", true); return; }
        couper();
        definir(new File([blob], "photo-ordonnance.jpg", { type: "image/jpeg" }));
        afficher(message, "Photo prise : vérifiez-la, puis enregistrez l'ordonnance.", false);
      }, "image/jpeg", 0.92);
    });
    arreter.addEventListener("click", couper);
    window.addEventListener("pagehide", couper);
  }

  document.querySelectorAll("[data-capture]").forEach(brancherCapture);

  /* --- Redressement pour Soins 2000 : quarts de tour et recadrage au doigt ----------- */
  // DÉCISION PROVISOIRE : image exportée en JPEG qualité 0,92, pleine résolution.
  var AFFICHAGE_MAX = 1600; // côté maximal de l'image affichée dans le canvas (px)

  function brancherRedressement(bloc) {
    var toile = bloc.querySelector("[data-toile]");
    var message = bloc.querySelector("[data-redressement-message]");
    var boutonRecadrer = bloc.querySelector("[data-recadrer]");
    var boutonAppliquer = bloc.querySelector("[data-appliquer]");
    var boutonEnregistrer = bloc.querySelector("[data-enregistrer-export]");
    var ctx = toile.getContext("2d");
    var image = new Image();
    var rotation = 0;        // quarts de tour, 0 à 3
    var recadrage = null;    // rectangle retenu, en pixels de l'image tournée
    var selection = null;    // rectangle en cours, en pixels du canvas affiché
    var depart = null;
    var modeRecadrage = false;
    var echelle = 1;

    function tournee() {
      var l = image.naturalWidth, h = image.naturalHeight;
      var c = document.createElement("canvas");
      c.width = rotation % 2 ? h : l;
      c.height = rotation % 2 ? l : h;
      var x = c.getContext("2d");
      x.translate(c.width / 2, c.height / 2);
      x.rotate(rotation * Math.PI / 2);
      x.drawImage(image, -l / 2, -h / 2);
      return c;
    }

    function zone(source) {
      return recadrage || { x: 0, y: 0, l: source.width, h: source.height };
    }

    function dessiner() {
      if (!image.naturalWidth) { return; }
      var source = tournee();
      var r = zone(source);
      echelle = Math.min(1, AFFICHAGE_MAX / Math.max(r.l, r.h));
      toile.width = Math.max(1, Math.round(r.l * echelle));
      toile.height = Math.max(1, Math.round(r.h * echelle));
      ctx.drawImage(source, r.x, r.y, r.l, r.h, 0, 0, toile.width, toile.height);
      if (selection && selection.l > 0 && selection.h > 0) {
        ctx.save();
        ctx.fillStyle = "rgba(0, 0, 0, 0.45)";
        ctx.fillRect(0, 0, toile.width, selection.y);
        ctx.fillRect(0, selection.y + selection.h, toile.width, toile.height - selection.y - selection.h);
        ctx.fillRect(0, selection.y, selection.x, selection.h);
        ctx.fillRect(selection.x + selection.l, selection.y, toile.width - selection.x - selection.l, selection.h);
        ctx.strokeStyle = "#1f5fa8";
        ctx.lineWidth = Math.max(2, 4 / Math.max(echelle, 0.25));
        ctx.setLineDash([12, 8]);
        ctx.strokeRect(selection.x, selection.y, selection.l, selection.h);
        ctx.restore();
      }
    }

    function point(evt) {
      var cadre = toile.getBoundingClientRect();
      var x = (evt.clientX - cadre.left) * toile.width / cadre.width;
      var y = (evt.clientY - cadre.top) * toile.height / cadre.height;
      return { x: Math.min(Math.max(0, x), toile.width), y: Math.min(Math.max(0, y), toile.height) };
    }

    function finirRecadrage() {
      modeRecadrage = false;
      selection = null;
      depart = null;
      toile.classList.remove("recadrage");
      boutonRecadrer.setAttribute("aria-pressed", "false");
      boutonAppliquer.hidden = true;
    }

    image.addEventListener("load", function () { dessiner(); afficher(message, "", false); });
    image.addEventListener("error", function () {
      afficher(message, "Image impossible à charger (fichier altéré ou session verrouillée).", true);
      boutonEnregistrer.disabled = true;
    });
    afficher(message, "Chargement de l'image…", false);
    image.src = bloc.getAttribute("data-src");

    bloc.querySelectorAll("[data-tourner]").forEach(function (bouton) {
      bouton.addEventListener("click", function () {
        rotation = (rotation + parseInt(bouton.getAttribute("data-tourner"), 10) + 4) % 4;
        if (recadrage) { afficher(message, "Recadrage annulé par la rotation : recadrez de nouveau si besoin.", false); }
        recadrage = null;
        finirRecadrage();
        dessiner();
      });
    });
    bloc.querySelector("[data-reinitialiser]").addEventListener("click", function () {
      rotation = 0; recadrage = null; finirRecadrage(); dessiner();
      afficher(message, "Image d'origine.", false);
    });
    boutonRecadrer.addEventListener("click", function () {
      if (modeRecadrage) { finirRecadrage(); dessiner(); return; }
      modeRecadrage = true;
      toile.classList.add("recadrage");
      boutonRecadrer.setAttribute("aria-pressed", "true");
      afficher(message, "Tracez au doigt le cadre à garder, puis « Appliquer le recadrage ».", false);
    });
    toile.addEventListener("pointerdown", function (evt) {
      if (!modeRecadrage) { return; }
      evt.preventDefault();
      toile.setPointerCapture(evt.pointerId);
      depart = point(evt);
      selection = { x: depart.x, y: depart.y, l: 0, h: 0 };
    });
    toile.addEventListener("pointermove", function (evt) {
      if (!modeRecadrage || !depart) { return; }
      var p = point(evt);
      selection = {
        x: Math.min(depart.x, p.x), y: Math.min(depart.y, p.y),
        l: Math.abs(p.x - depart.x), h: Math.abs(p.y - depart.y)
      };
      dessiner();
    });
    toile.addEventListener("pointerup", function () {
      if (!modeRecadrage || !depart) { return; }
      depart = null;
      boutonAppliquer.hidden = !(selection && selection.l > 20 && selection.h > 20);
    });
    boutonAppliquer.addEventListener("click", function () {
      if (!selection) { return; }
      var base = recadrage || { x: 0, y: 0 };
      recadrage = {
        x: Math.round(base.x + selection.x / echelle), y: Math.round(base.y + selection.y / echelle),
        l: Math.max(1, Math.round(selection.l / echelle)), h: Math.max(1, Math.round(selection.h / echelle))
      };
      finirRecadrage();
      dessiner();
      afficher(message, "Recadrage appliqué.", false);
    });

    boutonEnregistrer.addEventListener("click", function () {
      if (!image.naturalWidth) { return; }
      var source = tournee();
      var r = zone(source);
      var sortie = document.createElement("canvas");
      sortie.width = r.l;
      sortie.height = r.h;
      sortie.getContext("2d").drawImage(source, r.x, r.y, r.l, r.h, 0, 0, r.l, r.h);
      boutonEnregistrer.disabled = true;
      afficher(message, "Enregistrement…", false);
      sortie.toBlob(function (blob) {
        if (!blob) { boutonEnregistrer.disabled = false; afficher(message, "Image impossible à produire.", true); return; }
        var donnees = new FormData();
        donnees.append("image", blob, "ordonnance-soins2000.jpg");
        window.fetch(bloc.getAttribute("data-url-export"), {
          method: "POST", body: donnees, credentials: "same-origin",
          headers: { "X-CSRFToken": jetonCsrf(bloc), "X-Requested-With": "fetch" }
        }).then(function (reponse) {
          return reponse.json().then(function (json) { return { ok: reponse.ok, json: json }; },
            function () { return { ok: false, json: { erreur: "Réponse inattendue : la session est peut-être verrouillée. Rechargez la page." } }; });
        }).then(function (resultat) {
          if (resultat.ok) {
            window.location.hash = "export";
            window.location.reload();
          } else {
            boutonEnregistrer.disabled = false;
            afficher(message, resultat.json.erreur || "Enregistrement refusé.", true);
          }
        }).catch(function () {
          boutonEnregistrer.disabled = false;
          afficher(message, "Application injoignable : rien n'a été enregistré.", true);
        });
      }, "image/jpeg", 0.92);
    });
  }

  document.querySelectorAll("[data-redressement]").forEach(brancherRedressement);

  /* --- Copier dans le presse-papiers ------------------------------------------------- */
  document.addEventListener("click", function (evt) {
    var bouton = evt.target.closest ? evt.target.closest("[data-copier]") : null;
    if (!bouton) { return; }
    var cible = document.querySelector(bouton.getAttribute("data-copier"));
    if (!cible) { return; }
    var texte = "value" in cible && cible.tagName !== "PRE" && cible.tagName !== "DD" ? cible.value : cible.textContent;
    var libelle = bouton.textContent;
    function confirmer(ok) {
      bouton.textContent = ok ? "Copié ✓" : "Copie impossible : sélectionnez le texte";
      window.setTimeout(function () { bouton.textContent = libelle; }, 2500);
    }
    function repli() {
      var zone = document.createElement("textarea");
      zone.value = texte;
      zone.setAttribute("readonly", "");
      zone.style.position = "fixed";
      zone.style.opacity = "0";
      document.body.appendChild(zone);
      zone.select();
      var ok = false;
      try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
      document.body.removeChild(zone);
      confirmer(ok);
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(texte).then(function () { confirmer(true); }, repli);
    } else {
      repli();
    }
  });

  /* --- Fiche d'appel : une adresse saisie peut préparer l'envoi (à confirmer) -------- */
  document.addEventListener("htmx:afterRequest", function (evt) {
    var source = evt.detail && evt.detail.elt;
    if (!source || !source.closest || !source.closest("#fiche-appel")) { return; }
    var zone = document.getElementById("zone-envoi");
    if (!zone || !window.htmx) { return; }
    window.htmx.ajax("GET", zone.getAttribute("data-url"), { target: "#zone-envoi", swap: "outerHTML" });
  });
})();
