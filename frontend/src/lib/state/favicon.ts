// The browser tab's icon: one per service (Search, Notes, Mail, Files, Calendar, Apps), so tabs of
// Kern's addresses tell apart at a glance. One family: a tile with a soft top-to-bottom gradient in the
// service's hue, and a solid white object on it (two tones of white for depth, details cut in the
// tile's own colour). Drawn on a 32 grid with solid shapes, so it still reads at 16px. The same
// drawing is each service's mark inside Kern (components/PartMark.svelte). Mail adds a dot for new mail.
import type { PartKey } from './parts.ts';

/** [top, bottom] of each tile's gradient; the bottom is the colour details are cut in. */
export const FAVICON_HUE: Record<PartKey, [string, string]> = {
	search: ['#e8659f', '#c03f7c'],
	notes: ['#eeb23a', '#c98a07'],
	mail: ['#f26452', '#d13a2f'],
	files: ['#33b088', '#1b8463'],
	calendar: ['#4a8cf0', '#2461c7'],
	apps: ['#9474f0', '#6646cc']
};

const W = '#fff';
const W2 = 'rgba(255,255,255,.62)'; // the second white, for what sits behind

function glyph(part: PartKey, ink: string, day: number): string {
	switch (part) {
		case 'search':
			// A thick lens with a glint, and a heavy handle.
			return `<circle cx="14.2" cy="14.2" r="7" fill="${W}" fill-opacity=".16"/>`
				+ `<circle cx="14.2" cy="14.2" r="7" fill="none" stroke="${W}" stroke-width="3.4"/>`
				+ `<path d="M19.6 19.6l5.4 5.4" stroke="${W}" stroke-width="4.4" stroke-linecap="round"/>`
				+ `<path d="M10.9 13.2a3.6 3.6 0 0 1 2.4-2.5" fill="none" stroke="${W}" stroke-width="1.7" stroke-linecap="round"/>`;
		case 'notes':
			// A page with its corner folded over, and lines of writing.
			return `<path d="M10 5.5h9.2l5.3 5.3v13.2a2.5 2.5 0 0 1-2.5 2.5H10A2.5 2.5 0 0 1 7.5 24V8A2.5 2.5 0 0 1 10 5.5z" fill="${W}"/>`
				+ `<path d="M19.2 5.5v3.8a1.5 1.5 0 0 0 1.5 1.5h3.8z" fill="${W2}"/>`
				+ `<path d="M11.2 15.2h9.6M11.2 18.9h9.6M11.2 22.6h5.6" stroke="${ink}" stroke-width="2" stroke-linecap="round"/>`;
		case 'mail':
			// An envelope, its flap cut in the tile's colour.
			return `<rect x="5.5" y="8.5" width="21" height="15.5" rx="2.6" fill="${W}"/>`
				+ `<path d="M6.8 10.2 16 17.3l9.2-7.1" fill="none" stroke="${ink}" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>`;
		case 'files':
			// A folder: the back with its tab, and the front sheet over it.
			return `<path d="M5.5 9.3A2.3 2.3 0 0 1 7.8 7h4.9a2 2 0 0 1 1.5.7l1.6 1.8h8.4a2.3 2.3 0 0 1 2.3 2.3V14H5.5z" fill="${W2}"/>`
				+ `<rect x="5.5" y="12" width="21" height="13" rx="2.3" fill="${W}"/>`;
		case 'calendar': {
			// A page of a desk calendar: a coloured header, two rings, today's date.
			const n = String(day);
			return `<rect x="6.5" y="7.5" width="19" height="18" rx="3" fill="${W}"/>`
				+ `<path d="M6.5 10.5a3 3 0 0 1 3-3h13a3 3 0 0 1 3 3v1.8h-19z" fill="${ink}" fill-opacity=".9"/>`
				+ `<path d="M11.5 5.6v3.6M20.5 5.6v3.6" stroke="${W}" stroke-width="2.4" stroke-linecap="round"/>`
				+ `<text x="16" y="23.2" text-anchor="middle" font-family="system-ui,-apple-system,'Segoe UI',Roboto,Arial,sans-serif" `
				+ `font-size="${n.length > 1 ? 9.6 : 10.4}" font-weight="800" letter-spacing="-.3" fill="${ink}">${n}</text>`;
		}
		case 'apps':
			// Four blocks, one set apart: small programs, each its own.
			return `<rect x="7" y="7" width="8" height="8" rx="2.2" fill="${W}"/><rect x="17" y="17" width="8" height="8" rx="2.2" fill="${W}"/>`
				+ `<rect x="7" y="17" width="8" height="8" rx="2.2" fill="${W2}"/><circle cx="21" cy="11" r="4.2" fill="${W}"/>`;
	}
}

let uid = 0;

/** The icon of ``part`` as an SVG document (``dot``: new mail). */
export function faviconSvg(part: PartKey, dot = false, day = new Date().getDate()): string {
	const [top, bottom] = FAVICON_HUE[part];
	const id = `kg${part}${++uid}`; // unique: several marks share one page
	return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">`
		+ `<defs><linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${top}"/><stop offset="1" stop-color="${bottom}"/></linearGradient></defs>`
		+ `<rect width="32" height="32" rx="7" fill="url(#${id})"/>`
		+ `<rect x=".5" y=".5" width="31" height="31" rx="6.5" fill="none" stroke="#fff" stroke-opacity=".14"/>`
		+ glyph(part, bottom, day)
		+ (dot ? `<circle cx="25.6" cy="6.4" r="5.4" fill="#ffd23f" stroke="${bottom}" stroke-width="2"/>` : '')
		+ `</svg>`;
}

let part: PartKey | null = null;
let dot = false;

function apply() {
	if (typeof document === 'undefined' || !part) return;
	let link = document.querySelector<HTMLLinkElement>('link[rel="icon"]');
	if (!link) {
		link = document.createElement('link');
		link.rel = 'icon';
		document.head.appendChild(link);
	}
	link.type = 'image/svg+xml';
	link.href = 'data:image/svg+xml,' + encodeURIComponent(faviconSvg(part, dot && part === 'mail'));
	// Remembered per address, so the next visit shows it from the first paint (static/theme-init.js).
	try {
		localStorage.setItem('kern:favicon', link.href);
	} catch {
		/* private mode: the brand icon shows until the page loads */
	}
}

/** The service this page belongs to (called on every navigation). */
export function setFaviconPart(p: PartKey) {
	if (p === part) return;
	part = p;
	apply();
}

/** Mail's new-mail dot (shown only while Mail's icon is up). */
export function setMailDot(on: boolean) {
	if (on === dot) return;
	dot = on;
	apply();
}
