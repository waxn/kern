/// <reference types="vitest/config" />
import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vite';
import { KERN_ROUTES, KERN_SYSTEM } from './src/lib/kernRoutes.ts';

const backend = process.env.KERN_BACKEND ?? 'http://127.0.0.1:8421';
// Git smart HTTP (clone/push) goes to the backend; /git and /git/<name> stay app pages.
// Apps (/<slug>/…, see docs/apps.md) go to the apps service; Kern's own routes stay app pages.
const gateway = process.env.KERN_APPS_GATEWAY ?? 'http://127.0.0.1:8100';
// (src and node_modules are Vite's own, in dev.)
const notKern = [...KERN_ROUTES, ...KERN_SYSTEM, 'src', 'node_modules'].join('|');
// Dev only: KERN_DEV_SURFACE=home|notes|mail previews one of the separate addresses (Settings → Server →
// Addresses) by sending the header the web container sets in production (frontend/nginx/kern.conf.template).
const devSurface = process.env.KERN_DEV_SURFACE;
const kern = devSurface ? { target: backend, headers: { 'X-Kern-Surface': devSurface } } : backend;
const proxy = {
	'/api': kern, '/media': kern, '^/git/[^/]+\\.git/': kern,
	[`^/(?!(?:${notKern})(?:/|$))[a-z0-9][a-z0-9-]*(?:/|$)`]: { target: gateway, ws: true },
	'^/_apps/': gateway
};

export default defineConfig({
	plugins: [
		sveltekit({
			// Single-page app: every route falls back to index.html.
			adapter: adapter({ fallback: 'index.html' }),
			// SECURITY: Kern's pages may only run Kern's own scripts. SvelteKit hashes its one inline
			// bootstrap script into a <meta> policy; nothing else inline (no onclick=, no injected
			// <script>) runs, so an HTML-injection bug can't become account takeover. Apps are served
			// by the apps service with their own headers and are not covered by this.
			csp: {
				mode: 'hash',
				directives: {
					'script-src': ['self', 'wasm-unsafe-eval'],
					'object-src': ['none'],
					'base-uri': ['self']
				}
			}
		})
	],
	server: { proxy },
	preview: { proxy },
	// Unit tests (npm test): mail's pure helpers, in a browser-like DOM.
	test: { environment: 'jsdom', include: ['src/**/*.test.{js,ts}'] }
});
