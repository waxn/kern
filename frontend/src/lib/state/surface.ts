// Kern's addresses (Settings → Server → Addresses): one for everything; one for Kern and one for apps; or
// four (home, notes, mail and apps, each its own origin) so an app or a bug in one part can't reach another
// (backend/accounts/site.py, backend/kern/middleware.py). The server says which part this address is
// (/api/site → surface) and where the others are; this decides which address owns a path.
import { session } from './session.svelte.ts';

export type Part = 'home' | 'notes' | 'mail' | 'apps';
export type Surface = Part | 'all' | 'none';

export function surface(): Surface {
	return (session.site?.surface as Surface) ?? 'all';
}

export function addresses(): Partial<Record<Part, string>> {
	return session.site?.addresses ?? {};
}

/** True when Kern's parts run on four separate addresses (not when only apps have their own). */
export function separate(): boolean {
	return !!addresses().notes;
}

/**
 * Where this page should be instead, when this address no longer serves Kern: the notes or mail address
 * of an earlier four-address setup, now that Kern answers on one address (``surface`` "none").
 */
export function moved(path: string, search = '', hash = ''): string | null {
	const home = addresses().home;
	if (surface() !== 'none' || separate() || !home || new URL(home).origin === location.origin) return null;
	return home + path + search + hash;
}

/** Which part of Kern a page belongs to, seen from this address. */
export function ownerOf(path: string): Part | null {
	const here = surface();
	if (here === 'all' || here === 'none') return null;
	if (path === '/mail' || path.startsWith('/mail/')) return 'mail';
	if (path === '/' ) return here === 'apps' ? 'notes' : here; // each address has a page of its own at /
	if (path === '/login' || path === '/signup') return 'home';
	if (path === '/settings') return here === 'mail' ? 'mail' : 'notes';
	return 'notes';
}

/** The full URL of ``path`` when another address owns it, else null (stay here). */
export function elsewhere(path: string, search = '', hash = ''): string | null {
	const owner = ownerOf(path);
	if (!owner || owner === surface()) return null;
	const base = addresses()[owner];
	return base ? base + path + search + hash : null;
}

/** A link to ``path`` on the address that owns it (absolute only when that is another address). */
export function link(path: string): string {
	const u = new URL(path, location.origin);
	return elsewhere(u.pathname, u.search, u.hash) ?? path;
}

/**
 * Where the search home page (web search and the day) opens: the home address's start page with four
 * addresses, /home on Kern's own address when only apps have one of their own, else nowhere.
 */
export function searchHref(): string | null {
	if (separate()) return (addresses().home ?? '') + '/';
	return addresses().home ? '/home' : null;
}

/** Where an app at ``path`` (/<slug>/…) is opened: the apps address, or this one. */
export function appUrl(path: string): string {
	const apps = addresses().apps;
	return apps ? apps + path : path;
}

/** Shown where an app's address is written out: "apps.example.com/hens/". */
export function appHost(path: string): string {
	const apps = addresses().apps;
	return (apps ? new URL(apps).host : location.host) + path;
}
