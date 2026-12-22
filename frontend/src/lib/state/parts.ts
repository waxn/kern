// Kern's services, as the app switcher and each service's mark show them: Search (the home address),
// Notes, Mail, Files, Calendar and Apps. Files and Calendar live on the notes address but get a mark of
// their own, like the other tools of an office suite. Which one a page belongs to comes from its path,
// so this works on one address as well as on four (surface.ts decides which address serves a path).
import { safeNext, session } from './session.svelte.ts';
import { prefs } from './prefs.svelte.ts';
import { addresses, link, searchHref, separate, surface } from './surface.ts';

export type PartKey = 'search' | 'notes' | 'mail' | 'files' | 'calendar' | 'apps';

export const PART_LABEL: Record<PartKey, string> = {
	search: 'Search',
	notes: 'Notes',
	mail: 'Mail',
	files: 'Files',
	calendar: 'Calendar',
	apps: 'Apps'
};

/** Which service a page belongs to. */
export function partOf(path: string, here = surface()): PartKey {
	if (here === 'home') return 'search';
	if (path === '/home' && here !== 'notes' && searchHref() === '/home') return 'search';
	if (path === '/mail' || path.startsWith('/mail/')) return 'mail';
	if (path === '/files') return 'files';
	if (path === '/calendar') return 'calendar';
	if (path === '/apps' || path.startsWith('/apps/')) return 'apps';
	return 'notes';
}

export type Service = { key: PartKey; label: string; href: string; hint: string };

/** The services this account can open, in switcher order, each with where it opens. */
export function services(): Service[] {
	const site = session.site;
	const out: Service[] = [];
	const search = searchHref();
	if (search) out.push({ key: 'search', label: 'Search', href: search, hint: 'Web search and your day' });
	// Saved paths are checked like a sign-in redirect (safeNext): only a path on this site becomes a link.
	const last = safeNext(prefs.lastNotesPath);
	const notesPath = last && !last.startsWith('/mail') ? last : '/';
	// "/" is each address's own start page, so notes opens on the notes address unless this is it.
	const onNotes = surface() === 'notes' || surface() === 'all';
	out.push({ key: 'notes', label: 'Notes', href: onNotes ? notesPath : (addresses().notes ?? '') + notesPath, hint: 'Pages, tasks and cards' });
	if (site?.allow_mail !== false) {
		const mailLast = safeNext(prefs.lastMailPath);
		const mailPath = mailLast && /^\/mail(\/|$|\?)/.test(mailLast) ? mailLast : '/mail/inbox';
		out.push({ key: 'mail', label: 'Mail', href: link(mailPath), hint: 'Your inbox' });
	}
	out.push({ key: 'files', label: 'Files', href: link('/files'), hint: 'Uploads and attachments' });
	out.push({ key: 'calendar', label: 'Calendar', href: link('/calendar'), hint: 'Events and due tasks' });
	if (site?.apps) out.push({ key: 'apps', label: 'Apps', href: link('/apps'), hint: 'Your running programs' });
	return out;
}
