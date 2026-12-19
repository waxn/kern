import { describe, expect, it } from 'vitest';
import { crumbs, host, hueOf, until } from './present.ts';

describe('result presentation', () => {
	it('host drops www', () => {
		expect(host('https://www.example.com/a')).toBe('example.com');
		expect(host('not a url')).toBe('not a url');
	});
	it('crumbs are readable path parts', () => {
		expect(crumbs('https://en.wikipedia.org/wiki/Chicken_coop')).toEqual(['wiki', 'Chicken coop']);
		expect(crumbs('https://example.com/a/b/c/d/e.html?x=1')).toEqual(['a', 'b', 'c']);
		expect(crumbs('https://example.com/caf%C3%A9.html')).toEqual(['café']);
		expect(crumbs('https://example.com/')).toEqual([]);
	});
	it('a site keeps its hue', () => {
		expect(hueOf('example.com')).toBe(hueOf('example.com'));
		expect(hueOf('example.com')).toBeGreaterThanOrEqual(0);
		expect(hueOf('example.com')).toBeLessThan(360);
	});
});

describe('until', () => {
	const now = new Date(2026, 11, 19, 12, 0);
	const at = (m: number) => new Date(now.getTime() + m * 60000);
	it('counts down', () => {
		expect(until(at(0), now)).toBe('now');
		expect(until(at(25), now)).toBe('in 25 min');
		expect(until(at(120), now)).toBe('in 2 h');
		expect(until(at(150), now)).toBe('in 2½ h');
	});
	it('says nothing once it has passed or is days away', () => {
		expect(until(at(-30), now)).toBe('');
		expect(until(at(60 * 30), now)).toBe('');
	});
});
