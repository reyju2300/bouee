/* Traduction de l'interface, côté navigateur.
 *
 * Le code des pages reste écrit en français : c'est la langue de référence, et
 * elle sert de clé. Ce fichier remplace les textes visibles par leur traduction
 * au chargement, puis à chaque nœud ajouté par le JavaScript des pages.
 *
 * Pourquoi pas un balisage `data-i18n` partout ? Parce que la moitié des textes
 * est construite à la volée (`el.textContent = 'Charger plus'`), et qu'un
 * observateur couvre les deux cas sans réécrire trois mille lignes.
 */
(function () {
  const COOKIE = 'bouee_langue';
  const LANGUE_PAGE = (document.documentElement.lang || 'fr').slice(0, 2);

  let langue = LANGUE_PAGE;
  let dico = null;
  // Le texte français d'origine, par nœud et par attribut. Sans lui, changer de
  // langue ne retraduisait rien : on ne savait plus si « Nachricht » venait de
  // « Message » ou devait redevenir « Messaggio ». Un WeakSet ne suffisait pas.
  const origineTexte = new WeakMap();
  const origineAttr = new WeakMap();

  function lireCookie(nom) {
    const m = document.cookie.match(new RegExp('(?:^|; )' + nom + '=([^;]*)'));
    return m ? decodeURIComponent(m[1]) : null;
  }

  /* Traduit un texte en préservant les espaces de bord : beaucoup de libellés
   * sont concaténés avec un nombre, et perdre l'espace collerait « 2Fall ». */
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

  /* Traduit un gabarit : « Étiquette utilisée par {n} éléments ». */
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
    let base = origineTexte.get(noeud);
    if (base === undefined) {
      base = noeud.nodeValue;
      if (!base || !base.trim()) return;
      origineTexte.set(noeud, base);
    }
    const apres = traduire(base);
    if (apres !== noeud.nodeValue) noeud.nodeValue = apres;
  }

  function traiterElement(el) {
    if (!el.getAttribute) return;
    let memo = origineAttr.get(el);
    for (const attr of ['placeholder', 'title', 'aria-label']) {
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
      racine.querySelectorAll('[placeholder],[title],[aria-label]')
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
    try {
      const r = await fetch('/i18n/' + encodeURIComponent(code) + '.json',
                            {cache: 'no-store'});
      if (!r.ok) throw new Error('HTTP ' + r.status);
      dico = await r.json();
      langue = code;
      document.documentElement.lang = code;
    } catch (e) {
      // Une langue indisponible laisse la page en français : mieux qu'une page
      // vide, et le trou se voit à l'œil.
      console.warn('i18n : dictionnaire indisponible pour', code, e.message);
    }
  }

  function memoriserCookie(code) {
    document.cookie = COOKIE + '=' + encodeURIComponent(code) +
      '; path=/; max-age=34560000; samesite=lax';
  }

  window.i18n = {
    get langue() { return langue; },
    T,
    async choisir(code) {
      await charger(code);
      memoriserCookie(code);
      parcourir(document.body);
      observer();
    },
    async demarrer() {
      const code = lireCookie(COOKIE) || LANGUE_PAGE;
      await charger(code);
      parcourir(document.body);
      observer();
      // Le serveur reste la source de vérité : une préférence enregistrée depuis
      // un autre poste corrige un cookie absent ou périmé. Une requête, une fois.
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
        // Le serveur est peut-être momentanément absent : la page continuera en
        // français plutôt que de rester vide.
      }
    },
  };

  // Démarrage immédiat : évite un écran en français qui basculerait après le
  // premier appel réseau de la page.
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => window.i18n.demarrer());
  } else {
    window.i18n.demarrer();
  }
})();
