// The color themes in app.css read well: body text at least 4.5:1 (WCAG AA) on every background it sits on,
// faint text at least 3.5:1, and text on the accent at least 4.5:1.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { luminance } from './accent.ts';

const css = readFileSync(resolve(process.cwd(), 'src/app.css'), 'utf8');

function theme(selector: string): Record<string, string> {
	const at = css.indexOf(selector + ' {');
	if (at < 0) throw new Error(`no ${selector} in app.css`);
	const body = css.slice(at, css.indexOf('}', at));
	const out: Record<string, string> = {};
	for (const m of body.matchAll(/--([a-z0-9-]+):\s*(#[0-9a-f]{3,6})\b/gi)) out[m[1]] = m[2];
	return out;
}
const ratio = (a: string, b: string) => {
	const [x, y] = [luminance(a)!, luminance(b)!].sort((p, q) => q - p);
	return (x + 0.05) / (y + 0.05);
};

for (const [name, sel] of [['dark', ":root[data-theme='dark']"], ['light', ":root[data-theme='light']"]] as const) {
	describe(`${name} theme`, () => {
		const t = theme(sel);
		const grounds = ['bg', 'bg-rail', 'bg-side', 'surface', 'surface-2'];
		it('has every color it needs', () => {
			for (const k of [...grounds, 'text', 'text-2', 'text-3', 'accent', 'on-accent', 'danger']) expect(t[k], k).toBeTruthy();
		});
		for (const g of grounds) {
			it(`text reads on ${g}`, () => {
				expect(ratio(t.text, t[g])).toBeGreaterThanOrEqual(7);
				expect(ratio(t['text-2'], t[g])).toBeGreaterThanOrEqual(4.5);
				expect(ratio(t['text-3'], t[g])).toBeGreaterThanOrEqual(3.5);
			});
		}
		it('text on the accent reads', () => expect(ratio(t['on-accent'], t.accent)).toBeGreaterThanOrEqual(4.5));
		it('the accent stands out from the page', () => expect(ratio(t.accent, t.bg)).toBeGreaterThanOrEqual(3));
		it('danger reads on the page', () => expect(ratio(t.danger, t.bg)).toBeGreaterThanOrEqual(4.5));
		it('text on a danger button reads', () => expect(ratio(t['on-danger'], t.danger)).toBeGreaterThanOrEqual(4.5));
		// Links and due counts are drawn in the accent, on the page and in the sidebar.
		for (const g of ['bg', 'bg-side', 'surface'])
			it(`the accent reads as text on ${g}`, () => expect(ratio(t.accent, t[g])).toBeGreaterThanOrEqual(4.5));
		// A field's edge is what shows it is a field: 3:1 for a control's boundary (WCAG 1.4.11).
		// (The rail holds no fields.)
		for (const g of grounds.filter((g) => g !== 'bg-rail'))
			it(`a field's edge shows on ${g}`, () => expect(ratio(t['field-border'], t[g])).toBeGreaterThanOrEqual(3));
		// Chips and priority marks set text in these too.
		for (const c of ['c-orange', 'c-gray', 'c-brown'])
			it(`${c} reads as chip text`, () => {
				for (const g of ['bg', 'bg-side', 'surface']) expect(ratio(t[c], t[g]), g).toBeGreaterThanOrEqual(4.5);
			});
		// A chip or tag: its text (the part colour with --chip-ink of it kept, the rest ink) on its own tint
		// of that colour, laid over any ground. Mirrors .chip in app.css.
		const pct = (k: string) => {
			const at = css.indexOf(sel + ' {');
			const m = new RegExp(`--${k}:\\s*([0-9.]+)%`).exec(css.slice(at, css.indexOf('}', at)));
			if (!m) throw new Error(`no --${k} in ${sel}`);
			return Number(m[1]) / 100;
		};
		const rgb = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
		const mix = (a: string, b: string, p: number) =>
			'#' + rgb(a).map((v, i) => Math.round(v * p + rgb(b)[i] * (1 - p)).toString(16).padStart(2, '0')).join('');
		for (const c of ['c-gray', 'c-brown', 'c-orange', 'c-yellow', 'c-green', 'c-blue', 'c-purple', 'c-pink', 'c-red'])
			it(`${c} chip text reads on its own tint`, () => {
				const ink = mix(t[c], t.text, pct('chip-ink'));
				for (const g of grounds) expect(ratio(ink, mix(t[c], t[g], pct('tint'))), g).toBeGreaterThanOrEqual(4.5);
			});
		// The service marks (--part-* in app.css) are drawn in these: an icon needs 3:1 (WCAG 1.4.11).
		for (const c of ['c-pink', 'c-yellow', 'c-red', 'c-green', 'c-blue', 'c-purple'])
			it(`the ${c} mark stands out`, () => {
				for (const g of ['bg', 'bg-side', 'surface']) expect(ratio(t[c], t[g]), g).toBeGreaterThanOrEqual(3);
			});
	});
}
