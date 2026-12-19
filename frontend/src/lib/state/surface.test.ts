import { afterEach, describe, expect, it } from 'vitest';
import { session } from './session.svelte.ts';
import { appUrl, elsewhere, ownerOf } from './surface.ts';

const ADDR = { home: 'https://kern.example.com', notes: 'https://notes.example.com', mail: 'https://mail.example.com', apps: 'https://apps.example.com' };

function on(surface: string, addresses: Record<string, string> = ADDR) {
	session.site = { surface, addresses, user: { id: 1 } } as never;
}

describe('separate addresses', () => {
	afterEach(() => (session.site = null as never));

	it('one address keeps everything where it is', () => {
		on('all', {});
		expect(ownerOf('/mail/inbox')).toBeNull();
		expect(elsewhere('/mail/inbox')).toBeNull();
		expect(appUrl('/hens/')).toBe('/hens/');
	});
	it('mail opens on the mail address, the rest on notes', () => {
		on('notes');
		expect(elsewhere('/mail/inbox', '?x=1', '#t')).toBe('https://mail.example.com/mail/inbox?x=1#t');
		expect(elsewhere('/doc/abc')).toBeNull();
		expect(elsewhere('/')).toBeNull();
		on('mail');
		expect(elsewhere('/doc/abc')).toBe('https://notes.example.com/doc/abc');
		expect(elsewhere('/mail/inbox')).toBeNull();
		expect(elsewhere('/settings')).toBeNull();
	});
	it('home keeps only its own page; apps open on the apps address', () => {
		on('home');
		expect(elsewhere('/')).toBeNull();
		expect(elsewhere('/tasks')).toBe('https://notes.example.com/tasks');
		expect(appUrl('/hens/')).toBe('https://apps.example.com/hens/');
	});
});
