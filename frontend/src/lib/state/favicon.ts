// The browser tab's icon: one per service (Search, Notes, Mail, Files, Calendar, Apps), so tabs of
// Kern's addresses tell apart at a glance, as Google's do. One family: a solid tile in the service's
// hue (the --part-* colours, made deep enough to read on light and dark tab bars) with a bold white
// glyph, drawn on a 32 grid with no detail that vanishes at 16px. Mail adds a dot for new mail.
import type { PartKey } from './parts.ts';

export const FAVICON_HUE: Record<PartKey, string> = {
	search: '#c94f8c',
	notes: '#d19200',
	mail: '#dd4a3f',
	files: '#2b9058',
	calendar: '#2c6fd0',
	apps: '#7556d6'
};

const S = 'fill="none" stroke="#fff" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"';

function glyph(part: PartKey, day: number): string {
	switch (part) {
		case 'search':
			return `<g ${S}><circle cx="14.2" cy="14.2" r="6.2"/><path d="M18.8 18.8 24 24"/></g>`;
		case 'notes':
			return `<g ${S}><path d="M10 7.5h8.5l4.5 4.5v11a2 2 0 0 1-2 2H10a2 2 0 0 1-2-2v-13.5a2 2 0 0 1 2-2z"/><path d="M12.5 16.5h7M12.5 21h4.5"/></g>`;
		case 'mail':
			return `<g ${S}><rect x="6.5" y="9" width="19" height="14" rx="2.5"/><path d="m7.5 10.5 8.5 6.5 8.5-6.5"/></g>`;
		case 'files':
			return `<g ${S}><path d="M6.5 11.5a2 2 0 0 1 2-2h4.6l2.4 2.5h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-15a2 2 0 0 1-2-2z"/></g>`;
		case 'calendar':
			return `<g ${S}><rect x="6.5" y="8" width="19" height="17" rx="3"/><path d="M11.5 5.8v3.6M20.5 5.8v3.6"/></g>`
				+ `<text x="16" y="22.6" text-anchor="middle" font-family="system-ui,-apple-system,Segoe UI,Roboto,sans-serif" font-size="10.5" font-weight="800" fill="#fff">${day}</text>`;
		case 'apps':
			return `<g fill="#fff"><rect x="8" y="8" width="7" height="7" rx="1.8"/><rect x="17" y="8" width="7" height="7" rx="1.8"/>`
				+ `<rect x="8" y="17" width="7" height="7" rx="1.8"/><rect x="17" y="17" width="7" height="7" rx="1.8"/></g>`;
	}
}

/** The icon of ``part`` as an SVG document (``dot``: new mail). */
export function faviconSvg(part: PartKey, dot = false, day = new Date().getDate()): string {
	const hue = FAVICON_HUE[part];
	return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="8" fill="${hue}"/>`
		+ `<g transform="translate(16 16) scale(1.12) translate(-16 -16)">${glyph(part, day)}</g>`
		+ (dot ? `<circle cx="25.5" cy="6.5" r="5.2" fill="#ffd34d" stroke="${hue}" stroke-width="2"/>` : '')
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
