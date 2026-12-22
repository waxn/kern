import { describe, expect, it } from 'vitest';
import { fitAccent, luminance, onAccent } from './accent.ts';

describe('onAccent', () => {
	it('keeps dark text on light accents', () => {
		expect(onAccent('#e2a85a')).toBe('#17130c'); // Kern's amber
		expect(onAccent('#7fbf8f')).toBe('#17130c');
		expect(onAccent('#fff')).toBe('#17130c');
	});
	it('uses white on dark accents', () => {
		expect(onAccent('#2563eb')).toBe('#ffffff');
		expect(onAccent('#000000')).toBe('#ffffff');
		expect(onAccent('#b4721f')).toBe('#17130c');
	});
	it('falls back to dark text for anything that is not a hex color', () => {
		expect(onAccent('tomato')).toBe('#17130c');
		expect(luminance('#12')).toBeNull();
	});
});

describe('fitAccent', () => {
	const ratio = (a: string, b: string) => {
		const [x, y] = [luminance(a)!, luminance(b)!].sort((p, q) => q - p);
		return (x + 0.05) / (y + 0.05);
	};
	it('leaves an accent that already reads alone', () => {
		expect(fitAccent('#bccf68', '#131714')).toBe('#bccf68');
		expect(fitAccent('#55700f', '#f4f7f5')).toBe('#55700f');
	});
	it('deepens a pale pick on a light page and lightens a dark pick on a dark one', () => {
		for (const [a, page] of [['#e2a85a', '#f4f7f5'], ['#dc8fb9', '#f4f7f5'], ['#2a3f80', '#131714']])
			expect(ratio(fitAccent(a, page), page)).toBeGreaterThanOrEqual(4.5);
	});
	it('ignores anything that is not a hex color', () => expect(fitAccent('tomato', '#fff')).toBe('tomato'));
});
