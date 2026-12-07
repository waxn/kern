import { describe, expect, it } from 'vitest';
import { expectOf, typed } from './dbedit.ts';

describe('typed', () => {
	it('keeps text as text', () => {
		expect(typed('007', 'TEXT', 'x')).toBe('007');
		expect(typed('', 'TEXT', 'x')).toBe('');
	});
	it('turns numbers into numbers where the column or the old value is numeric', () => {
		expect(typed('2.5', 'REAL', null)).toBe(2.5);
		expect(typed('7', '', 3)).toBe(7);
		expect(typed(' ', 'INTEGER', 3)).toBeNull();
		expect(typed('seven', 'INTEGER', 3)).toBe('seven');
	});
	it('never rounds a large integer', () => {
		expect(typed('9007199254740993', 'INTEGER', null)).toBe('9007199254740993');
	});
});

describe('expectOf', () => {
	const values = { id: 7, note: null, body: 'shortened…', pic: { blob: 12 }, n: 1.5 };
	it('names every column shown in full, never a BLOB or a shortened value', () => {
		expect(expectOf(values, ['body'])).toEqual({ id: 7, note: null, n: 1.5 });
	});
	it('adds a shortened value once its full value is known', () => {
		expect(expectOf(values, ['body'], { body: 'the whole text' })).toEqual({ id: 7, note: null, body: 'the whole text', n: 1.5 });
	});
});
