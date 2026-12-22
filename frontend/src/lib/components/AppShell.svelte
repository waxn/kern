<script lang="ts">
	import { afterNavigate } from '$app/navigation';
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import { newPage } from '#lib/actions.ts';
	import ConfirmDialog from '#lib/components/ConfirmDialog.svelte';
	import ContextMenu from '#lib/components/ContextMenu.svelte';
	import SearchModal from '#lib/components/SearchModal.svelte';
	import Rail from '#lib/components/Rail.svelte';
	import Sidebar from '#lib/components/Sidebar.svelte';
	import TabBar from '#lib/components/TabBar.svelte';
	import TabCorner from '#lib/components/TabCorner.svelte';
	import MailSide from '#lib/mail/MailSide.svelte';
	import MailSearch from '#lib/mail/components/MailSearch.svelte';
	import { openMailSearch, ui as mailUi } from '#lib/mail/state.svelte.js';
	import { modeFor, switchMode, trackMode } from '#lib/state/mode.ts';
	import Toasts from '#lib/components/Toasts.svelte';
	import { ai } from '#lib/ai/ai.svelte.ts';
	import MediaPlayer from '#lib/files/MediaPlayer.svelte';
	import { flushAll, syncPending } from '#lib/editor/doc.svelte.ts';
	import { CloudOff } from '@lucide/svelte';
	import { counts } from '#lib/learn/util.svelte.ts';
	import { comboOf, prefs, shortcut } from '#lib/state/prefs.svelte.ts';
	import { closeTab, syncTabs } from '#lib/state/tabs.ts';
	import { ui } from '#lib/state/ui.svelte.ts';
	import { ws } from '#lib/state/workspace.svelte.ts';
	import { mod } from '#lib/util.ts';
	import { goto } from '$app/navigation';
	import { surface } from '#lib/state/surface.ts';

	let { children } = $props();

	// The mail address only has mail: no pages, tasks or counts to load (they live on the notes address).
	const notesHere = surface() !== 'mail';

	onMount(() => {
		if (notesHere) {
			ws.load().catch(() => {});
			counts.load();
			syncPending();
		}
		const onFocus = () => notesHere && counts.refresh();
		const onOnline = () => {
			ws.offline = false;
			if (!notesHere) return;
			ws.load().catch(() => {});
			syncPending();
			counts.refresh();
		};
		const onOffline = () => (ws.offline = true);
		// Save before the tab closes; edits also stay on this device until confirmed.
		const onHide = () => flushAll(true);
		const onVisibility = () => document.visibilityState === 'hidden' && flushAll(true);
		addEventListener('focus', onFocus);
		addEventListener('online', onOnline);
		addEventListener('offline', onOffline);
		addEventListener('pagehide', onHide);
		addEventListener('beforeunload', onHide);
		document.addEventListener('visibilitychange', onVisibility);
		if (!navigator.onLine) ws.offline = true;
		// While offline, check every few seconds whether the server is reachable again.
		const probe = setInterval(async () => {
			if (!ws.offline) return;
			try {
				const r = await fetch('/api/health', { cache: 'no-store' });
				if (r.ok) onOnline();
			} catch {
				/* still offline */
			}
		}, 4000);
		return () => {
			removeEventListener('focus', onFocus);
			removeEventListener('online', onOnline);
			removeEventListener('offline', onOffline);
			removeEventListener('pagehide', onHide);
			removeEventListener('beforeunload', onHide);
			document.removeEventListener('visibilitychange', onVisibility);
			clearInterval(probe);
		};
	});


	afterNavigate(() => {
		syncTabs(page.url.pathname);
		trackMode(page.url.pathname, page.url.search);
	});

	const path = $derived(page.url.pathname);
	const mode = $derived(modeFor(path));
	// Pages with their own header put the corner control there (DocView, mail's top bar).
	// Mail draws its own top bar (with this corner in it) on every mail page.
	// Calendar and Files are services of their own (own top bar, own panel, the app switcher), like Google's:
	// no Notes sidebar beside them on a desktop. On a phone the menu still opens it.
	// Git, Apps and Web are tools of their own too: the rail beside them, not the Notes page tree.
	const canvasApp = $derived(path === '/calendar' || path === '/files');
	const ownApp = $derived(canvasApp || path === '/web' || path === '/git' || path.startsWith('/git/') || path === '/apps' || path.startsWith('/apps/'));
	const ownHeader = $derived(path === '/graph' || path.startsWith('/doc/') || path === '/mail' || path.startsWith('/mail/') || path === '/files' || path === '/calendar');
	const showTabs = $derived(prefs.tabs.length > 1);
	// What is to the rail's right, so its current part joins it: the sidebar's ground, also on Calendar
	// and Files (their own canvas is that ground), or the page when there is no sidebar beside it.
	const joinGround = $derived(canvasApp || (!ownApp && prefs.sidebarOpen) ? 'var(--bg-side)' : 'var(--bg)');

	function skipToMain(e: MouseEvent) {
		e.preventDefault();
		// Focus the page itself: the next Tab goes to its first control.
		document.getElementById('main')?.focus();
	}

	function hasTextSelection(): boolean {
		const s = getSelection();
		return !!s && !s.isCollapsed && !!(s.anchorNode?.parentElement?.closest('[contenteditable]'));
	}

	function run0(fn: () => void) {
		fn();
	}

	function keydown(e: KeyboardEvent) {
		if (e.defaultPrevented || ui.capturingShortcut) return;
		if (e.key === 'Escape' && ui.focusMode && !ui.searchOpen && !ui.menu) return run0(() => (ui.focusMode = false));
		const combo = comboOf(e);
		const inText = !!(e.target as HTMLElement)?.closest?.('input, textarea, [contenteditable]');
		const is = (action: string) => shortcut(action) === combo;
		const run = (fn: () => void) => {
			e.preventDefault();
			fn();
		};
		// In Mail mode the same keys search mail (the sidebar's Search row is in the same place).
		const toggleSearch = () =>
			mode === 'mail'
				? mailUi.search.open ? (mailUi.search.open = false) : openMailSearch()
				: ui.searchOpen ? (ui.searchOpen = false) : ui.openSearch();
		if (is('search') && !(combo === 'Mod+K' && hasTextSelection())) return run(toggleSearch);
		if (combo === 'Mod+P') return run(toggleSearch);
		// On a Mac, Option+letter types a character (Option+N is ñ, Option+] a quote): leave those to the text field.
		if (inText && e.altKey && !e.metaKey && !e.ctrlKey && /Mac|iPhone|iPad/.test(navigator.platform)) return;
		// Works while typing too: it is meant to be summoned from inside a page.
		if (is('intelligence')) return run(() => (ai.popupOpen = !ai.popupOpen));
		if (is('toggleSidebar')) return run(() => (prefs.sidebarOpen = !prefs.sidebarOpen));
		if (is('togglePanel')) return run(() => (prefs.panelOpen = !prefs.panelOpen));
		if (is('newPage')) return run(() => newPage());
		if (is('closeTab')) return run(() => closeTab(prefs.activeTab));
		if ((is('nextTab') || is('prevTab')) && prefs.tabs.length > 1)
			return run(() => {
				const n = prefs.tabs.length;
				prefs.activeTab = (prefs.activeTab + (is('nextTab') ? 1 : n - 1)) % n;
				goto(prefs.tabs[prefs.activeTab]);
			});
		if (inText) return; // the rest would clash with typing
		if (is('tasks')) return run(() => goto('/tasks'));
		if (is('mail')) return run(() => switchMode(mode === 'mail' ? 'notes' : 'mail'));
		if (is('review')) return run(() => goto('/review'));
		if (is('home')) return run(() => goto('/'));
	}
