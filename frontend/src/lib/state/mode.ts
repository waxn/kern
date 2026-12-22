// Kern has two modes, like Claude's Chat and Code: Notes (pages, tasks, cards…)
// and Mail. Each has its own sidebar; Home and a few pages belong to both and
// keep whichever mode you were in.
import { goto } from '$app/navigation';
import { prefs } from './prefs.svelte';
import { surface } from './surface.ts';
import { safeNext } from './session.svelte.ts';

export type Mode = 'notes' | 'mail';

/** Pages shared by both modes. */
const SHARED = ['/', '/home', '/settings', '/intelligence'];

export function isShared(path: string): boolean {
	return SHARED.includes(path);
}

export function modeFor(path: string): Mode {
	// With separate addresses each address is one mode: the mail address never loads notes, and back.
	const here = surface();
	if (here === 'mail') return 'mail';
	if (here === 'notes') return 'notes';
	if (path === '/mail' || path.startsWith('/mail/')) return 'mail';
	if (isShared(path)) return prefs.appMode;
	return 'notes';
}

/** After every navigation: remember the mode and where it was left. */
export function trackMode(path: string, search = '') {
	const m = modeFor(path);
	if (prefs.appMode !== m) prefs.appMode = m;
	if (isShared(path)) return;
	if (m === 'mail') prefs.lastMailPath = path + search;
	else prefs.lastNotesPath = path + search;
}

export function switchMode(to: Mode) {
	prefs.appMode = to;
	const target = safeNext(to === 'mail' ? prefs.lastMailPath : prefs.lastNotesPath) ?? (to === 'mail' ? '/mail/inbox' : '/');
	goto(target.startsWith(to === 'mail' ? '/mail' : '/') ? target : to === 'mail' ? '/mail/inbox' : '/');
}
