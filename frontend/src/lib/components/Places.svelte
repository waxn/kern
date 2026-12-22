<script lang="ts">
	// Every place in Kern, one labelled row each, down the side of the sidebar (Notes and Mail share it).
	// The places this address serves come first; then a thin rule, then the ones on Kern's other
	// addresses (Settings → Server → Addresses). Every row opens in this tab: a place here replaces the
	// open tab (a modified click still opens a new one), and a place on another address is a plain link.
	import { page } from '$app/state';
	import { AppWindow, Archive, Calendar, CircleCheck, FolderOpen, GitBranch, Globe, Hash, LayoutTemplate, Mail, Network, NotebookPen, Search, Trash2 } from '@lucide/svelte';
	import { ChevronRight } from '@lucide/svelte';
	import { mailToday } from '#lib/mail/badge.svelte.js';
	import { counts } from '#lib/learn/util.svelte.ts';
	import { prefs } from '#lib/state/prefs.svelte.ts';
	import { session } from '#lib/state/session.svelte.ts';
	import { addresses, link, separate, surface } from '#lib/state/surface.ts';
	import { open } from '#lib/state/tabs.ts';
	import { partOf } from '#lib/state/parts.ts';
	import { ui } from '#lib/state/ui.svelte.ts';

	/** Which sidebar this sits in: each leaves out the rows its own top already has. */
	let { mode }: { mode: 'notes' | 'mail' } = $props();

	type Place = { key: string; label: string; href: string; icon: typeof Mail; on: boolean; badge?: number; badgeLabel?: string };

	const path = $derived(page.url.pathname);
	const unread = $derived((mailToday as { data?: { unread?: number } }).data?.unread ?? 0);

	const places = $derived.by(() => {
		const site = session.site;
		// Notes opens where it was left, like the app switcher's tile.
		// (a page of Notes itself: Calendar and Files have rows of their own).
		const last = prefs.lastNotesPath ?? '';
		const notesPath = last && partOf(last.split('?')[0], 'all') === 'notes' ? last : '/';
		const notesHome = surface() === 'notes' || surface() === 'all' ? notesPath : (addresses().notes ?? '') + notesPath;
		const all: (Place | false)[] = [
			mode === 'mail' && { key: 'notes', label: 'Notes', href: notesHome, icon: NotebookPen, on: false },
			mode === 'mail' && { key: 'tasks', label: 'Tasks', href: link('/tasks'), icon: CircleCheck, on: false },
			mode === 'mail' && { key: 'calendar', label: 'Calendar', href: link('/calendar'), icon: Calendar, on: false },
			mode === 'notes' && site?.allow_mail !== false &&
				{ key: 'mail', label: 'Mail', href: link(prefs.lastMailPath?.startsWith('/mail') ? prefs.lastMailPath : '/mail/inbox'), icon: Mail, on: false, badge: unread, badgeLabel: 'unread' },
			{ key: 'files', label: 'Files', href: link('/files'), icon: FolderOpen, on: path === '/files' },
			{ key: 'git', label: 'Git', href: link('/git'), icon: GitBranch, on: path === '/git' || path.startsWith('/git/') },
			!!site?.apps && { key: 'apps', label: 'Apps', href: link('/apps'), icon: AppWindow, on: path === '/apps' || path.startsWith('/apps/') },
			{ key: 'web', label: 'Bookmarks', href: link('/web'), icon: Globe, on: path === '/web', badge: counts.web, badgeLabel: 'watched bookmarks changed' },
			{ key: 'tags', label: 'Tags', href: link('/tags'), icon: Hash, on: path === '/tags' || path.startsWith('/tag/') },
			{ key: 'graph', label: 'Graph', href: link('/graph'), icon: Network, on: path === '/graph' },
			{ key: 'templates', label: 'Templates', href: link('/templates'), icon: LayoutTemplate, on: path === '/templates' },
			{ key: 'archive', label: 'Archive', href: link('/archive'), icon: Archive, on: path === '/archive' },
			{ key: 'trash', label: 'Trash', href: link('/trash'), icon: Trash2, on: path === '/trash' },
			separate() && { key: 'search', label: 'Search', href: (addresses().home ?? '') + '/', icon: Search, on: false }
		];
		return all.filter((p): p is Place => !!p);
	});
	// A full URL means another address owns it.
	const away = (p: Place) => /^https?:/.test(p.href);
	const here = $derived(places.filter((p) => !away(p)));
	const elsewhere = $derived(places.filter(away));

	function go(e: MouseEvent, p: Place) {
		ui.mobileNav = false;
		if (away(p)) return; // a plain link: the browser loads the other address in this tab
		e.preventDefault();
		// Home belongs to both sidebars and keeps the one you were in: Notes asks for its own.
		if (p.key === 'notes') prefs.appMode = 'notes';
		open(p.href, e);
	}
</script>

{#snippet row(p: Place)}
	<a class="nav" class:active={p.on} aria-current={p.on ? 'page' : undefined} href={p.href} onclick={(e) => go(e, p)}>
		<p.icon size={15} strokeWidth={1.75} /><span class="truncate">{p.label}</span>
		{#if p.badge}<em class="badge"><span aria-hidden="true">{p.badge}</span><span class="sr-only">, {p.badge} {p.badgeLabel}</span></em>{/if}
	</a>
{/snippet}

<nav class="places" aria-label="Library">
	<button class="sec" aria-expanded={!prefs.sections.index} onclick={() => (prefs.sections.index = !prefs.sections.index)}>
		<ChevronRight size={11} class={prefs.sections.index ? '' : 'open'} /><span>Library</span>
	</button>
	{#if !prefs.sections.index}
		{#each here as p (p.key)}{@render row(p)}{/each}
		{#if elsewhere.length}
			<hr />
			{#each elsewhere as p (p.key)}{@render row(p)}{/each}
		{/if}
	{/if}
</nav>

<style>
	/* The same rows and section head as the sidebars around it (Sidebar.svelte, mail's Sidebar). */
	.places { display: flex; flex-direction: column; }
	.nav { position: relative; display: flex; align-items: center; gap: 9px; width: 100%; height: var(--row-h); padding: 0 8px; border-radius: var(--r-sm); color: var(--text-2); text-decoration: none; font-size: 13.5px; }
	.nav:hover { background: var(--hover); color: var(--text); }
	.nav.active { background: var(--active); color: var(--text); }
	.nav :global(svg) { flex: none; }
	.nav span.truncate { flex: 1; min-width: 0; }
	.badge { font: 600 12px var(--font-num); font-style: normal; min-width: 14px; text-align: right; color: var(--text-3); }
	.sec { display: flex; align-items: center; gap: 6px; width: 100%; padding: 14px 4px 5px 2px; font-size: 12.5px; font-weight: 650; color: var(--text-3); }
	.sec span { flex: none; }
	.sec::after { content: ''; flex: 1; height: 1px; background: var(--border); }
	.sec:hover { color: var(--text-2); }
	.sec :global(svg) { flex: none; transition: transform 0.12s var(--ease), opacity 0.12s; opacity: 0; margin-right: -4px; }
	.sec:hover :global(svg), .sec:focus-visible :global(svg), .sec[aria-expanded='false'] :global(svg) { opacity: 1; }
	.sec :global(svg.open) { transform: rotate(90deg); }
	/* The little rule between this address's places and the other addresses'. */
	hr { width: calc(100% - 16px); margin: 6px 8px; border: 0; border-top: 1px solid var(--border); }
	@media (forced-colors: active) { .nav.active { outline: 1px solid Highlight; outline-offset: -1px; } }
</style>
