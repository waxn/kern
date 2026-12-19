// Apply the saved theme before first paint. A file of its own (not inline in app.html) so the
// Content-Security-Policy can forbid inline scripts (vite.config.ts, kit.csp).
try {
	var p = JSON.parse(localStorage.getItem('kern:prefs') || '{}');
	var t = p.theme || 'system';
	if (t === 'system') t = matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
	document.documentElement.dataset.theme = t;
	if (p.accent) document.documentElement.style.setProperty('--accent', p.accent);
} catch (e) {}
