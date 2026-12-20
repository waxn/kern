<script lang="ts">
	// A service's mark: the same drawing as its browser tab icon (lib/state/favicon.ts), so the app
	// switcher, each service's sidebar head and the tab bar show one family. Calendar shows today's date.
	import type { PartKey } from '#lib/state/parts.ts';
	import { faviconSvg } from '#lib/state/favicon.ts';

	let { part, size = 28 }: { part: PartKey; size?: number } = $props();
	const svg = $derived(faviconSvg(part));
</script>

<span class="mark" style="--s: {size}px" aria-hidden="true">{@html svg}</span>

<style>
	.mark { flex: none; display: inline-block; width: var(--s); height: var(--s); line-height: 0; }
	.mark :global(svg) { width: 100%; height: 100%; display: block; }
</style>
