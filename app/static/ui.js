// Helpers shared by the Bouée pages.
//
// They used to live in three copies — index, config, messages — and two had already
// diverged: `api()` returned sometimes "500", sometimes "erreur 500", and `dire()`
// did not share the same signature across pages (with or without the target area).
// One copy, one behaviour, one place to fix.

async function api(path, opts) {
  const r = await fetch(path, Object.assign({headers: {'Content-Type': 'application/json'}}, opts));
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(j.error || ('erreur ' + r.status)), {status: r.status});
  return j;
}

// DOM element in one line. `texte` stays an alias in index.html, where the name
// is used about fifty times.
function el(tag, cls, txt) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (txt !== undefined) e.textContent = txt;
  return e;
}

// Status message. `zone` is an element or a selector: pages that have
// only one message area pass '#message', those that have several pass
// the element. The messages.html signature wins — the other was a
// divergence, not a choice.
function dire(zone, txt, ok = true) {
  const z = typeof zone === 'string' ? document.querySelector(zone) : zone;
  if (!z) return;
  z.textContent = txt;
  z.className = 'message ' + (ok ? 'ok' : 'err');
}

// ---------------------------------------------------------------- photos
// One pending photo, three entry points: the file picker, a paste and a drop.
// The resize lives here because three screens attach photos — the thread, the
// user's new-case form and the support page — and three copies would drift.
const MAX_PHOTO = 4 * 1024 * 1024;

function chargerImage(f) {
  return new Promise((ok, ko) => {
    const u = URL.createObjectURL(f);
    const i = new Image();
    i.onload = () => ok(i);
    i.onerror = () => { URL.revokeObjectURL(u); ko(new Error(T('Le fichier n’est pas une image'))); };
    i.src = u;
  });
}

async function reduire(f) {
  const img = await chargerImage(f);
  const long = Math.max(img.naturalWidth, img.naturalHeight);
  const k = long > 1600 ? 1600 / long : 1;          // never enlarged
  const c = document.createElement('canvas');
  c.width = Math.max(1, Math.round(img.naturalWidth * k));
  c.height = Math.max(1, Math.round(img.naturalHeight * k));
  c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
  const blob = await new Promise((ok) => c.toBlob(ok, 'image/jpeg', 0.82));
  if (!blob) throw new Error(T('Le fichier n’est pas une image'));
  return blob;
}

