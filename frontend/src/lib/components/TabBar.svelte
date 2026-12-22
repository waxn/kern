<script lang="ts">
	import { FileText, Menu, PanelLeft, Plus, X } from '@lucide/svelte';
	import { goto } from '$app/navigation';
	import { newPage } from '#lib/actions.ts';
	import { prefs } from '#lib/state/prefs.svelte.ts';
	import { closeTab, tabInfo } from '#lib/state/tabs.ts';
	import { partOf } from '#lib/state/parts.ts';
	import { ui } from '#lib/state/ui.svelte.ts';
	import { modKey } from '#lib/util.ts';
</script>

<div class="tabbar">
	<button class="icon-btn mobile-only" title="Menu" onclick={() => (ui.mobileNav = true)}><Menu size={16} /></button>
	{#if !prefs.sidebarOpen}
		<button class="icon-btn desktop-only" title="Show sidebar ({modKey}+\)" onclick={() => (prefs.sidebarOpen = true)}>
			<PanelLeft size={15} />
		</button>
	{/if}
	<div class="tabs" role="tablist">
		{#each prefs.tabs as path, i (path)}
			{@const info = tabInfo(path)}
			<!-- svelte-ignore a11y_click_events_have_key_events -->
			<div class="tab" class:active={i === prefs.activeTab} role="tab" tabindex="0" aria-selected={i === prefs.activeTab}
				title={info.title} style:--part="var(--part-{partOf(path)})"
				onclick={() => { prefs.activeTab = i; goto(path); }}
				onauxclick={(e) => { if (e.button === 1) { e.preventDefault(); closeTab(i); } }}>
				<i class="tick" aria-hidden="true"></i>
				{#if info.icon}<span class="ico">{info.icon}</span>{:else if path.startsWith('/doc/')}<FileText size={13} strokeWidth={1.75} />{/if}
				<span class="truncate">{info.title}</span>
				<button class="close" title="Close tab (Alt+W)" onclick={(e) => { e.stopPropagation(); closeTab(i); }}><X size={12} /></button>
			</div>
		{/each}
		<button class="icon-btn new" title="New page in new tab" onclick={() => newPage(null, true)}><Plus size={14} /></button>
	</div>
</div>

<style>
	/* Index tabs, like the cut tabs down a field book's edge: the open one takes the page's colour, joins the
	   page through the bar's bottom rule, and carries the level line on its top edge. Each tab has a
	   small tick in its service's colour, so a Mail tab among Notes tabs shows which it is. */
	.tabbar { flex: none; display: flex; align-items: flex-end; gap: 4px; height: 36px; padding: 0 8px; border-bottom: 1px solid var(--border); background: var(--bg-side); user-select: none; }
	.tabbar > .icon-btn { align-self: center; }
	.tabs { flex: 1; min-width: 0; display: flex; align-items: flex-end; height: 100%; overflow-x: auto; scrollbar-width: none; }
	.tab { position: relative; flex: 0 1 200px; min-width: 76px; display: flex; align-items: center; gap: 7px; height: 31px; padding: 0 4px 0 10px; border-radius: var(--r-sm) var(--r-sm) 0 0; color: var(--text-3); cursor: pointer; transition: background 0.12s var(--ease), color 0.12s var(--ease); }
	.tab + .tab::before { content: ''; position: absolute; left: 0; top: 9px; bottom: 9px; width: 1px; background: var(--border-strong); }
	.tab:hover { background: var(--hover); color: var(--text-2); }
	.tab.active { height: 32px; margin-bottom: -1px; background: var(--bg); color: var(--text); box-shadow: inset 0 var(--level-w) 0 var(--level), inset 1px 0 0 var(--border), inset -1px 0 0 var(--border); }
	.tab.active::before, .tab.active + .tab::before { display: none; }
	.tab:focus-visible { outline-offset: -2px; }
	.tick { flex: none; width: 6px; height: 6px; border-radius: 1px; background: var(--part); }
	.tab .truncate { flex: 1; }
	.ico { font-size: 13px; line-height: 1; }
	.close { flex: none; width: 18px; height: 18px; display: grid; place-items: center; border-radius: var(--r-xs); color: var(--text-3); opacity: 0; }
	.tab:hover .close, .tab.active .close, .tab:focus-within .close { opacity: 1; }
	.close:hover { background: var(--active); color: var(--text); }
	.new { flex: none; margin: 0 0 3px 4px; }
	.mobile-only { display: none; }
	@media (max-width: 760px) {
		.mobile-only { display: inline-grid; }
		.desktop-only { display: none; }
		.tab { flex-basis: 140px; }
	}
</style>
