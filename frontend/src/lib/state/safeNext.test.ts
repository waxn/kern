import { describe, expect, it } from 'vitest';
import { safeNext } from './session.svelte.ts';

describe('safeNext', () => {
	it('keeps paths on this site', () => {
		expect(safeNext('/notes/app/x?y=1#z')).toBe('/notes/app/x?y=1#z');
		expect(safeNext('/')).toBe('/');
	});
	it('refuses other hosts however they are spelled', () => {
		for (const bad of ['//evil.com', '/\\evil.com', '/\t/evil.com', '/\n/evil.com', 'https://evil.com', 'evil.com', '/%09/x'.replace('%09', '\t')])
			expect(safeNext(bad), bad).toBeNull();
	});
	it('refuses the sign-in pages and nothing at all', () => {
		expect(safeNext('/login')).toBeNull();
		expect(safeNext('/signup?x=1')).toBeNull();
		expect(safeNext(null)).toBeNull();
		expect(safeNext('')).toBeNull();
		expect(safeNext('/loginx')).toBe('/loginx');
	});
});
