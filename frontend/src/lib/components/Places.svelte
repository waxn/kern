<script lang="ts">
	// The pages of Notes that are not pages you write: Tags, Graph, Templates, Archive and Trash, one
	// labelled row each at the foot of the Notes sidebar. Kern's parts are on the rail (Rail.svelte).
	// A row replaces the open tab; a modified click still opens a new one.
	import { page } from '$app/state';
	import { Archive, ChevronRight, Hash, LayoutTemplate, Network, Trash2 } from '@lucide/svelte';
	import { prefs } from '#lib/state/prefs.svelte.ts';
	import { open } from '#lib/state/tabs.ts';
	import { ui } from '#lib/state/ui.svelte.ts';

	type Place = { key: string; label: string; href: string; icon: typeof Hash; on: boolean; badge?: number; badgeLabel?: string };

	const path = $derived(page.url.pathname);

	const places = $derived<Place[]>([
		{ key: 'tags', label: 'Tags', href: '/tags', icon: Hash, on: path === '/tags' || path.startsWith('/tag/') },
		{ key: 'graph', label: 'Graph', href: '/graph', icon: Network, on: path === '/graph' },
		{ key: 'templates', label: 'Templates', href: '/templates', icon: LayoutTemplate, on: path === '/templates' },
		{ key: 'archive', label: 'Archive', href: '/archive', icon: Archive, on: path === '/archive' },
		{ key: 'trash', label: 'Trash', href: '/trash', icon: Trash2, on: path === '/trash' }
	]);

	// The row for the page you are on is in view, not cut off at the foot of the sidebar's scroll.
	let list = $state<HTMLElement>();
	// (After the page tree above has loaded and laid out, which moves this list.)
	$effect(() => {
		void path;
		const t = setTimeout(() => list?.querySelector('[aria-current="page"]')?.scrollIntoView({ block: 'nearest' }), 400);
		return () => clearTimeout(t);
	});

	function go(e: MouseEvent, p: Place) {
		ui.mobileNav = false;
		e.preventDefault();
		open(p.href, e);
	}
</script>

{#snippet row(p: Place)}
	<a class="nav" class:active={p.on} aria-current={p.on ? 'page' : undefined} href={p.href} onclick={(e) => go(e, p)}>
		<p.icon size={15} strokeWidth={1.75} /><span class="truncate">{p.label}</span>
		{#if p.badge}<em class="badge"><span aria-hidden="true">{p.badge}</span><span class="sr-only">, {p.badge} {p.badgeLabel}</span></em>{/if}
	</a>
{/snippet}

<nav class="places" aria-label="Library" bind:this={list}>
	<button class="sec" aria-expanded={!prefs.sections.index} onclick={() => (prefs.sections.index = !prefs.sections.index)}>
		<ChevronRight size={11} class={prefs.sections.index ? '' : 'open'} /><span>Library</span>
	</button>
	{#if !prefs.sections.index}
		{#each places as p (p.key)}{@render row(p)}{/each}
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
	@media (forced-colors: active) { .nav.active { outline: 1px solid Highlight; outline-offset: -1px; } }
</style>
