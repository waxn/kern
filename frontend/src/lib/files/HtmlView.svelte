<script lang="ts">
	/* An HTML file rendered as a page, as it is meant to look. Files in the library are rendered by
	   the server (/library/<id>/page): the stylesheets, images and fonts the page links to (from its
	   folder in Files, or the web) are inlined, everything active is removed, and it is served
	   sandboxed with no scripts and no network access. Other HTML (no library id) is cleaned here
	   with DOMPurify and shown the same way, without its linked files. Links open in a new tab. */
	import type { FileRef } from './kind.ts';

	let { file, version = 0 }: { file: FileRef; version?: number } = $props();
	let srcdoc = $state('');
	let error = $state('');
	let loading = $state(true);
	let src = $derived(file.id ? `/api/library/${file.id}/page?v=${version}` : '');

	const CSP = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:; script-src 'none'; form-action 'none'; base-uri 'none'; frame-src 'none'; object-src 'none'";

	async function load() {
		error = '';
		try {
			const [{ default: DOMPurify }, res] = await Promise.all([import('dompurify'), fetch(file.url, { cache: 'no-store' })]);
			if (!res.ok) throw new Error(`Could not load the file (${res.status}).`);
			const clean = DOMPurify.sanitize(await res.text(), { WHOLE_DOCUMENT: true, FORBID_TAGS: ['form', 'meta', 'base', 'link'] });
			const doc = new DOMParser().parseFromString(clean, 'text/html');
			srcdoc =
				`<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${CSP}">` +
				'<meta name="referrer" content="no-referrer"><base target="_blank">' +
				'<style>html{background:#fff;color:#222}body{font:15px/1.5 system-ui,sans-serif;margin:16px 20px}img{max-width:100%}</style>' +
				doc.head.innerHTML + '</head><body>' + doc.body.innerHTML + '</body></html>';
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		}
	}
	// Reload after the source is saved (version bumps) or another file is shown.
	$effect(() => {
		void version;
		void file.url;
		loading = true;
		if (!file.id) load();
	});
</script>

{#if src}
	<!-- The server sandboxes it too (CSP): no scripts, nothing loaded from the internet. -->
	{#if loading}<div class="msg faint over">Rendering the page…</div>{/if}
	<iframe title={file.name} {src} sandbox="allow-popups allow-popups-to-escape-sandbox" referrerpolicy="no-referrer" onload={() => (loading = false)}></iframe>
{:else if error}<div class="msg">{error}</div>
{:else if srcdoc}<iframe title={file.name} sandbox="allow-popups allow-popups-to-escape-sandbox" {srcdoc} referrerpolicy="no-referrer"></iframe>
{:else}<div class="msg faint">Loading…</div>{/if}

<style>
	iframe { position: absolute; inset: 0; width: 100%; height: 100%; border: 0; background: #fff; }
	.msg { padding: 40px; text-align: center; }
	.over { position: absolute; inset: 0 0 auto; z-index: 1; }
</style>
