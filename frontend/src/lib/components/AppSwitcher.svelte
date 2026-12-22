<script lang="ts">
	// The app switcher: one button in every service's top bar that opens a grid of Kern's services
	// (Search, Notes, Mail, Files, Calendar, Apps). It follows the menu-button pattern of the WAI-ARIA
	// Authoring Practices: Enter, Space or a click opens it, the arrow keys move between tiles, Escape
	// closes it and puts focus back on the button, and the current service is marked aria-current.
	import { LayoutGrid } from '@lucide/svelte';
	import { page } from '$app/state';
	import { tick } from 'svelte';
	import Logo from './Logo.svelte';
	import PartMark from './PartMark.svelte';
	import { mailToday, refreshMailToday } from '#lib/mail/badge.svelte.js';
	import { session } from '#lib/state/session.svelte.ts';
	import { prefs } from '#lib/state/prefs.svelte.ts';
	import { ui } from '#lib/state/ui.svelte.ts';
	import { partOf, services } from '#lib/state/parts.ts';

	/** inBar: in a page's own top bar (Mail, Files, Calendar), where it steps aside while the sidebar,
	 *  which has one of its own at the top, is showing. */
	let { align = 'right', inBar = false }: { align?: 'left' | 'right'; inBar?: boolean } = $props();
	// Calendar and Files show no sidebar on a desktop (AppShell, ownApp): their bar keeps the switcher.
	const ownApp = $derived(page.url.pathname === '/calendar' || page.url.pathname === '/files');
	const aside = $derived(inBar && prefs.sidebarOpen && !ui.focusMode && !ownApp);
	let open = $state(false);
	let btn = $state<HTMLButtonElement>();
	let panel = $state<HTMLDivElement>();
	const list = $derived(open ? services() : []);
	const here = $derived(partOf(page.url.pathname));
	const unread = $derived((mailToday as { data?: { unread?: number } }).data?.unread ?? 0);
	// Unread mail shows on the button too, so new mail is noticed from Notes (as the old Notes | Mail switch did).
	const showDot = $derived(!!unread && here !== 'mail' && session.site?.allow_mail !== false);
	const COLS = 3;

	async function toggle() {
		open = !open;
		if (open) {
			if (session.site?.allow_mail !== false && here !== 'mail') refreshMailToday();
			await tick();
			(panel?.querySelector<HTMLElement>('[aria-current="page"]') ?? panel?.querySelector<HTMLElement>('a'))?.focus();
		}
	}
	function close(refocus = true) {
		open = false;
		if (refocus) btn?.focus();
	}
	function keys(e: KeyboardEvent) {
		const tiles = [...(panel?.querySelectorAll<HTMLAnchorElement>('a.tile') ?? [])];
		const i = tiles.indexOf(document.activeElement as HTMLAnchorElement);
		const to = (n: number) => { e.preventDefault(); tiles[(n + tiles.length) % tiles.length]?.focus(); };
		if (e.key === 'Escape') { e.preventDefault(); close(); }
		else if (e.key === 'ArrowRight') to(i + 1);
		else if (e.key === 'ArrowLeft') to(i - 1);
		else if (e.key === 'ArrowDown') to(Math.min(i + COLS, tiles.length - 1));
		else if (e.key === 'ArrowUp') to(Math.max(i - COLS, 0));
		else if (e.key === 'Home') to(0);
		else if (e.key === 'End') to(tiles.length - 1);
		else if (e.key === 'Tab') close(false);
	}
	function outside(e: PointerEvent) {
		if (open && !panel?.contains(e.target as Node) && !btn?.contains(e.target as Node)) close(false);
	}
</script>

<svelte:window onpointerdown={outside} />

<div class="switcher" class:aside>
	<button bind:this={btn} class="icon-btn trigger" class:on={open} title="Kern apps" aria-label="Kern apps{showDot ? ` · ${unread} unread mail` : ''}" aria-haspopup="dialog" aria-expanded={open} onclick={toggle}>
		<LayoutGrid size={17} strokeWidth={1.9} />
		{#if showDot}<i class="dot on-trigger" aria-hidden="true"></i>{/if}
	</button>
	{#if open}
		<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
		<div bind:this={panel} class="panel {align}" role="dialog" aria-label="Kern apps" tabindex="-1" onkeydown={keys}>
			<div class="head"><Logo size={18} /><span class="truncate">{session.site?.site_name || 'Kern'}</span></div>
			<nav class="grid" aria-label="Services">
				{#each list as s (s.key)}
					<a class="tile" href={s.href} title={s.hint} aria-current={s.key === here ? 'page' : undefined} onclick={() => (open = false)}>
						<span class="m"><PartMark part={s.key} size={40} />{#if s.key === 'mail' && unread && here !== 'mail'}<i class="dot" aria-label="{unread} unread"></i>{/if}</span>
						<span class="l">{s.label}</span>
					</a>
				{/each}
			</nav>
		</div>
	{/if}
</div>

<style>
	.switcher { position: relative; flex: none; }
	.switcher.aside { display: none; }
	@media (max-width: 760px) { .switcher.aside { display: block; } }
	.trigger { position: relative; width: 36px; height: 36px; border-radius: var(--r-sm); color: var(--text-2); }
	.trigger.on, .trigger:hover { color: var(--text); background: var(--hover); }
	.panel { position: absolute; top: calc(100% + 6px); z-index: 60; width: 292px; padding: 10px 10px 12px; border-radius: var(--r-lg); background: var(--surface); box-shadow: var(--shadow); outline: none;
		animation: pop 0.14s var(--ease, ease-out); }
	.panel.right { right: 0; transform-origin: top right; }
	.panel.left { left: 0; transform-origin: top left; }
	.head { display: flex; align-items: center; gap: 8px; padding: 4px 8px 10px; font-size: 13px; font-weight: 600; color: var(--text-2); }
	.grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 2px; }
	.tile { display: flex; flex-direction: column; align-items: center; gap: 7px; padding: 12px 4px 10px; border-radius: var(--r-md); color: var(--text); text-decoration: none; font-size: 12.5px; outline: none; }
	.tile:hover, .tile:focus-visible { background: var(--hover); }
	.tile:focus-visible { box-shadow: inset 0 0 0 2px var(--accent); }
	.tile[aria-current='page'] { background: var(--active); }
	.tile[aria-current='page'] .l { font-weight: 600; }
	.m { position: relative; display: inline-grid; }
	.dot { position: absolute; top: -2px; right: -2px; width: 10px; height: 10px; border-radius: 50%; background: var(--accent); box-shadow: 0 0 0 2px var(--surface); }
	.dot.on-trigger { top: 5px; right: 5px; width: 8px; height: 8px; box-shadow: 0 0 0 2px var(--bg-side); }
	@keyframes pop { from { opacity: 0; transform: scale(0.96); } }
	@media (prefers-reduced-motion: reduce) { .panel { animation: none; } }
	@media (max-width: 400px) { .panel { width: min(292px, calc(100vw - 24px)); } }
</style>