</script>

<svelte:window onkeydown={keydown} />

<!-- First stop for the keyboard: past the rail and the sidebar to the page (WCAG 2.4.1). -->
<a class="skip" href="#main" onclick={skipToMain}>Skip to content</a>
<div class="app" class:own-app={ownApp} class:side-closed={!prefs.sidebarOpen || ui.focusMode} class:focus={ui.focusMode} class:mobile-nav={ui.mobileNav}>
	<!-- The rail and the sidebar of the part you are in; together the drawer on a phone. -->
	<div class="nav" style:--join={joinGround}>
		{#if !ui.focusMode}<Rail />{/if}
		<div class="side">{#if mode === 'mail'}<MailSide />{:else}<Sidebar />{/if}</div>
	</div>
	<!-- svelte-ignore a11y_no_static_element_interactions a11y_click_events_have_key_events -->
	<div class="scrim" onclick={() => (ui.mobileNav = false)}></div>
	<main id="main" tabindex="-1">
		{#if !ui.focusMode && showTabs}<TabBar />{/if}
		{#if ws.offline && !ui.focusMode}
			<div class="offline" role="status"><CloudOff size={14} />You're offline. Pages you've opened before are available, and your edits are kept on this device until you reconnect.</div>
		{/if}
		<div class="content">
			{#if !ui.focusMode && !showTabs && !ownHeader}<div class="corner-float"><TabCorner /></div>{/if}
			{#if ws.offline && !Object.keys(ws.docs).length}
				<div class="page"><div class="empty"><b>Cannot reach the Kern server</b>Check that the backend container is running, then reload.
					<div style="margin-top:12px"><button class="btn" onclick={() => ws.load().catch(() => {})}>Retry</button></div></div></div>
			{:else}
				{@render children()}
			{/if}
		</div>
	</main>
</div>

<SearchModal />
<MailSearch />
<ContextMenu />
<ConfirmDialog />
<!-- These open on demand, so their code loads the first time they open, not with the app. -->
{#if ui.cardEditor}{#await import('#lib/learn/CardEditor.svelte') then { default: CardEditor }}<CardEditor />{/await}{/if}
{#if ai.popupOpen}{#await import('#lib/ai/IntelPopup.svelte') then { default: IntelPopup }}<IntelPopup />{/await}{/if}
{#if ui.preview}
	{#key ui.preview}{#await import('#lib/components/FilePreview.svelte') then { default: FilePreview }}<FilePreview file={ui.preview.file} onchange={ui.preview.onchange} onclose={() => (ui.preview = ui.preview?.back ?? null)} />{/await}{/key}
{/if}
<MediaPlayer />
<Toasts />

<style>
	.app { display: flex; height: 100dvh; }
	.nav { flex: none; display: flex; height: 100%; }
	.side { flex: none; height: 100%; transition: margin-left 0.18s var(--ease); }
	.side-closed .side { display: none; }
	.own-app .side { display: none; }
	.focus .side { display: none !important; }
	main { flex: 1; min-width: 0; display: flex; flex-direction: column; }
	main:focus { outline: none; }
	.skip { position: fixed; z-index: 1000; top: 8px; left: 8px; padding: 8px 12px; border-radius: var(--r-sm); background: var(--surface); color: var(--text); box-shadow: var(--shadow); text-decoration: none; transform: translateY(-200%); }
	.skip:focus { transform: none; outline: 2px solid var(--accent); outline-offset: 2px; }
	.content { flex: 1; min-height: 0; position: relative; }
	.offline { flex: none; display: flex; align-items: center; gap: 8px; padding: 6px 14px; font-size: 12.5px; color: var(--text); background: color-mix(in srgb, var(--c-orange) 18%, var(--bg)); border-bottom: 1px solid var(--border); }
	.scrim { display: none; }
	.corner-float { position: absolute; z-index: 20; top: 6px; left: 10px; max-width: calc(100% - 20px); padding: 1px 2px; border-radius: var(--radius); background: color-mix(in srgb, var(--bg) 82%, transparent); backdrop-filter: blur(6px); }
	@media (max-width: 760px) {
		.nav { position: fixed; z-index: 700; inset: 0 auto 0 0; transform: translateX(-102%); transition: transform 0.2s var(--ease); box-shadow: var(--shadow); }
		.side, .side-closed .side, .own-app .side { display: block; }
		.side :global(.sidebar), .side :global(.mail-side) { width: min(280px, calc(92vw - 64px)) !important; }
		.mobile-nav .nav { transform: none; }
		.mobile-nav .scrim { display: block; position: fixed; inset: 0; z-index: 699; background: rgba(0, 0, 0, 0.45); animation: fade 0.15s; }
	}
</style>
