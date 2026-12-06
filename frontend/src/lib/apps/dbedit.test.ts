import { describe, expect, it } from 'vitest';
import { typed } from './dbedit.ts';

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
