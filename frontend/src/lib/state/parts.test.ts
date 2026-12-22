import { describe, expect, it } from 'vitest';
import { session } from './session.svelte.ts';
import { partOf, services } from './parts.ts';
import { prefs } from './prefs.svelte.ts';

const ADDR = { home: 'https://k.example.com', notes: 'https://n.example.com', mail: 'https://m.example.com', apps: 'https://a.example.com' };
function on(surface: string, addresses: Record<string, string> = ADDR, extra: object = {}) {
	session.site = { surface, addresses, user: { id: 1 }, apps: true, ...extra } as never;
}

describe('partOf', () => {
	it('names the service a page belongs to', () => {
		on('all', {});
		expect(partOf('/')).toBe('notes');
		expect(partOf('/doc/4')).toBe('notes');
		expect(partOf('/mail/inbox')).toBe('mail');
		expect(partOf('/files')).toBe('files');
		expect(partOf('/calendar')).toBe('calendar');
		expect(partOf('/apps')).toBe('apps');
		expect(partOf('/apps/hens')).toBe('apps');
		expect(partOf('/mailbox')).toBe('notes');
	});
	it('the home address is search', () => {
		on('home');
		expect(partOf('/')).toBe('search');
	});
});

describe('services', () => {
	it('on one address: no search, links stay here', () => {
		on('all', {});
		const s = services();
		expect(s.map((x) => x.key)).toEqual(['notes', 'mail', 'files', 'calendar', 'apps']);
		expect(s.find((x) => x.key === 'files')!.href).toBe('/files');
	});
	it('on separate addresses each opens on its own', () => {
		on('home');
		const h = Object.fromEntries(services().map((x) => [x.key, x.href]));
		expect(h.search).toBe('https://k.example.com/');
		expect(h.notes.startsWith('https://n.example.com/')).toBe(true);
		expect(h.mail).toBe('https://m.example.com/mail/inbox');
		expect(h.calendar).toBe('https://n.example.com/calendar');
		on('mail');
		expect(services().find((x) => x.key === 'mail')!.href).toBe('/mail/inbox');
		expect(services().find((x) => x.key === 'notes')!.href.startsWith('https://n.example.com/')).toBe(true);
	});
	it('leaves out what the account cannot use', () => {
		on('all', {}, { allow_mail: false, apps: false });
		expect(services().map((x) => x.key)).toEqual(['notes', 'files', 'calendar']);
	});
});

describe('saved paths', () => {
	it('only a path on this site becomes a link, however the saved value is spelled', () => {
		on('all', {});
		for (const bad of ['javascript:alert(1)', '//evil.example', '/\\evil.example', 'https://evil.example/', '/login']) {
			prefs.lastNotesPath = bad;
			prefs.lastMailPath = bad;
			const h = Object.fromEntries(services().map((x) => [x.key, x.href]));
			expect(h.notes, bad).toBe('/');
			expect(h.mail, bad).toBe('/mail/inbox');
		}
		prefs.lastNotesPath = '/doc/4?x=1';
		prefs.lastMailPath = '/mail/sent';
		const h = Object.fromEntries(services().map((x) => [x.key, x.href]));
		expect(h.notes).toBe('/doc/4?x=1');
		expect(h.mail).toBe('/mail/sent');
		prefs.lastNotesPath = '/';
		prefs.lastMailPath = '/mail/inbox';
	});
});

describe('Kern on one address, apps on another', () => {
	const TWO = { home: 'https://k.example.com', apps: 'https://a.example.com' };
	it('everything of Kern opens here; apps on their own address', async () => {
		const { appUrl, link, moved, separate } = await import('./surface.ts');
		on('all', TWO);
		expect(separate()).toBe(false);
		expect(link('/mail/inbox')).toBe('/mail/inbox');
		expect(link('/doc/4')).toBe('/doc/4');
		expect(appUrl('/hens/')).toBe('https://a.example.com/hens/');
		expect(services().find((x) => x.key === 'mail')!.href).toBe('/mail/inbox');
		expect(services().find((x) => x.key === 'search')!.href).toBe('/home'); // the search page, here
		expect(partOf('/home')).toBe('search');
		expect(moved('/mail/inbox')).toBeNull();
	});
	it('an old notes or mail address sends the page on to Kern', async () => {
		const { moved } = await import('./surface.ts');
		on('none', TWO);
		expect(moved('/mail/inbox', '?q=a', '#x')).toBe('https://k.example.com/mail/inbox?q=a#x');
		on('none', ADDR); // four addresses: not this rule's business
		expect(moved('/mail/inbox')).toBeNull();
	});
});
