import type { DbCell } from './types.ts';

export function isBlob(c: DbCell): c is { blob: number } {
	return typeof c === 'object' && c !== null && 'blob' in c;
}

/**
 * What a row must still hold for an update or delete to go ahead: every value shown in full (not a BLOB,
 * not shortened), plus the shortened ones whose full value was loaded (`full`). A row that changed since
 * it was loaded, or a reused rowid that now names another row, is then refused instead of overwritten.
 */
export function expectOf(
	values: Record<string, DbCell>,
	cut: string[],
	full: Record<string, DbCell> = {},
): Record<string, string | number | null> {
	const out: Record<string, string | number | null> = {};
	for (const [name, v] of Object.entries(values)) {
		const value = cut.includes(name) ? (name in full ? full[name] : undefined) : v;
		if (value === undefined || isBlob(value)) continue;
		out[name] = value as string | number | null;
	}
	return out;
}

const NUMERIC =/INT|REAL|FLOA|DOUB|NUM|DEC|BOOL/i;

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
