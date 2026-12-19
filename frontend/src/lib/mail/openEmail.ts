// A task's link back to the email it came from (mail/taskbridge.py): the
// server finds the conversation by Message-ID, which survives resyncs.
import { goto } from '$app/navigation';
import { api } from '#lib/api.ts';
import { open } from '#lib/state/tabs.ts';
import { ui } from '#lib/state/ui.svelte.ts';
import { addresses, surface } from '#lib/state/surface.ts';

export async function openEmail(key: string, e?: MouseEvent, replace = false) {
	// Separate addresses: only the mail address can look mail up, so let it (routes/mail/[...path]).
	const mail = addresses().mail;
	if (mail && surface() !== 'mail') {
		const url = `${mail}/mail/open?key=${encodeURIComponent(key)}`;
		if (e && (e.metaKey || e.ctrlKey || e.button === 1)) window.open(url, '_blank', 'noopener');
		else location.assign(url);
		return;
	}
	try {
		const r = await api.get<{ threadId: number }>(`/mail/open?key=${encodeURIComponent(key)}`);
		if (replace) await goto(`/mail/all/t/${r.threadId}`, { replaceState: true });
		else open(`/mail/all/t/${r.threadId}`, e);
	} catch (err) {
		ui.error(err);
	}
}
