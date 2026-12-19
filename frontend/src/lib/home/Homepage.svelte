<script lang="ts">
	// The home address (Settings → Server → Addresses): web search through Kern's own SearXNG, then the day
	// at a glance: clock, weather, today's tasks and events, and mail. Everything is asked of Kern
	// (/api/home/*, backend/home/views.py); the other parts open on their own addresses.
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import { AppWindow, ArrowUpRight, CalendarDays, Check, LogOut, Mail, MapPin, NotebookPen, Search, Settings, X } from '@lucide/svelte';
	import { api, ApiError } from '#lib/api.ts';
	import { logout, session } from '#lib/state/session.svelte.ts';
	import { addresses } from '#lib/state/surface.ts';
	import { describe } from './weather.ts';

	type Result = { url: string; title: string; content: string; engine: string; published: string | null; thumbnail: string | null };
	type Found = { results: Result[]; answers: string[]; suggestions: string[]; infobox: { title: string; content: string; url: string | null } | null };
	type Task = { id: string; title: string; due: string | null; priority: number; done: boolean };
	type Ev = { id: number; title: string; occurrence_start: string; all_day: boolean; location: string };
	type Weather = {
		place: { name: string } | null;
		current?: { temp: number; feels: number; code: number; wind: number; day: boolean };
		days?: { date: string; code: number; max: number; min: number; rain: number | null }[];
		units?: { temp: string; wind: string };
	};
	type MailDay = { connected: boolean; needs?: string; unread?: number; latest?: { threadId: number; from: string; subject: string; date: string }[]; scheduledToday?: number };

	const a = addresses();
	const name = $derived(session.site?.site_name || 'Kern');
	const user = $derived(session.user);

	// ----- clock
	let now = $state(new Date());
	onMount(() => {
		const t = setInterval(() => (now = new Date()), 1000 * 15);
		return () => clearInterval(t);
	});
	const hello = $derived(now.getHours() < 5 ? 'Good night' : now.getHours() < 12 ? 'Good morning' : now.getHours() < 18 ? 'Good afternoon' : 'Good evening');

	// ----- search (the query lives in the address: /?q=…, so back and reload work)
	const q = $derived(page.url.searchParams.get('q') ?? '');
	const category = $derived(page.url.searchParams.get('c') ?? 'general');
	let input = $state('');
	let found = $state<Found | null>(null);
	let searching = $state(false);
	let searchError = $state('');
	let searchEl = $state<HTMLInputElement>();
	$effect(() => {
		input = q;
		if (q) run(q, category);
		else found = null;
	});
	async function run(query: string, cat: string) {
		searching = true;
		searchError = '';
		try {
			found = await api.get<Found>(`/home/search?q=${encodeURIComponent(query)}&category=${encodeURIComponent(cat)}`);
		} catch (e) {
			found = null;
			searchError = e instanceof ApiError ? e.message : 'Search failed.';
		} finally {
			searching = false;
		}
	}
	function submit(e: Event) {
		e.preventDefault();
		const v = input.trim();
		if (!v) return goto('/');
		goto(`/?q=${encodeURIComponent(v)}${category !== 'general' ? `&c=${category}` : ''}`);
	}
	function pick(cat: string) {
		goto(`/?q=${encodeURIComponent(q)}${cat !== 'general' ? `&c=${cat}` : ''}`);
	}
	function host(u: string) {
		try {
			return new URL(u).host.replace(/^www\./, '');
		} catch {
			return u;
		}
	}
	function keydown(e: KeyboardEvent) {
		if (e.key === '/' && document.activeElement !== searchEl && !(e.target as HTMLElement)?.closest?.('input, textarea')) {
			e.preventDefault();
			searchEl?.focus();
		}
	}

	// ----- the day
	let today = $state<{ tasks: Task[]; events: Ev[] } | null>(null);
	let weather = $state<Weather | null>(null);
	let mail = $state<MailDay | null>(null);
	let placeInput = $state('');
	let placeEditing = $state(false);
	let placeError = $state('');

	async function loadDay() {
		const [t, w, m] = await Promise.allSettled([
			api.get<{ tasks: Task[]; events: Ev[] }>('/home/today'),
			api.get<Weather>('/home/weather'),
			api.get<MailDay>('/home/mail')
		]);
		if (t.status === 'fulfilled') today = t.value;
		if (w.status === 'fulfilled') weather = w.value;
		if (m.status === 'fulfilled') mail = m.value;
	}
	onMount(() => {
		loadDay();
		const t = setInterval(() => document.visibilityState === 'visible' && loadDay(), 5 * 60 * 1000);
		return () => clearInterval(t);
	});

	async function tick(t: Task) {
		today = today && { ...today, tasks: today.tasks.filter((x) => x.id !== t.id) };
		await api.post(`/home/tasks/${t.id}/done`, { done: true }).catch(loadDay);
	}
	async function setPlace(e: Event) {
		e.preventDefault();
		placeError = '';
		try {
			weather = await api.put<Weather>('/home/weather', { place: placeInput.trim() });
			placeEditing = false;
		} catch (err) {
			placeError = err instanceof ApiError ? err.message : 'Could not look that up.';
		}
	}

	const w = $derived(weather?.current ? describe(weather.current.code, weather.current.day) : null);
	const time = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
	const dayName = (iso: string) => new Date(iso + 'T12:00').toLocaleDateString([], { weekday: 'short' });
	const deg = (n: number | undefined) => (n == null ? '–' : `${Math.round(n)}°`);
	const CATS: [string, string][] = [['general', 'All'], ['news', 'News'], ['images', 'Images'], ['videos', 'Videos'], ['it', 'Tech'], ['science', 'Science']];
