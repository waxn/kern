<script lang="ts">
	import '../app.css';
	import { beforeNavigate, goto } from '$app/navigation';
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import AppShell from '#lib/components/AppShell.svelte';
	import { safeNext } from '#lib/state/session.svelte.ts';
	import { tabInfo } from '#lib/state/tabs.ts';
	import AuthForm from '#lib/auth/AuthForm.svelte';
	import Setup from '#lib/auth/Setup.svelte';
	import Landing from '#lib/landing/Landing.svelte';
	import Logo from '#lib/components/Logo.svelte';
	import { loadRemotePrefs, persistPrefs, prefs, resolvedTheme } from '#lib/state/prefs.svelte.ts';
	import { fitAccent, onAccent } from '#lib/state/accent.ts';
	import { loadSession, session } from '#lib/state/session.svelte.ts';
	import { elsewhere, moved, searchHref, surface } from '#lib/state/surface.ts';
	import { setFaviconPart } from '#lib/state/favicon.ts';
	import { partOf } from '#lib/state/parts.ts';
	import Homepage from '#lib/home/Homepage.svelte';
	import Rail from '#lib/components/Rail.svelte';

	let { children } = $props();
	let systemLight = $state(false);

	onMount(() => {
		loadSession();
		const mq = matchMedia('(prefers-color-scheme: light)');
		systemLight = mq.matches;
		const onChange = () => (systemLight = mq.matches);
		mq.addEventListener('change', onChange);
		return () => mq.removeEventListener('change', onChange);
	});

	// People who are not signed in see the system theme unless they picked one on the landing page.
	function publicTheme(): 'dark' | 'light' {
		try {
			const t = JSON.parse(localStorage.getItem('kern:prefs') ?? '{}').theme;
			if (t === 'dark' || t === 'light') return t;
		} catch {
			/* none stored */
		}
		return systemLight ? 'light' : 'dark';
	}

	$effect(() => {
		void systemLight;
		const root = document.documentElement;
		const signedIn = !!session.user;
		root.dataset.theme = signedIn ? resolvedTheme() : publicTheme();
		root.dataset.density = signedIn ? prefs.density : 'comfortable';
		root.dataset.font = signedIn ? prefs.font : 'sans';
		root.dataset.size = signedIn ? prefs.editorSize : 'medium';
		if (signedIn && prefs.accent) {
			// One pick, both themes: moved just far enough to read on every ground of this theme (the page,
			// the sidebar, cards and raised rows), since links and due counts sit on all of them.
			root.style.removeProperty('--accent');
			const cs = getComputedStyle(root);
			const grounds = ['--bg', '--bg-side', '--surface', '--surface-2'].map((v) => cs.getPropertyValue(v).trim());
			const accent = grounds.reduce((a, g) => fitAccent(a, g), prefs.accent);
			root.style.setProperty('--accent', accent);
			root.style.setProperty('--on-accent', onAccent(accent));
		} else {
			root.style.removeProperty('--accent');
			root.style.removeProperty('--on-accent');
		}
	});

	let path = $derived(page.url.pathname);
	// Your theme, accent and the rest follow you to every address (each keeps its own browser storage).
	let prefsFor: number | null = null;
	$effect(() => {
		const id = session.site?.user?.id ?? null;
		if (session.ready && id !== null && id !== prefsFor) {
			prefsFor = id;
			loadRemotePrefs();
		}
	});
	$effect(() => {
		if (session.site?.user) persistPrefs();
	});
	// Each service's own tab icon (favicon.ts); before the session is known, the page's own.
	$effect(() => {
		if (session.ready && session.site?.user) setFaviconPart(partOf(path));
	});
	let site = $derived(session.site);

	// Separate addresses: a page that belongs to another of Kern's addresses opens there, and on notes or
	// mail a visitor who isn't signed in signs in on the home address (backend/accounts/handoff.py).
	let away = $derived.by(() => {
		if (!session.ready || !site || site.needs_setup || session.unreachable) return null;
		const gone = moved(path, page.url.search, page.url.hash);
		if (gone) return gone;
		const here = surface();
		if (here === 'all') return null;
		if (!site.user && (here === 'notes' || here === 'mail'))
			return '/api/auth/start?' + new URLSearchParams({ next: path + page.url.search });
		if (!site.user) return null;
		return elsewhere(path, page.url.search, page.url.hash);
	});
	$effect(() => {
		if (away) location.replace(away);
	});
	beforeNavigate((nav) => {
		const to = nav.to?.url;
		if (!to || to.origin !== location.origin || !session.user) return;
		const there = elsewhere(to.pathname, to.search, to.hash);
		if (there) {
			nav.cancel();
			location.assign(there);
		}
	});

	// Which screen to show: setup, the app, or one of the public pages.
	let view = $derived.by(() => {
		if (!session.ready) return 'loading';
		if (!site) return 'down';
		if (site.needs_setup) return 'setup';
		if (away) return 'loading';
		if (site.user && surface() === 'home') return path === '/' ? 'home' : 'loading';
		if (site.user && path === '/home' && searchHref() === '/home') return 'home';
		if (site.user) return 'app';
		if (path === '/signup') return site.signup_mode === 'closed' ? 'login' : 'signup';
		if (path === '/login') return 'login';
		if (path === '/' && site.landing_enabled) return 'landing';
		return 'login';
	});

	// The window title names the screen, as the tab strip does: "Tasks · Kern".
	let ownTitle = $derived(view === 'app' && /^\/(mail(\/|$)|apps\/.)/.test(path));
	let title = $derived.by(() => {
		const name = site?.site_name || 'Kern';
		const screen = view === 'app' ? tabInfo(path).title : name;
		return screen === name ? name : `${screen} · ${name}`; // not "Kern · Kern" on an unknown route
	});

	// Signed in on a sign-in page: go home.
	$effect(() => {
		if (!site?.user || away || (path !== '/login' && path !== '/signup')) return;
		// Sent here by an app (/<slug>/…) that needs a Kern sign-in: go back to it with a full page load,
		// since the app is not part of this page.
		const next = safeNext(page.url.searchParams.get('next'));
		if (next) window.location.replace(next);
		else goto('/', { replaceState: true });
	});
</script>

<svelte:head>
	<!-- Mail and an app's page name the window themselves (unread count, app name). -->
	{#if !ownTitle}<title>{title}</title>{/if}
</svelte:head>

{#if view === 'app'}
	<AppShell {children} />
{:else if view === 'home'}
	<!-- The search page keeps the rail of parts on the left, like every other page (a phone has the launcher instead). -->
	<div class="home-shell" style:--join="var(--bg)">
		<Rail />
		<div class="home-main"><Homepage /></div>
	</div>
{:else if view === 'setup'}
	<Setup />
{:else if view === 'landing'}
	<Landing />
{:else if view === 'login' || view === 'signup'}
	<AuthForm mode={view} />
{:else if view === 'down'}
	<div class="splash">
		<Logo size={34} />
		<b>Cannot reach the Kern server</b>
		<span>Check that the backend container is running, then reload.</span>
		<button class="btn" onclick={() => loadSession()}>Retry</button>
	</div>
{:else}
	<div class="splash"><Logo size={34} /></div>
{/if}

<style>
	.splash { height: 100dvh; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; color: var(--text-2); text-align: center; padding: 20px; }
	.splash b { color: var(--text); font-weight: 600; }
	.home-shell { display: flex; height: 100dvh; background: var(--bg-rail); }
	.home-main { flex: 1; min-width: 0; overflow-y: auto; }
	@media (max-width: 760px) { .home-shell > :global(.rail) { display: none; } }
</style>
