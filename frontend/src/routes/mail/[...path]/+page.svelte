<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import MailApp from '#lib/mail/MailApp.svelte';

	// The calendar moved out of Mail into Notes; old links and bookmarks still arrive here.
	$effect(() => {
		if (page.url.pathname === '/mail/calendar') goto('/calendar', { replaceState: true });
	});
</script>

{#if page.url.pathname !== '/mail/calendar'}<MailApp url={page.url} />{/if}
