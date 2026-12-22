<script lang="ts">
	// The search page on Kern's own address (one address, apps apart): the layout draws it full-page
	// (routes/+layout.svelte, view "home"). Where it lives elsewhere, or nowhere, this goes to the start page.
	import { goto } from '$app/navigation';
	import { searchHref } from '#lib/state/surface.ts';

	$effect(() => {
		if (searchHref() !== '/home') goto('/', { replaceState: true });
	});
</script>
