// Apply the saved theme before first paint. A file of its own (not inline in app.html) so the
// Content-Security-Policy can forbid inline scripts (vite.config.ts, kit.csp).
try {
	var p = JSON.parse(localStorage.getItem('kern:prefs') || '{}');
	var t = p.theme || 'system';
	if (t === 'system') t = matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
	document.documentElement.dataset.theme = t;
	if (p.accent) {
		document.documentElement.style.setProperty('--accent', p.accent);
		// Text on the accent: white or near-black, whichever reads better (the same rule as lib/state/accent.ts).
		var m = /^#([0-9a-f]{6})$/i.exec(p.accent);
		if (m) {
			var c = [0, 2, 4].map(function (i) { var v = parseInt(m[1].slice(i, i + 2), 16) / 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
			var l = 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
			document.documentElement.style.setProperty('--on-accent', 1.05 / (l + 0.05) > (l + 0.05) / 0.057 ? '#ffffff' : '#17130c');
		}
	}
} catch (e) {}
// This address's own tab icon (Notes, Mail…), remembered by lib/state/favicon.ts, instead of Kern's.
try {
	var f = localStorage.getItem('kern:favicon');
	var l = document.querySelector('link[rel="icon"]');
	if (l && f && f.indexOf('data:image/svg+xml,') === 0) l.href = f;
} catch (e) {}
