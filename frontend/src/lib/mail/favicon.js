// The browser tab's icon: Kern's own everywhere except Mail, where it becomes the Kern Mail app
// icon (the same drawing as Android's launcher, android/app/src/mail/res/drawable/ic_launcher_fg.xml),
// cropped so the envelope fills the tab. The amber node shows only when there is new mail.
// setMailFavicon(null) puts Kern's icon back.
let original = null;

// The launcher is drawn on a 108-unit canvas; this window is the envelope plus its node, edge to edge.
const VIEW = '27 23 59 59';

function svg(dot) {
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${VIEW}">`
    + `<rect x="27" y="23" width="59" height="59" rx="13" fill="#131315"/>`
    + `<path d="M37 39h34a6 6 0 0 1 6 6v22a6 6 0 0 1-6 6H37a6 6 0 0 1-6-6V45a6 6 0 0 1 6-6z" fill="#1E1E21" stroke="#E7E5E0" stroke-width="3.4"/>`
    + `<path d="M33.5 43.5 54 58l20.5-14.5" fill="none" stroke="#E7E5E0" stroke-opacity=".7" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>`
    + (dot
      // Larger than the launcher's node, so it still reads at 16px in a tab.
      ? `<circle cx="75" cy="36" r="10" fill="#E2A85A" stroke="#131315" stroke-width="3"/>`
      : '')
    + `</svg>`;
}

/** true: Mail's icon with the new-mail dot; false: Mail's icon; null: restore Kern's icon. */
export function setMailFavicon(state) {
  if (typeof document === 'undefined') return;
  let link = document.querySelector('link[rel="icon"]');
  if (!link) {
    link = document.createElement('link');
    link.rel = 'icon';
    document.head.appendChild(link);
  }
  if (original === null) original = { href: link.getAttribute('href') || '/favicon.svg', type: link.getAttribute('type') };
  if (state === null) {
    link.setAttribute('href', original.href);
    if (original.type) link.setAttribute('type', original.type); else link.removeAttribute('type');
    return;
  }
  link.setAttribute('type', 'image/svg+xml');
  link.setAttribute('href', 'data:image/svg+xml,' + encodeURIComponent(svg(state)));
}
