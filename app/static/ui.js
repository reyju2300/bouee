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
