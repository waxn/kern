// The browser tab's icon: Kern's own everywhere except Mail, where it becomes an envelope,
// with an accent dot when there is new mail. setMailFavicon(null) puts Kern's icon back.
let original = null;

function svg(dot) {
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="8" fill="#131315"/>`
    + `<g fill="none" stroke="#e7e5e0" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">`
    + `<rect x="5" y="9" width="22" height="15" rx="3"/><path d="m6 11 10 7.5L26 11"/></g>`
    + (dot ? `<circle cx="24.5" cy="8" r="5.2" fill="#e2a85a" stroke="#131315" stroke-width="1.8"/>` : '')
    + `</svg>`;
}

/** true: mail icon with the new-mail dot; false: mail icon; null: restore Kern's icon. */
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
