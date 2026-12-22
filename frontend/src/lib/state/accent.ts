// Text on the accent color: dark on light accents (Kern's amber), white on dark ones (a deep blue).
// The accent is a user's pick from Settings → Appearance, so this can't be fixed in CSS.

const DARK = '#17130c';
const LIGHT = '#ffffff';

/** Relative luminance (WCAG) of a #rgb or #rrggbb color, or null if it isn't one. */
export function luminance(hex: string): number | null {
	const m = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(hex.trim());
	if (!m) return null;
	const h = m[1].length === 3 ? [...m[1]].map((c) => c + c).join('') : m[1];
	const [r, g, b] = [0, 2, 4].map((i) => {
		const c = parseInt(h.slice(i, i + 2), 16) / 255;
		return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
	});
	return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** The more readable of dark or white text on this accent; dark when the color can't be read. */
export function onAccent(hex: string): string {
	const l = luminance(hex);
	if (l == null) return DARK;
	// Contrast of white on it vs. dark text on it (DARK's luminance is about 0.007).
	return (1.05 / (l + 0.05) > (l + 0.05) / 0.057) ? LIGHT : DARK;
}

function contrast(a: number, b: number): number {
	return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

function hex2rgb(hex: string): [number, number, number] {
	const m = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(hex.trim())!;
	const h = m[1].length === 3 ? [...m[1]].map((c) => c + c).join('') : m[1];
	return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16)) as [number, number, number];
}

/** A user's accent, moved toward black (on a light page) or white (on a dark one) just far enough that
 * links and due counts drawn in it read on ``page`` (4.5:1). A pale amber picked in the dark theme
 * becomes a deeper amber in the light one, so one pick works in both. Not a hex color: unchanged. */
export function fitAccent(hex: string, page: string, min = 4.5): string {
	const la = luminance(hex);
	const lp = luminance(page);
	if (la == null || lp == null || contrast(la, lp) >= min) return hex;
	const [r, g, b] = hex2rgb(hex);
	const to = lp > 0.5 ? 0 : 255;
	for (let i = 1; i <= 25; i++) {
		const t = i / 25;
		const c = [r, g, b].map((v) => Math.round(v + (to - v) * t));
		const out = '#' + c.map((v) => v.toString(16).padStart(2, '0')).join('');
		if (contrast(luminance(out)!, lp) >= min) return out;
	}
	return to ? '#ffffff' : '#000000';
}
