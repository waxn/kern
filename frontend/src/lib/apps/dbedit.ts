import type { DbCell } from './types.ts';

export function isBlob(c: DbCell): c is { blob: number } {
	return typeof c === 'object' && c !== null && 'blob' in c;
}

const NUMERIC = /INT|REAL|FLOA|DOUB|NUM|DEC|BOOL/i;

/** What to store for the text typed into a field of a column of `type` that held `was`. */
export function typed(text: string, type: string, was: DbCell): string | number | null {
	const numeric = NUMERIC.test(type) || typeof was === 'number';
	if (!numeric) return text;
	if (text.trim() === '') return null;
	const n = Number(text);
	// Integers a browser would round stay text; SQLite turns them back into numbers.
	const exact = Number.isFinite(n) && (!Number.isInteger(n) || Number.isSafeInteger(n));
	return exact && /^\s*-?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?\s*$/.test(text) ? n : text;
}
