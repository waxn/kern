<script lang="ts">
	// A service's mark: its icon on a soft tile of its own hue (--part-* in app.css). Calendar shows
	// today's date instead of an icon, as a desk calendar does.
	import { AppWindow, FolderOpen, Mail, NotebookPen, Search } from '@lucide/svelte';
	import type { PartKey } from '#lib/state/parts.ts';

	let { part, size = 28 }: { part: PartKey; size?: number } = $props();
	const ICON = { search: Search, notes: NotebookPen, mail: Mail, files: FolderOpen, apps: AppWindow, calendar: null };
	const Icon = $derived(ICON[part]);
	const day = new Date().getDate();
</script>

<span class="mark" style="--h: var(--part-{part}); --s: {size}px" aria-hidden="true">
	{#if Icon}<Icon size={Math.round(size * 0.56)} strokeWidth={2} />{:else}<b>{day}</b>{/if}
</span>

<style>
	.mark { flex: none; display: inline-grid; place-items: center; width: var(--s); height: var(--s); border-radius: calc(var(--s) * 0.3); color: var(--h);
		background: color-mix(in srgb, var(--h) 15%, transparent); box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--h) 22%, transparent); }
	b { font-size: calc(var(--s) * 0.46); font-weight: 700; line-height: 1; font-variant-numeric: tabular-nums; letter-spacing: -0.02em; }
</style>
