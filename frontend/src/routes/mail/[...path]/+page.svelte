<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import MailApp from '#lib/mail/MailApp.svelte';
	import { openEmail } from '#lib/mail/openEmail.ts';

	// The calendar moved out of Mail into Notes; old links and bookmarks still arrive here.
	$effect(() => {
		if (page.url.pathname === '/mail/calendar') goto('/calendar', { replaceState: true });
		// A task's link to its email, from the notes address (lib/mail/openEmail.ts).
		const key = page.url.pathname === '/mail/open' ? page.url.searchParams.get('key') : null;
		if (key) openEmail(key, undefined, true);
	});
</script>

{#if page.url.pathname !== '/mail/calendar' && page.url.pathname !== '/mail/open'}<MailApp url={page.url} />{/if}