</script>

<svelte:window onkeydown={keydown} />
<svelte:head><title>{q ? `${q} · ${name}` : name}</title></svelte:head>

<div class="home" class:results={!!q}>
	<header>
		<nav aria-label="Kern">
			<a href={a.notes + '/'}><NotebookPen size={15} strokeWidth={1.75} />Notes</a>
			{#if session.site?.allow_mail !== false}<a href={a.mail + '/mail/inbox'}><Mail size={15} strokeWidth={1.75} />Mail</a>{/if}
			{#if session.site?.apps}<a href={a.notes + '/apps'}><AppWindow size={15} strokeWidth={1.75} />Apps</a>{/if}
		</nav>
		<div class="me">
			<a class="icon-btn" href={a.notes + '/settings'} title="Settings"><Settings size={16} strokeWidth={1.75} /></a>
			<button class="icon-btn" title="Sign out of {user?.username} everywhere" onclick={() => logout()}><LogOut size={16} strokeWidth={1.75} /></button>
		</div>
	</header>

	<main>
		{#if !q}
			<div class="hero">
				<div class="clock">{now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</div>
				<div class="date">{hello}{user ? `, ${user.username}` : ''} · {now.toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long' })}</div>
			</div>
		{/if}

		<form class="search" role="search" onsubmit={submit}>
			<Search size={18} strokeWidth={1.75} />
			<!-- svelte-ignore a11y_autofocus -->
			<input bind:this={searchEl} bind:value={input} type="search" name="q" placeholder="Search the web" aria-label="Search the web" autocomplete="off" autofocus={!q} />
			{#if input}<button type="button" class="clear" title="Clear" onclick={() => { input = ''; searchEl?.focus(); }}><X size={16} /></button>{/if}
		</form>

		{#if q}
			<div class="cats" role="tablist">
				{#each CATS as [c, label] (c)}<button role="tab" aria-selected={category === c} class:on={category === c} onclick={() => pick(c)}>{label}</button>{/each}
			</div>
			<section class="found" aria-busy={searching}>
				{#if searchError}
					<p class="note">{searchError}</p>
				{:else if searching && !found}
					<p class="note">Searching…</p>
				{:else if found}
					{#each found.answers as ans, i (i)}<div class="answer">{ans}</div>{/each}
					{#if found.infobox}
						<aside class="infobox"><b>{found.infobox.title}</b><p>{found.infobox.content}</p>
							{#if found.infobox.url}<a href={found.infobox.url} rel="noopener noreferrer" target="_blank">{host(found.infobox.url)}</a>{/if}</aside>
					{/if}
					{#if category === 'images'}
						<div class="grid">
							{#each found.results as r (r.url)}
								<a href={r.url} rel="noopener noreferrer" target="_blank" title={r.title}>
									{#if r.thumbnail}<img src={r.thumbnail} alt={r.title} loading="lazy" referrerpolicy="no-referrer" />{:else}<span>{r.title}</span>{/if}
								</a>
							{/each}
						</div>
					{:else}
						{#each found.results as r (r.url)}
							<article>
								<a class="where" href={r.url} rel="noopener noreferrer" target="_blank">{host(r.url)}{#if r.published} · {r.published.slice(0, 10)}{/if}</a>
								<a class="title" href={r.url} rel="noopener noreferrer" target="_blank">{r.title}</a>
								{#if r.content}<p>{r.content}</p>{/if}
							</article>
						{:else}
							<p class="note">Nothing found for “{q}”.</p>
						{/each}
					{/if}
					{#if found.suggestions.length}
						<div class="suggest"><span>Try</span>{#each found.suggestions as s (s)}<a href="/?q={encodeURIComponent(s)}">{s}</a>{/each}</div>
					{/if}
				{/if}
			</section>
		{:else}
			<div class="cards">
				<section class="card weather">
					<div class="card-head"><span><MapPin size={14} strokeWidth={1.75} />{weather?.place?.name ?? 'Weather'}</span>
						{#if weather?.place && !placeEditing}<button class="link" onclick={() => { placeEditing = true; placeInput = ''; }}>Change</button>{/if}</div>
					{#if weather?.place && weather.current && w && !placeEditing}
						{@const Icon = w.icon}
						<div class="now"><Icon size={40} strokeWidth={1.5} /><div><b>{deg(weather.current.temp)}</b><span>{w.text} · feels {deg(weather.current.feels)}</span></div></div>
						<div class="days">
							{#each weather.days ?? [] as d (d.date)}
								{@const D = describe(d.code).icon}
								<div><span>{dayName(d.date)}</span><D size={16} strokeWidth={1.75} /><span>{deg(d.max)} <i>{deg(d.min)}</i></span></div>
							{/each}
						</div>
					{:else}
						<form class="place" onsubmit={setPlace}>
							<input bind:value={placeInput} placeholder="Your town or city" aria-label="Town or city for the weather" />
							<button class="btn" type="submit" disabled={!placeInput.trim()}>Show weather</button>
							{#if weather?.place}<button class="btn" type="button" onclick={() => (placeEditing = false)}>Cancel</button>{/if}
						</form>
						{#if placeError}<p class="note err">{placeError}</p>{:else}<p class="note">Only the place is sent to Open-Meteo, never who asks.</p>{/if}
					{/if}
				</section>

				<section class="card">
					<div class="card-head"><span><CalendarDays size={14} strokeWidth={1.75} />Today</span><a class="link" href={a.notes + '/tasks'}>All tasks</a></div>
					{#if today}
						{#each today.events as e (e.id + e.occurrence_start)}
							<a class="row" href={a.notes + '/calendar'}><span class="t">{e.all_day ? 'All day' : time(e.occurrence_start)}</span><span class="truncate">{e.title}</span></a>
						{/each}
						{#each today.tasks as t (t.id)}
							<div class="row task"><button class="check" title="Mark done" aria-label="Mark {t.title} done" onclick={() => tick(t)}><Check size={12} /></button>
								<a class="truncate" href={a.notes + '/tasks'}>{t.title}</a>{#if t.due && t.due < now.toISOString().slice(0, 10)}<span class="late">overdue</span>{/if}</div>
						{/each}
						{#if !today.tasks.length && !today.events.length}<p class="note">Nothing due today.</p>{/if}
					{:else}
						<p class="note">…</p>
					{/if}
				</section>

				{#if session.site?.allow_mail !== false}
					<section class="card">
						<div class="card-head"><span><Mail size={14} strokeWidth={1.75} />Mail{#if mail?.connected} · {mail.unread ? `${mail.unread} unread` : 'all read'}{/if}</span>
							<a class="link" href={a.mail + '/mail/inbox'}>Inbox<ArrowUpRight size={12} /></a></div>
						{#if mail?.connected}
							{#each mail.latest ?? [] as m (m.threadId)}
								<a class="row" href="{a.mail}/mail/inbox/t/{m.threadId}"><span class="who truncate">{m.from}</span><span class="truncate subj">{m.subject || '(no subject)'}</span></a>
							{:else}
								<p class="note">Nothing new.</p>
							{/each}
							{#if mail.scheduledToday}<p class="note">{mail.scheduledToday} scheduled to send today.</p>{/if}
						{:else if mail?.needs === '2fa'}
							<p class="note">Mail needs two-factor sign-in. Turn it on in <a href={a.notes + '/settings?s=account'}>Settings → Account</a>.</p>
						{:else if mail?.needs === '2fa_session'}
							<p class="note">Sign out and in again with your authenticator code to see mail here.</p>
						{:else if mail}
							<p class="note">No mailbox connected yet. <a href={a.mail + '/settings?s=mail'}>Connect one</a>.</p>
						{/if}
					</section>
				{/if}
			</div>
		{/if}
	</main>
</div>

<style>
	.home { min-height: 100dvh; display: flex; flex-direction: column; background: var(--bg); color: var(--text); }
	header { display: flex; align-items: center; justify-content: space-between; padding: 14px 20px; gap: 12px; }
	nav { display: flex; gap: 4px; flex-wrap: wrap; }
	nav a { display: inline-flex; align-items: center; gap: 6px; padding: 6px 10px; border-radius: 8px; color: var(--text-2); font-size: 13.5px; }
	nav a:hover { background: var(--hover); color: var(--text); }
	.me { display: flex; gap: 4px; }
	main { width: min(720px, 100% - 32px); margin: 0 auto; padding-bottom: 64px; }
	.hero { text-align: center; margin: 9vh 0 26px; }
	.clock { font-size: clamp(44px, 9vw, 72px); font-weight: 300; letter-spacing: -0.03em; font-variant-numeric: tabular-nums; line-height: 1; }
	.date { margin-top: 10px; color: var(--text-2); font-size: 15px; }
	.search { display: flex; align-items: center; gap: 10px; height: 50px; padding: 0 16px; border: 1px solid var(--border-strong, var(--border)); border-radius: 25px; background: var(--surface, var(--bg)); color: var(--text-3); box-shadow: var(--shadow); }
	.search:focus-within { border-color: var(--accent); }
	.search input { flex: 1; min-width: 0; border: 0; outline: 0; background: none; font-size: 16px; color: var(--text); }
	.search input::-webkit-search-cancel-button { display: none; }
	.clear { color: var(--text-3); display: grid; place-items: center; }
	.results .search { margin-top: 8px; }
	.cats { display: flex; gap: 4px; margin: 14px 0 8px; overflow-x: auto; }
	.cats button { padding: 5px 12px; border-radius: 16px; font-size: 13px; color: var(--text-2); white-space: nowrap; }
	.cats button.on { background: var(--active, var(--hover)); color: var(--text); }
	.found article { padding: 12px 2px; }
	.found .where { display: block; font-size: 12.5px; color: var(--text-3); margin-bottom: 2px; }
	.found .title { font-size: 17px; color: var(--accent); }
	.found .title:hover { text-decoration: underline; }
	.found p { margin: 4px 0 0; color: var(--text-2); font-size: 14px; line-height: 1.5; }
	.answer, .infobox { padding: 12px 14px; border: 1px solid var(--border); border-radius: var(--radius); margin: 8px 0; background: var(--surface-2, var(--hover)); }
	.infobox p { font-size: 13.5px; }
	.infobox a { font-size: 12.5px; color: var(--accent); }
	.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 8px; margin-top: 8px; }
	.grid a { aspect-ratio: 4 / 3; border-radius: var(--radius-sm); overflow: hidden; background: var(--surface-2, var(--hover)); display: grid; place-items: center; font-size: 12px; color: var(--text-3); padding: 0; }
	.grid img { width: 100%; height: 100%; object-fit: cover; }
	.suggest { display: flex; flex-wrap: wrap; gap: 6px 12px; margin-top: 18px; font-size: 13.5px; }
	.suggest span { color: var(--text-3); }
	.suggest a { color: var(--accent); }
	.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin-top: 34px; }
	.card { border: 1px solid var(--border); border-radius: calc(var(--radius) + 4px); padding: 14px; background: var(--surface, var(--bg)); min-width: 0; }
	.card-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 10px; font-size: 12.5px; color: var(--text-3); }
	.card-head span { display: inline-flex; align-items: center; gap: 6px; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	.link { display: inline-flex; align-items: center; gap: 3px; font-size: 12.5px; color: var(--accent); white-space: nowrap; }
	.now { display: flex; align-items: center; gap: 12px; }
	.now b { display: block; font-size: 30px; font-weight: 500; line-height: 1.1; }
	.now span { font-size: 13px; color: var(--text-2); }
	.days { display: flex; justify-content: space-between; margin-top: 14px; font-size: 12px; color: var(--text-2); }
	.days div { display: flex; flex-direction: column; align-items: center; gap: 4px; }
	.days i { font-style: normal; color: var(--text-3); }
	.place { display: flex; gap: 6px; flex-wrap: wrap; }
	.place input { flex: 1; min-width: 120px; height: 30px; padding: 0 8px; border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--bg); color: var(--text); }
	.row { display: flex; align-items: center; gap: 8px; min-height: 30px; font-size: 13.5px; color: var(--text); border-radius: 6px; }
	a.row:hover, .row.task a:hover { color: var(--accent); }
	.row .t { color: var(--text-3); font-variant-numeric: tabular-nums; flex: none; width: 46px; font-size: 12.5px; }
	.row .who { flex: none; max-width: 40%; font-weight: 500; }
	.row .subj { color: var(--text-2); }
	.check { flex: none; width: 16px; height: 16px; border: 1.5px solid var(--border-strong, var(--border)); border-radius: 50%; display: grid; place-items: center; color: transparent; }
	.check:hover { border-color: var(--accent); color: var(--accent); }
	.late { margin-left: auto; font-size: 11.5px; color: var(--danger); flex: none; }
	.note { color: var(--text-3); font-size: 13px; margin: 6px 0 0; }
	.note a { color: var(--accent); }
	.err { color: var(--danger); }
	@media (max-width: 560px) { header { padding: 10px 12px; } .hero { margin-top: 5vh; } }
</style>