// Binds one photo control: `bouton` opens `champ`, `apercu`/`img` show the
// pending photo, `retirer` drops it. Returns what the pages need: put a file in,
// empty it, read the pending blob.
function pieceUi(bouton, champ, apercu, img, retirer) {
  let piece = null;
  function oter() {
    if (piece) URL.revokeObjectURL(piece.url);
    piece = null;
    apercu.style.display = 'none';
    img.removeAttribute('src');
  }
  async function prendre(f) {
    if (!/^image\//.test(f.type)) throw new Error(T('Le fichier n’est pas une image'));
    const blob = await reduire(f);
    if (blob.size > MAX_PHOTO) throw new Error(T('Photo trop lourde (4 Mo maximum)'));
    oter();
    piece = {blob, url: URL.createObjectURL(blob)};
    img.src = piece.url;
    apercu.style.display = 'flex';
  }
  bouton.onclick = () => champ.click();
  champ.addEventListener('change', async (e) => {
    const f = e.target.files && e.target.files[0];
    e.target.value = '';          // same file twice in a row must still register
    if (!f) return;
    try { await prendre(f); } catch (err) { alert(err.message); }
  });
  retirer.onclick = oter;
  return {prendre, oter, courant: () => piece};
}

// A file copied from a file manager puts no bytes in the clipboard, only a path.
// Typing that path into a support thread helps nobody, so it is refused — but
// only a single line that looks like a local image path, never ordinary text.
const CHEMIN_IMAGE = /^(?:\/|[A-Za-z]:\\|file:\/\/|\\\\)[^\n]*\.(?:jpe?g|png|webp|gif|bmp|heic)$/i;

function imageDuPressePapiers(d) {
  if (!d) return null;
  for (const f of d.files || []) if (/^image\//.test(f.type)) return f;
  for (const i of d.items || [])
    if (i.kind === 'file' && /^image\//.test(i.type)) return i.getAsFile();
  return null;
}

function cheminColle(d) {
  const t = ((d && d.getData('text/plain')) || '').trim();
  return (t && t.indexOf('\n') < 0 && CHEMIN_IMAGE.test(t)) ? t : '';
}

// ---------------------------------------------------------------- entête
// One header for the three pages. It was written three times and had already
// drifted: two links on one page, a back link on the others, the name only on
// the list. One place, one behaviour — the styles it needs come with it so the
// pages do not each carry half of them.
const LOGO_SVG = '<svg class="logo" viewBox="0 0 512 512" width="24" height="24" aria-hidden="true">'
  + '<circle cx="256" cy="256" r="196" fill="none" stroke="#f59e0b" stroke-width="96"/>'
  + '<circle cx="256" cy="256" r="196" fill="none" stroke="#a15c05" stroke-width="96"'
  + ' stroke-dasharray="8 60" opacity="0.55"/>'
  + '<g fill="#eef4fa"><rect x="208" y="12" width="96" height="96" rx="10"/>'
  + '<rect x="208" y="404" width="96" height="96" rx="10"/>'
  + '<rect x="12" y="208" width="96" height="96" rx="10"/>'
  + '<rect x="404" y="208" width="96" height="96" rx="10"/></g></svg>';

// The two header icons are SVG, not emoji: a headless browser has no emoji font
// and drew them as empty squares — the same reason the paperclip became an SVG.
const ICONE_ENV = '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="m22 6-10 7L2 6"/></svg>';
const ICONE_GLOBE = '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M2 12h20"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>';

const CSS_ENTETE = `
/* The header owns its geometry: pages carry their own button{...} rules (the
   support page sets margin-top:1rem for its form) and they must not reach the
   buttons up here — that pushed #home and + Nouveau sujet 16px down there. */
header button,header a{margin:0}
/* The page name sits at the centre of the band, out of the flex flow: inside
   it, its width pushed every button that follows (measured 2026-11-29: up to
   141px between / and /config, 15px between /config and /messages). Absolute
   and not simply centred in the row, otherwise a longer title would push them
   again. */
header{position:relative}
header #titre-page{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);
  font-size:1rem;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
  /* The width it may use is what the buttons leave on each side, not a
     percentage: at 800px a 38% title ran over the icons (measured 29/11:
     "M Set⚙ings"). max(0px, ...) makes it vanish when nothing is left. */
  max-width:max(0px, calc(50% - 420px));pointer-events:none}

  header .home{display:flex;align-items:center;gap:.55rem;color:inherit;text-decoration:none;
    background:transparent;border:0;padding:.15rem .3rem;margin:-.15rem -.3rem;
    border-radius:.5rem;cursor:pointer;font:inherit}
  header .home:hover{background:#ffffff10}
  header .lien{background:transparent;border:1px solid var(--line);color:var(--muted);
    border-radius:.4rem;padding:.3rem .5rem;cursor:pointer;font-size:.95rem;text-decoration:none;
    line-height:1;display:inline-flex;align-items:center}
  header .lien:hover{color:var(--text);border-color:var(--muted)}
  header .lien[aria-current]{color:var(--text);border-color:var(--muted)}
  header .who{margin-left:auto;color:var(--muted);font-size:.78rem}
  .panneau-langue{position:fixed;z-index:50;background:var(--card,#161b22);border:1px solid var(--line);
    border-radius:.5rem;padding:.25rem;display:flex;flex-direction:column;min-width:150px;
    box-shadow:0 8px 24px #0008}
  .panneau-langue button{background:transparent;border:0;color:var(--text);text-align:left;
    padding:.45rem .6rem;border-radius:.35rem;cursor:pointer;font:inherit;font-size:.85rem}
  .panneau-langue button:hover{background:#ffffff12}
  .panneau-langue button[aria-current=true]{color:var(--blue,#3b82f6);font-weight:600}
  @media (max-width:700px){ header .who{display:none} header h1{font-size:.9rem}
    header #titre-page{display:none} }
`;

const NOMS_LANGUES = {fr: 'Français', de: 'Deutsch', it: 'Italiano', en: 'English'};

function fermerPanneauLangue() {
  const p = document.querySelector('.panneau-langue');
  if (p) p.remove();
}

// The language choice is stored server-side (it also drives the e-mails) and
// mirrored in a cookie by `i18n.js`. The button stays hidden while the instance
// offers a single language.
function monterLangue(btn) {
  btn.addEventListener('click', (e) => {
    e.stopPropagation();
    if (document.querySelector('.panneau-langue')) { fermerPanneauLangue(); return; }
    const panneau = document.createElement('div');
    panneau.className = 'panneau-langue';
    const r = btn.getBoundingClientRect();
    panneau.style.top = (r.bottom + 6) + 'px';
    panneau.style.left = Math.max(8, Math.min(r.left, innerWidth - 168)) + 'px';
    for (const code of ((window.i18n && window.i18n.langues) || [])) {
      const b = document.createElement('button');
      b.textContent = NOMS_LANGUES[code] || code;
      if (window.i18n && code === window.i18n.langue) b.setAttribute('aria-current', 'true');
      b.onclick = async () => {
        fermerPanneauLangue();
        try {
          await fetch('/api/preferences', {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({langue: code}),
          });
        } catch (err) { /* the cookie is enough for this visit */ }
        if (window.i18n) await window.i18n.choisir(code);
      };
      panneau.append(b);
    }
    document.body.append(panneau);
  });
  document.addEventListener('click', fermerPanneauLangue);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') fermerPanneauLangue(); });
}

// `o.page` is 'conv', 'messages' or 'config'; `o.titre` is the page name shown
// after the logo; `o.accueil` replaces the plain link back to the list.
/* Warning against pasting a password or a key in clear. One implementation for
 * the thread, the creation screen and the support reply: three copies had
 * already diverged once (the `api()` helper). No emoji: an emoji needs the font
 * to have it, and the paperclip came out as an empty square — the padlock is
 * drawn.
 *
 * It sits above the field rather than inside it: a placeholder disappears at
 * the first keystroke, which is exactly when someone pastes a secret. */
const ICONE_CADENAS = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" '
  + 'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" '
  + 'aria-hidden="true"><rect x="4" y="10" width="16" height="10" rx="2"/>'
  + '<path d="M8 10V7a4 4 0 0 1 8 0v3"/></svg>';

const CSS_AVERT = `
.avert-secret{display:flex;align-items:center;gap:.4rem;color:var(--amber,#d29922);
  font-size:.78rem;line-height:1.25;padding:.1rem 0 .35rem}
.avert-secret svg{flex:0 0 auto;opacity:.9}
.avert-secret[data-pleine-largeur]{flex:0 0 100%}
`;

function avertissementSecret(pleineLargeur) {
  if (!document.getElementById('css-avert')) {
    const st = document.createElement('style');
    st.id = 'css-avert';
    st.textContent = CSS_AVERT;
    document.head.append(st);
  }
  const d = document.createElement('div');
  d.className = 'avert-secret';
  if (pleineLargeur) d.setAttribute('data-pleine-largeur', '');
  d.innerHTML = ICONE_CADENAS + '<span></span>';
  // The text goes in as a French text node: i18n.js translates it like any
  // other label, and the node keeps its French origin for a language switch.
  d.lastChild.textContent =
    "N'écrivez jamais de mot de passe ni de clé d'accès ici : le message resterait lisible en clair.";
  return d;
}

function entete(o) {
  const h = document.querySelector('header');
  if (!h) return;
  if (!document.getElementById('css-entete')) {
    const st = document.createElement('style');
    st.id = 'css-entete';
    st.textContent = CSS_ENTETE;
    document.head.append(st);
  }
  h.innerHTML = '<button id="home" class="home">' + LOGO_SVG + '<h1></h1></button>'
    + '<button id="nouveau" class="primary" style="padding:.35rem .7rem;font-size:.8rem">+ Nouveau sujet</button>'
    + '<a id="messages" class="lien" href="/messages" title="Messages du S.A.V." aria-label="Messages">' + ICONE_ENV + '</a>'
    + '<a id="config" class="lien" href="/config" title="Paramètres du S.A.V." aria-label="Paramètres">⚙</a>'
    + '<button id="langue" class="lien" style="display:none" title="Langue" aria-label="Langue">'
    + '<span class="globe" aria-hidden="true">' + ICONE_GLOBE + '</span></button>'
    // Mobile back button: kept in the shared header because the list binds it,
    // and left hidden on the other pages — the logo already goes home.
    + '<button id="retour" class="lien" style="display:none">← Conversations</button>'
    + '<span id="titre-page"></span>'
    + '<span class="who" id="qui"></span>';
  h.querySelector('h1').textContent = o.titre || 'Bouée';
  // The page name (Messages, Paramètres) is a translated label, not a title
  // assembled with the application name: in the old header it was part of the
  // h1, so it could not be translated nor centred.
  if (o.pageTitre) h.querySelector('#titre-page').textContent = o.pageTitre;

  // On the list page the return handler is bound by index.html itself (it also
  // clears the mobile view); elsewhere the logo goes back to the list, plainly.
  if (o.page !== 'conv') h.querySelector('#home').onclick = () => { location.href = '/'; };

  // The page you are on is marked, and the buttons that would lead nowhere are
  // neutralised: an active ✉ on /messages is a link to itself.
  const ici = h.querySelector('#' + (o.page === 'config' ? 'config' : 'messages'));
  if (o.page && o.page !== 'conv') {
    ici.setAttribute('aria-current', 'page');
    ici.addEventListener('click', (e) => e.preventDefault());
  }

  const nouveau = h.querySelector('#nouveau');
  if (o.page !== 'conv') nouveau.addEventListener('click', () => { location.href = '/?nouveau=1'; });

  const langue = h.querySelector('#langue');
  monterLangue(langue);

  // The name and the language list both come from the same call; one fetch for
  // the three pages instead of a copy on each.
  fetch('/api/me', {cache: 'no-store'}).then((r) => r.ok ? r.json() : null).then((me) => {
    if (!me) return;
    if (me.titre) h.querySelector('h1').textContent = me.titre;
    if (typeof me.user === 'string' || me.name) {
      h.querySelector('#qui').textContent =
        (me.name || me.user) + (me.agent ? ' · S.A.V.' : '');
    }
    if (Array.isArray(me.langues) && me.langues.length > 1) langue.style.display = '';
  }).catch(() => {});
}
