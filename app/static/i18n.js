/* UI translation, browser side.
 *
 * The page code stays written in French: that is the reference language, and
 * it serves as the key. This file replaces the visible texts with their
 * translation on load, then on every node added by the page JavaScript.
 *
 * Why not `data-i18n` markup everywhere? Because half of the texts are built
 * on the fly (`el.textContent = 'Charger plus'`), and an observer covers both
 * cases without rewriting three thousand lines.
 */
(function () {
  const COOKIE = 'bouee_langue';
  const LANGUE_PAGE = (document.documentElement.lang || 'fr').slice(0, 2);

  let langue = LANGUE_PAGE;
  let dico = null;
  // The original French text, per node and per attribute. Without it, changing
  // language re-translated nothing: you no longer knew whether "Nachricht" came from
  // "Message" or should become "Messaggio" again. A WeakSet was not enough.
  const origineTexte = new WeakMap();
  const origineAttr = new WeakMap();

  function lireCookie(nom) {
    const m = document.cookie.match(new RegExp('(?:^|; )' + nom + '=([^;]*)'));
    return m ? decodeURIComponent(m[1]) : null;
  }

  /* Translate a text while preserving the edge spaces: many labels
   * are concatenated with a number, and losing the space would glue "2Fall". */
  function traduire(texte) {
    if (!dico) return texte;
    const coeur = texte.trim();
    if (!coeur) return texte;
    const trad = dico[coeur];
    if (trad === undefined || trad === coeur) return texte;
    const avant = texte.match(/^\s*/)[0];
    const apres = texte.match(/\s*$/)[0];
    return avant + trad + apres;
  }

  /* Translate a template: "Label used by {n} items". */
  function T(gabarit, vars) {
    let texte = traduire(gabarit);
    if (vars) {
      for (const cle in vars) {
        texte = texte.split('{' + cle + '}').join(vars[cle]);
      }
    }
    return texte;
  }

  function traiterTexte(noeud) {
    // Garde-fou : l'observateur se déclenche aussi sur NOS écritures. Sans ce
    // test, une écriture de traduction pouvait être vue comme un nouveau texte
    // d'origine et le libellé repartait de sa forme traduite — d'où des textes
    // à moitié traduits au moment d'un changement de langue (« Close l'issue »),
    // mesuré le 2026-11-27 sur le bouton de clôture, que le code pose lui-même.
    if (noeud.__boueeEcrit !== undefined && noeud.nodeValue === noeud.__boueeEcrit
        && noeud.__boueeLangue === langue) return;
    let base = origineTexte.get(noeud);
    if (base === undefined) {
      base = noeud.nodeValue;
      if (!base || !base.trim()) return;
      origineTexte.set(noeud, base);
    }
    const apres = traduire(base);
    if (apres !== noeud.nodeValue) noeud.nodeValue = apres;
    noeud.__boueeEcrit = noeud.nodeValue;
    noeud.__boueeLangue = langue;
  }

  function traiterElement(el) {
    if (!el.getAttribute) return;
    let memo = origineAttr.get(el);
    // `alt` belongs here: a photo's alternative text is read in the language
    // of the page, and only the attribute list was missing.
    for (const attr of ['placeholder', 'title', 'aria-label', 'alt']) {
      const v = el.getAttribute(attr);
      if (!v || !v.trim()) continue;
      if (!memo) { memo = {}; origineAttr.set(el, memo); }
      if (memo[attr] === undefined) memo[attr] = v;
      const t = traduire(memo[attr]);
      if (t !== el.getAttribute(attr)) el.setAttribute(attr, t);
    }
  }

  function parcourir(racine) {
    if (!racine) return;
    if (racine.nodeType === 3) { traiterTexte(racine); return; }
    if (racine.nodeType !== 1 && racine.nodeType !== 9 && racine.nodeType !== 11) return;
    if (racine.nodeType === 1) traiterElement(racine);
    const marcheur = document.createTreeWalker(racine, NodeFilter.SHOW_TEXT, null);
    let n;
    while ((n = marcheur.nextNode())) traiterTexte(n);
    if (racine.querySelectorAll) {
      racine.querySelectorAll('[placeholder],[title],[aria-label],[alt]')
        .forEach(traiterElement);
    }
  }

  let observateur = null;

  function observer() {
    if (observateur) observateur.disconnect();
    observateur = new MutationObserver((mutations) => {
      for (const m of mutations) {
        if (m.type === 'childList') {
          m.addedNodes.forEach(parcourir);
        } else if (m.type === 'characterData') {
          traiterTexte(m.target);
        }
      }
    });
    observateur.observe(document.body, {
      childList: true, subtree: true, characterData: true,
    });
  }

  async function charger(code) {
    if (!code || code === 'fr') { langue = 'fr'; dico = null; return; }
    // The page carries the dictionary in a blocking script served by the
    // application: nothing to fetch, so no text is ever painted in French and
    // then swapped. The fetch below stays as the fallback for a page served
    // without it (stale cache, another static host, embed widget out of date).
    const pre = window.__BOUEE_I18N;
    if (pre && pre.langue === code && pre.dico) {
      dico = pre.dico;
      langue = code;
      document.documentElement.lang = code;
      return;
    }
    try {
      const r = await fetch('/i18n/' + encodeURIComponent(code) + '.json',
                            {cache: 'force-cache'});
      if (!r.ok) throw new Error('HTTP ' + r.status);
      dico = await r.json();
      langue = code;
      document.documentElement.lang = code;
    } catch (e) {
      // An unavailable language leaves the page in French: better than an
      // empty page, and the gap is visible to the eye.
      console.warn('i18n : dictionnaire indisponible pour', code, e.message);
    }
  }

  function memoriserCookie(code) {
    document.cookie = COOKIE + '=' + encodeURIComponent(code) +
      '; path=/; max-age=34560000; samesite=lax';
  }

  // The <title> and the `lang` attribute are French in the markup: both are set
  // here, once the dictionary is loaded, from `data-titre` on <html>. Without
  // this, the browser tab and the screen-reader label stayed French in three
  // languages — the page body was translated, the tab was not.
  function appliquerTitre() {
    document.documentElement.lang = langue;
    const cle = document.documentElement.getAttribute('data-titre');
    if (cle) document.title = T(cle).trim();
  }

  window.i18n = {
    get langue() { return langue; },
    T,
    async choisir(code) {
      await charger(code);
      memoriserCookie(code);
      parcourir(document.body);
      appliquerTitre();
      observer();
    },
    async demarrer() {
      const code = lireCookie(COOKIE) || LANGUE_PAGE;
      await charger(code);
      parcourir(document.body);
      appliquerTitre();
      observer();
      // The server remains the source of truth: a preference saved from
      // another machine fixes a missing or stale cookie. One request, once.
      try {
        const r = await fetch('/api/me', {cache: 'no-store'});
        if (!r.ok) return;
        const me = await r.json();
        window.i18n.langues = me.langues || [];
        window.i18n.titre = me.titre || '';
        if (me.langue && me.langue !== langue) {
          await charger(me.langue);
          memoriserCookie(me.langue);
          parcourir(document.body);
          observer();
        }
      } catch (e) {
        // The server may be momentarily absent: the page will continue in
        // French rather than stay empty.
      }
    },
  };

  // Immediate start: avoids a French screen that would switch after the
  // first network call of the page.
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => window.i18n.demarrer());
  } else {
    window.i18n.demarrer();
  }
})();
