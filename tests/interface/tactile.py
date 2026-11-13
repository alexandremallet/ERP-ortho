"""Mesures d'accessibilité tactile réutilisables (brief §3 : chaque écran au doigt).

- ``cibles_trop_petites(page)`` : cibles interactives VISIBLES de moins de 44 × 44 px
  (boutons, liens hors texte courant, champs, interrupteurs, boutons de choix ; une case
  ou un bouton radio se mesure par son libellé englobant). Liens au fil d'un texte
  courant (paragraphe, aide, cellule de tableau, message) : exception admise.
- ``defilement_horizontal(page)`` : largeur qui dépasse la fenêtre (0 si aucune).
- ``champs_sans_libelle(page)`` : champs de formulaire visibles sans libellé associé
  (``<label for>``, libellé englobant, ``aria-label`` ou ``aria-labelledby``).

Ces fonctions ne supposent rien de l'habillage : elles se relancent telles quelles après
un changement de thème ou de mise en page.
"""
from __future__ import annotations

TAILLE_MIN = 44

_MESURE = """(taille) => {
  const sortie = [];
  const visibles = (e) => {
    const s = getComputedStyle(e);
    if (s.visibility === 'hidden' || s.display === 'none') return false;
    const r = e.getBoundingClientRect();
    return r.width > 0 || r.height > 0;
  };
  const decrire = (e, r) => {
    const texte = (e.innerText || e.value || e.getAttribute('aria-label') || e.name || '')
      .trim().replace(/\\s+/g, ' ').slice(0, 40);
    const classes = typeof e.className === 'string' && e.className.trim()
      ? '.' + e.className.trim().split(/\\s+/).join('.') : '';
    return `${e.tagName.toLowerCase()}${e.id ? '#' + e.id : ''}${classes} « ${texte} » `
      + `${Math.round(r.width)}×${Math.round(r.height)}`;
  };
  const selecteur = 'a[href], button, summary, select, textarea, '
    + 'input:not([type=hidden])';
  for (const e of document.querySelectorAll(selecteur)) {
    let cible = e;
    if (e.type === 'checkbox' || e.type === 'radio') {
      const libelle = e.closest('label')
        || (e.id && document.querySelector(`label[for="${e.id}"]`));
      if (libelle) cible = libelle;
    } else if (e.type === 'file') {
      const libelle = e.id && document.querySelector(`label[for="${e.id}"]`);
      if (libelle) cible = libelle;
    }
    if (!visibles(cible)) continue;
    if (e.tagName === 'A' && getComputedStyle(e).display === 'inline'
        && e.closest('p, li, td, dd, .aide, .message, .avertissement')
        && !e.classList.contains('bouton')) continue;
    const r = cible.getBoundingClientRect();
    if (r.width < taille || r.height < taille) sortie.push(decrire(e, r));
  }
  return Array.from(new Set(sortie));
}"""

_SANS_LIBELLE = """() => {
  const sortie = [];
  for (const e of document.querySelectorAll(
      'input:not([type=hidden]):not([type=submit]):not([type=button]), select, textarea')) {
    const s = getComputedStyle(e);
    if (e.type !== 'file' && e.type !== 'checkbox' && e.type !== 'radio'
        && (s.display === 'none' || s.visibility === 'hidden')) continue;
    const etiquette = (e.id && document.querySelector(`label[for="${e.id}"]`))
      || e.closest('label') || e.getAttribute('aria-label')
      || e.getAttribute('aria-labelledby') || e.closest('fieldset[aria-label], [role=radiogroup][aria-label], [role=group][aria-label]');
    if (!etiquette) sortie.push(`${e.tagName.toLowerCase()}[name=${e.name}]${e.id ? '#' + e.id : ''}`);
  }
  return sortie;
}"""


def cibles_trop_petites(page, taille: int = TAILLE_MIN) -> list[str]:
    return page.evaluate(_MESURE, taille)


def defilement_horizontal(page) -> int:
    return page.evaluate(
        "() => Math.max(0, document.documentElement.scrollWidth - window.innerWidth)")


def champs_sans_libelle(page) -> list[str]:
    return page.evaluate(_SANS_LIBELLE)
