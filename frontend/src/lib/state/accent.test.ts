import { describe, expect, it } from 'vitest';
import { luminance, onAccent } from './accent.ts';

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
