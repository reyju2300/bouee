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
