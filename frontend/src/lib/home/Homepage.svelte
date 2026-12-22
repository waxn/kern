<script lang="ts">
	// The home address (Settings → Server → Addresses): a start page for web search through Kern's own
	// SearXNG, with the day at a glance under it (the agenda, weather and mail). Everything is asked of
	// Kern (/api/home/*, backend/home/views.py); the other services open on their own addresses.
	//
	// Search follows the usual results-page layout: the box at the top, category tabs under it, one
	// left-aligned column of results about 650px wide (a comfortable line for snippets), and answers or an
	// infobox beside it on a wide screen. j and k move between results, Enter opens one, / goes to the box.
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { onMount, tick } from 'svelte';
	import { ArrowUpRight, Check, ChevronDown, ChevronRight, LogOut, MapPin, Package, Search, Settings, X } from '@lucide/svelte';
	import { api, ApiError } from '#lib/api.ts';
	import AppSwitcher from '#lib/components/AppSwitcher.svelte';
	import PartMark from '#lib/components/PartMark.svelte';
	import { logout, session } from '#lib/state/session.svelte.ts';
	import { addresses, surface } from '#lib/state/surface.ts';
	import { describe } from './weather.ts';
	import { crumbs, host, hueOf, until } from './present.ts';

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
	type Parcel = { id: number; carrierName: string; statusLabel: string; expectedText: string; threadId: number | null; hidden: boolean };
	type MailDay = { connected: boolean; needs?: string; unread?: number; latest?: { threadId: number; from: string; subject: string; date: string }[]; packages?: Parcel[]; scheduledToday?: number };

	// Its own start page on the home address; /home on Kern's own address (one address, apps apart).
	const a = addresses();
	const root = surface() === 'home' ? '/' : '/home';
	const notesAt = a.notes ?? '';
	const mailAt = a.mail ?? '';
	const name = $derived(session.site?.site_name || 'Kern');
	const user = $derived(session.user);

	// ----- clock
	let now = $state(new Date());
	onMount(() => {
		const t = setInterval(() => (now = new Date()), 1000 * 15);
		return () => clearInterval(t);
	});
	const hello = $derived(now.getHours() < 5 ? 'Good night' : now.getHours() < 12 ? 'Good morning' : now.getHours() < 18 ? 'Good afternoon' : 'Good evening');

	// ----- search (the query lives in the address: /?q=…&c=…, so back and reload work)
	const q = $derived(page.url.searchParams.get('q') ?? '');
	const category = $derived(page.url.searchParams.get('c') ?? 'general');
	let input = $state('');
	let found = $state<Found | null>(null);
	let pageNo = $state(1);
	let more = $state(true);
	let searching = $state(false);
	let searchError = $state('');
	let searchEl = $state<HTMLInputElement>();
	let active = $state(-1); // the result j/k has moved to
	let listEl = $state<HTMLElement>();
	$effect(() => {
		input = q;
		active = -1;
		if (q) run(q, category, 1);
		else found = null;
	});
	async function run(query: string, cat: string, n: number) {
		searching = true;
		searchError = '';
		if (n === 1) found = null;
		try {
			const r = await api.get<Found>(`/home/search?q=${encodeURIComponent(query)}&category=${encodeURIComponent(cat)}&page=${n}`);
			if (query !== q || cat !== category) return; // a newer search took over
			if (n > 1 && found) {
				const seen = new Set(found.results.map((x) => x.url));
				found = { ...found, results: [...found.results, ...r.results.filter((x) => !seen.has(x.url))] };
			} else found = r;
			pageNo = n;
			more = r.results.length > 0 && n < 20;
		} catch (e) {
			searchError = e instanceof ApiError ? e.message : 'Search failed.';
		} finally {
			searching = false;
		}
	}
	function submit(e: Event) {
		e.preventDefault();
		const v = input.trim();
		searchEl?.blur();
		if (!v) return goto(root);
		goto(href(v));
	}
	function href(query: string, cat = category) {
		return `${root}?q=${encodeURIComponent(query)}${cat !== 'general' ? `&c=${cat}` : ''}`;
	}
	async function move(by: number) {
		const n = found?.results.length ?? 0;
		if (!n) return;
		active = Math.max(0, Math.min(n - 1, active + by));
		await tick();
		const el = listEl?.querySelectorAll<HTMLElement>('[data-result]')[active];
		el?.scrollIntoView({ block: 'nearest' });
		(el?.matches('a') ? (el as HTMLAnchorElement) : el?.querySelector<HTMLAnchorElement>('a.title'))?.focus({ preventScroll: true });
	}
	function keydown(e: KeyboardEvent) {
		const typing = (e.target as HTMLElement)?.closest?.('input, textarea, select');
		if (e.metaKey || e.ctrlKey || e.altKey) return;
		if (e.key === 'Escape' && typing) return (e.target as HTMLElement).blur();
		if (typing) return;
		if (e.key === '/') {
			e.preventDefault();
			searchEl?.focus();
			searchEl?.select();
		} else if (q && (e.key === 'j' || e.key === 'k')) {
			e.preventDefault();
			move(e.key === 'j' ? 1 : -1);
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
		else if (!weather) weather = { place: null };
		if (m.status === 'fulfilled') mail = m.value;
	}
	onMount(() => {
		loadDay();
		const t = setInterval(() => document.visibilityState === 'visible' && loadDay(), 5 * 60 * 1000);
		return () => clearInterval(t);
	});

	async function tickTask(t: Task) {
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

	// The agenda: all-day events first, then timed ones in order; the next one still to come is marked.
	const allDay = $derived(today?.events.filter((e) => e.all_day) ?? []);
	const timed = $derived((today?.events.filter((e) => !e.all_day) ?? []).slice().sort((x, y) => (x.occurrence_start < y.occurrence_start ? -1 : 1)));
	const nextAt = $derived(timed.find((e) => new Date(e.occurrence_start).getTime() > now.getTime() - 60000)?.occurrence_start);
	// The newest message of each conversation (a busy thread sends several of the latest messages).
	const threads = $derived((mail?.latest ?? []).filter((m, i, all) => all.findIndex((x) => x.threadId === m.threadId) === i).slice(0, 4));
	const parcels = $derived((mail?.packages ?? []).filter((p) => !p.hidden).slice(0, 3));
	const startOfDay = $derived(new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime());
	const isoDay = $derived(`${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`);

	const w = $derived(weather?.current ? describe(weather.current.code, weather.current.day) : null);
	const time = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
	const dayName = (iso: string) => new Date(iso + 'T12:00').toLocaleDateString([], { weekday: 'short' });
	const deg = (n: number | undefined) => (n == null ? '–' : `${Math.round(n)}°`);
	const CATS: [string, string][] = [['general', 'All'], ['news', 'News'], ['images', 'Images'], ['videos', 'Videos'], ['it', 'Tech'], ['science', 'Science']];
	const initial = $derived((user?.username ?? '?').slice(0, 1).toUpperCase());

	// ----- account menu
	let me = $state(false);
	let meEl = $state<HTMLElement>();
	function outside(e: PointerEvent) {
		if (me && !meEl?.contains(e.target as Node)) me = false;
	}
</script>

<svelte:window onkeydown={keydown} onpointerdown={outside} />
<svelte:head><title>{q ? `${q} · ${name}` : name}</title></svelte:head>

{#snippet searchBox(big: boolean)}
	<form class="search" class:big role="search" onsubmit={submit}>
		<Search size={big ? 20 : 18} strokeWidth={1.9} />
		<!-- svelte-ignore a11y_autofocus -->
		<input bind:this={searchEl} bind:value={input} type="search" name="q" placeholder="Search the web" aria-label="Search the web" autocomplete="off" enterkeyhint="search" autofocus={big} />
		{#if input}<button type="button" class="clear" title="Clear" aria-label="Clear" onclick={() => { input = ''; searchEl?.focus(); }}><X size={18} /></button>{/if}
		{#if big && !input}<kbd class="kbd">/</kbd>{/if}
	</form>
{/snippet}

{#snippet account()}
	<div class="me" bind:this={meEl}>
		<button class="avatar" title={user?.username} aria-label="Account" aria-haspopup="menu" aria-expanded={me} onclick={() => (me = !me)}>{initial}</button>
		{#if me}
			<div class="menu" role="menu">
				<div class="who"><span class="avatar big" aria-hidden="true">{initial}</span><b class="truncate">{user?.username}</b></div>
				<a role="menuitem" href={notesAt + '/settings'}><Settings size={16} />Settings</a>
				<button role="menuitem" onclick={() => logout()}><LogOut size={16} />Sign out everywhere</button>
			</div>
		{/if}
	</div>
{/snippet}

{#snippet facts(f: Found)}
	{#each f.answers as ans, i (i)}<div class="answer">{ans}</div>{/each}
	{#if f.infobox}
		<div class="infobox"><b>{f.infobox.title}</b><p>{f.infobox.content}</p>
			{#if f.infobox.url}<a href={f.infobox.url} rel="noreferrer">{host(f.infobox.url)}<ArrowUpRight size={12} /></a>{/if}</div>
	{/if}
{/snippet}

<div class="home" class:results={!!q}>
	{#if q}
		<header class="rbar">
			<a class="mark" href={root} title="{name} home"><PartMark part="search" size={34} /></a>
			<div class="rsearch">{@render searchBox(false)}</div>
			<span class="grow"></span>
			<AppSwitcher />
			{@render account()}
		</header>
		<nav class="tabs" aria-label="Kind of result">
			{#each CATS as [c, label] (c)}<a href={href(q, c)} class:on={category === c} aria-current={category === c ? 'page' : undefined}>{label}</a>{/each}
		</nav>

		<main class="found" aria-busy={searching}>
			<div class="col" bind:this={listEl}>
				{#if searchError && !found}
					<div class="empty"><b>Search isn't answering</b>{searchError}</div>
				{:else if !found}
					{#each Array(5) as _, i (i)}<div class="skel" aria-hidden="true"><i></i><i></i><i></i></div>{/each}
				{:else}
					{#if found.answers.length || found.infobox}<div class="narrow-only">{@render facts(found)}</div>{/if}
					{#if category === 'images'}
						<div class="images">
							{#each found.results as r, i (r.url)}
								<a data-result href={r.url} rel="noreferrer" title={r.title} class:active={i === active} onfocus={() => (active = i)}>
									{#if r.thumbnail}<img src={r.thumbnail} alt={r.title} loading="lazy" referrerpolicy="no-referrer" />{:else}<span class="noimg">{r.title}</span>{/if}
									<span class="cap truncate">{host(r.url)}</span>
								</a>
							{/each}
						</div>
					{:else}
						{#each found.results as r, i (r.url)}
							{@const h = host(r.url)}
							<article data-result class:active={i === active}>
								<a class="src" href={r.url} rel="noreferrer" tabindex="-1">
									<span class="badge" style="--hue: {hueOf(h)}" aria-hidden="true">{h.slice(0, 1).toUpperCase()}</span>
									<span class="where"><span class="h truncate">{h}</span>{#if crumbs(r.url).length}<span class="path truncate">{crumbs(r.url).join(' › ')}</span>{/if}</span>
								</a>
								<a class="title" href={r.url} rel="noreferrer" onfocus={() => (active = i)}>{r.title}</a>
								{#if r.content || r.published}<p>{#if r.published}<span class="date">{r.published.slice(0, 10)} — </span>{/if}{r.content}</p>{/if}
							</article>
						{:else}
							<div class="empty"><b>Nothing found for “{q}”</b>Check the spelling, use fewer words, or try another kind of result above.</div>
						{/each}
					{/if}
					{#if searchError}<p class="note err">{searchError}</p>{/if}
					{#if found.results.length && more}
						<button class="moreBtn" disabled={searching} onclick={() => run(q, category, pageNo + 1)}>{searching ? 'Loading…' : 'More results'}<ChevronDown size={16} /></button>
					{/if}
					{#if found.suggestions.length}
						<section class="related"><h2>Related searches</h2>
							<div>{#each found.suggestions.slice(0, 8) as s (s)}<a href={href(s, 'general')}><Search size={14} /><span class="truncate">{s}</span></a>{/each}</div>
						</section>
					{/if}
					{#if found.results.length}<p class="keys"><kbd class="kbd">j</kbd> <kbd class="kbd">k</kbd> move · <kbd class="kbd">Enter</kbd> open · <kbd class="kbd">/</kbd> search again</p>{/if}
				{/if}
			</div>
			{#if found && (found.answers.length || found.infobox)}<aside class="side wide-only">{@render facts(found)}</aside>{/if}
		</main>
	{:else}
		<header class="sbar">
			<span class="grow"></span>
			<AppSwitcher />
			{@render account()}
		</header>

		<main class="start">
			<div class="hero">
				<PartMark part="search" size={52} />
				<p class="hello">{hello}{user ? `, ${user.username}` : ''}</p>
				<p class="clock"><b>{now.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}</b> {now.toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long' })}</p>
			</div>
			{@render searchBox(true)}
			<p class="private">Searched through {name}'s own search engine: search engines see {name}, not you.</p>

			<div class="day">
				<section class="card agenda" aria-labelledby="h-today">
					<div class="head"><h2 id="h-today"><PartMark part="calendar" size={24} />Today</h2><a class="link" href={notesAt + '/calendar'}>Calendar<ChevronRight size={14} /></a></div>
					{#if today}
						{#if allDay.length}<div class="allday">{#each allDay as e (e.id + e.occurrence_start)}<a href={notesAt + '/calendar'} class="truncate">{e.title}</a>{/each}</div>{/if}
						{#if timed.length}
							<ol class="timeline">
								{#each timed as e (e.id + e.occurrence_start)}
									{@const at = new Date(e.occurrence_start)}
									{@const isNext = e.occurrence_start === nextAt}
									<li class:past={!isNext && at.getTime() < now.getTime()} class:next={isNext}>
										<span class="t">{at.getTime() < startOfDay ? 'Ongoing' : time(e.occurrence_start)}</span>
										<a class="ev" href={notesAt + '/calendar'}><span class="truncate">{e.title}</span>{#if e.location}<small class="truncate">{e.location}</small>{/if}</a>
										{#if isNext && until(at, now)}<span class="soon">{until(at, now)}</span>{/if}
									</li>
								{/each}
							</ol>
						{/if}
						{#if today.tasks.length}
							<div class="subhead"><span>Tasks · {today.tasks.length}</span><a class="link" href={notesAt + '/tasks'}>All tasks</a></div>
							{#each today.tasks as t (t.id)}
								<div class="task"><button class="check" title="Mark done" aria-label="Mark {t.title} done" onclick={() => tickTask(t)}><Check size={12} strokeWidth={3} /></button>
									<a class="truncate" href={notesAt + '/tasks'}>{t.title}</a>{#if t.due && t.due < isoDay}<span class="late">Overdue</span>{/if}</div>
							{/each}
						{/if}
						{#if !today.tasks.length && !today.events.length}<p class="note">Nothing planned today.</p>{/if}
					{:else}
						<div class="skel" aria-hidden="true"><i></i><i></i><i></i></div>
					{/if}
				</section>

				<section class="card weather" aria-labelledby="h-weather">
					<div class="head"><h2 id="h-weather"><MapPin size={17} strokeWidth={1.9} /><span class="truncate">{weather?.place?.name ?? 'Weather'}</span></h2>
						{#if weather?.place && !placeEditing}<button class="link" onclick={() => { placeEditing = true; placeInput = ''; }}>Change</button>{/if}</div>
					{#if !weather}
						<div class="skel" aria-hidden="true"><i></i><i></i></div>
					{:else if weather.place && weather.current && w && !placeEditing}
						{@const Icon = w.icon}
						<div class="now"><Icon size={44} strokeWidth={1.4} /><b>{deg(weather.current.temp)}</b><span>{w.text}<br />Feels like {deg(weather.current.feels)}</span></div>
						<div class="days">
							{#each weather.days ?? [] as d (d.date)}
								{@const D = describe(d.code).icon}
								<div><span>{dayName(d.date)}</span><D size={18} strokeWidth={1.75} /><span class="hi">{deg(d.max)}</span><i>{deg(d.min)}</i></div>
							{/each}
						</div>
					{:else}
						<form class="place" onsubmit={setPlace}>
							<input bind:value={placeInput} placeholder="Your town or city" aria-label="Town or city for the weather" />
							<button class="btn" type="submit" disabled={!placeInput.trim()}>Show weather</button>
							{#if weather.place}<button class="btn" type="button" onclick={() => (placeEditing = false)}>Cancel</button>{/if}
						</form>
						{#if placeError}<p class="note err">{placeError}</p>{:else}<p class="note">Only the place is sent to Open-Meteo, never who asks.</p>{/if}
					{/if}
				</section>

				{#if session.site?.allow_mail !== false}
					<section class="card mail" aria-labelledby="h-mail">
						<div class="head"><h2 id="h-mail"><PartMark part="mail" size={24} />Mail</h2><a class="link" href={mailAt + '/mail/inbox'}>Inbox<ChevronRight size={14} /></a></div>
						{#if mail?.connected}
							<div class="count"><b>{mail.unread ?? 0}</b><span>unread</span></div>
							{#each threads as m (m.threadId)}
								<a class="msg" href="{mailAt}/mail/inbox/t/{m.threadId}"><span class="from truncate">{m.from}</span><span class="subj truncate">{m.subject || '(no subject)'}</span></a>
							{:else}
								<p class="note">You're all caught up.</p>
							{/each}
							{#if parcels.length}
								<div class="subhead"><span>Packages</span></div>
								{#each parcels as p (p.id)}
									<a class="parcel" href={p.threadId ? `${mailAt}/mail/inbox/t/${p.threadId}` : mailAt + '/mail/inbox'}><Package size={16} strokeWidth={1.75} /><span class="truncate"><b>{p.carrierName}</b> · {p.statusLabel}</span>{#if p.expectedText}<small>{p.expectedText}</small>{/if}</a>
								{/each}
							{/if}
							{#if mail.scheduledToday}<p class="note">{mail.scheduledToday} scheduled to send today.</p>{/if}
						{:else if mail?.needs === '2fa'}
							<p class="note">Mail needs two-factor sign-in. Turn it on in <a href={notesAt + '/settings?s=account'}>Settings → Account</a>.</p>
						{:else if mail?.needs === '2fa_session'}
							<p class="note">Sign out and in again with your authenticator code to see mail here.</p>
						{:else if mail}
							<p class="note">No mailbox connected yet. <a href={mailAt + '/settings?s=mail'}>Connect one</a>.</p>
						{:else}
							<div class="skel" aria-hidden="true"><i></i><i></i></div>
						{/if}
					</section>
				{/if}
			</div>
		</main>
	{/if}
</div>

<style>
	.home { min-height: 100dvh; display: flex; flex-direction: column; background: var(--bg); color: var(--text); }
	.home a { text-decoration: none; }
	.grow { flex: 1; }
	.note { color: var(--text-3); font-size: 13px; margin: 8px 0 0; line-height: 1.45; }
	.note a { color: var(--accent); }
	.err { color: var(--danger); }
	.link { display: inline-flex; align-items: center; gap: 3px; font-size: 13px; color: var(--accent); white-space: nowrap; font-weight: 500; }
	.link:hover { text-decoration: underline; }

	/* ----- the search box */
	.search { display: flex; align-items: center; gap: 12px; height: 46px; padding: 0 6px 0 16px; border-radius: var(--r-sm); background: var(--pane-sunken); color: var(--text-3);
		border: 1px solid var(--field-border); transition: background 0.15s, box-shadow 0.15s; }
	.search:hover { background: color-mix(in srgb, var(--text) 4%, var(--pane-sunken)); }
	.search:focus-within { background: var(--surface); border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent), var(--shadow); }
	.search.big { height: 56px; padding: 0 12px 0 20px; }
	.search input { flex: 1; min-width: 0; height: 100%; border: 0; outline: 0; background: none; font-size: 16px; color: var(--text); }
	.search.big input { font-size: 17px; }
	.search input::-webkit-search-cancel-button { display: none; }
	.clear { flex: none; display: grid; place-items: center; width: 34px; height: 34px; border-radius: var(--r-sm); color: var(--text-3); }
	.clear:hover { background: var(--hover); color: var(--text); }
	.search .kbd { margin-right: 4px; }

	/* ----- account */
	.me { position: relative; flex: none; }
	.avatar { display: grid; place-items: center; width: 30px; height: 30px; border-radius: var(--r-sm); margin-left: 4px; font-size: 13px; font-weight: 700; color: var(--text-2); background: var(--surface-2); box-shadow: inset 0 0 0 1px var(--border-strong); }
	.avatar.big { width: 40px; height: 40px; margin: 0; font-size: 17px; flex: none; }
	.menu { position: absolute; right: 0; top: calc(100% + 8px); z-index: 60; width: 240px; padding: 6px; border-radius: var(--r-md); background: var(--surface); box-shadow: var(--shadow); }
	.who { display: flex; align-items: center; gap: 10px; padding: 6px 8px 12px; border-bottom: 1px solid var(--border); margin-bottom: 6px; min-width: 0; }
	.menu a, .menu button { display: flex; align-items: center; gap: 10px; width: 100%; padding: 8px 10px; border-radius: var(--r-sm); font-size: 14px; color: var(--text); text-align: left; }
	.menu a:hover, .menu button:hover { background: var(--hover); }

	/* ----- start page */
	.sbar { display: flex; align-items: center; gap: 4px; padding: 12px 16px; }
	.start { width: min(940px, 100% - 32px); margin: 0 auto; padding: 4vh 0 64px; }
	.hero { display: flex; flex-direction: column; align-items: center; text-align: center; margin-bottom: 26px; }
	.hello { margin: 16px 0 6px; font-size: clamp(26px, 4.4vw, 36px); font-weight: 500; letter-spacing: -0.02em; }
	.clock { margin: 0; color: var(--text-2); font-size: 15px; }
	.clock b { font-weight: 600; color: var(--text); font-variant-numeric: tabular-nums; margin-right: 4px; }
	.start .search { width: min(640px, 100%); margin: 0 auto; }
	.private { margin: 12px auto 0; text-align: center; font-size: 12.5px; color: var(--text-3); }

	.day { display: grid; grid-template-columns: 1.35fr 1fr 1fr; gap: 14px; margin-top: 52px; align-items: start; }
	.card { min-width: 0; padding: 16px 18px 18px; border-radius: var(--r-lg); background: var(--surface); border: 1px solid var(--pane-border); }
	.head { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 12px; min-height: 24px; }
	.head h2 { display: flex; align-items: center; gap: 9px; min-width: 0; margin: 0; font-size: 15px; font-weight: 600; }
	.head h2 > :global(svg) { flex: none; color: var(--text-2); }

	.allday { display: flex; flex-direction: column; gap: 4px; margin-bottom: 6px; }
	.allday a { padding: 5px 10px; border-radius: var(--r-sm); font-size: 13px; font-weight: 500; color: var(--text); background: color-mix(in srgb, var(--part-calendar) var(--tint), transparent); }
	.timeline { list-style: none; margin: 0; padding: 0; }
	.timeline li { display: grid; grid-template-columns: 66px minmax(0, 1fr) auto; align-items: baseline; gap: 10px; padding: 8px 0; }
	.timeline li + li { border-top: 1px solid var(--border); }
	.timeline .t { font-size: 13px; color: var(--text-2); font-variant-numeric: tabular-nums; }
	.ev { display: flex; flex-direction: column; min-width: 0; color: var(--text); font-size: 14px; }
	.ev:hover span { text-decoration: underline; }
	.ev small { font-size: 12.5px; color: var(--text-3); }
	.timeline li.past { opacity: 0.55; }
	.timeline li.next .t, .soon { color: var(--part-calendar); font-weight: 600; }
	.timeline li.next .ev { font-weight: 600; }
	.soon { font-size: 12px; white-space: nowrap; }
	.subhead { display: flex; justify-content: space-between; align-items: center; margin: 14px 0 2px; font-size: 12.5px; font-weight: 650; color: var(--text-3); }
	.subhead .link { text-transform: none; letter-spacing: 0; font-size: 12.5px; }
	.task { display: flex; align-items: center; gap: 10px; min-height: 34px; font-size: 14px; min-width: 0; }
	.task a { color: var(--text); }
	.task a:hover { text-decoration: underline; }
	.check { flex: none; display: grid; place-items: center; width: 18px; height: 18px; border-radius: 50%; border: 1.5px solid var(--field-border); color: transparent; }
	.check:hover { border-color: var(--accent); color: var(--accent); }
	.late { margin-left: auto; flex: none; font-size: 12px; font-weight: 500; color: var(--danger); }

	.now { display: grid; grid-template-columns: auto auto 1fr; align-items: center; gap: 12px; color: var(--text-2); }
	.now b { font-size: 42px; font-weight: 400; letter-spacing: -0.03em; color: var(--text); line-height: 1; }
	.now span { font-size: 13px; line-height: 1.4; }
	.days { display: grid; grid-template-columns: repeat(5, 1fr); gap: 4px; margin-top: 18px; padding-top: 12px; border-top: 1px solid var(--border); }
	.days div { display: flex; flex-direction: column; align-items: center; gap: 5px; font-size: 12.5px; color: var(--text-2); }
	.days .hi { color: var(--text); font-weight: 500; }
	.days i { font-style: normal; color: var(--text-3); }
	.place { display: flex; flex-wrap: wrap; gap: 6px; }
	.place input { flex: 1; min-width: 120px; height: 34px; padding: 0 14px; border: 1px solid var(--border); border-radius: var(--r-sm); background: var(--bg); color: var(--text); }

	.count { display: flex; align-items: baseline; gap: 8px; margin-bottom: 6px; }
	.count b { font-size: 36px; font-weight: 400; letter-spacing: -0.02em; line-height: 1; }
	.count span { font-size: 13px; color: var(--text-2); }
	.msg { display: flex; flex-direction: column; padding: 7px 0; border-top: 1px solid var(--border); min-width: 0; }
	.msg .from { font-size: 13.5px; font-weight: 600; color: var(--text); }
	.msg .subj { font-size: 13px; color: var(--text-2); }
	.msg:hover .subj { text-decoration: underline; }
	.parcel { display: flex; align-items: center; gap: 9px; min-height: 32px; font-size: 13px; color: var(--text-2); min-width: 0; }
	.parcel b { font-weight: 600; color: var(--text); }
	.parcel > :global(svg) { flex: none; color: var(--text-3); }
	.parcel small { margin-left: auto; flex: none; font-size: 12px; color: var(--text-3); }
	.parcel:hover span { text-decoration: underline; }

	/* ----- results */
	.results { --gut: 168px; --col: 652px; }
	.rbar { position: sticky; top: 0; z-index: 20; display: flex; align-items: center; gap: 4px; padding: 14px 16px 10px 0; background: var(--bg); }
	.mark { display: flex; justify-content: flex-end; width: var(--gut); padding-right: 26px; flex: none; }
	.rsearch { flex: 0 1 calc(var(--col) + 80px); min-width: 0; }
	.tabs { display: flex; gap: 4px; padding-left: calc(var(--gut) - 12px); border-bottom: 1px solid var(--border); overflow-x: auto; scrollbar-width: none; }
	.tabs a { position: relative; padding: 10px 12px 12px; font-size: 14px; color: var(--text-2); white-space: nowrap; }
	.tabs a:hover { color: var(--text); }
	.tabs a.on { color: var(--text); font-weight: 600; }
	.tabs a.on::after { content: ''; position: absolute; left: 10px; right: 10px; bottom: -1px; height: 3px; border-radius: 3px 3px 0 0; background: var(--accent); }
	.found { display: grid; grid-template-columns: minmax(0, var(--col)) minmax(0, 360px); gap: 56px; padding: 14px 16px 72px var(--gut); }
	.col { min-width: 0; }
	.found article { position: relative; padding: 12px 0 14px; }
	.found article.active { background: var(--hover); box-shadow: 0 0 0 10px var(--hover); border-radius: var(--r-xs); }
	.src { display: flex; align-items: center; gap: 10px; min-width: 0; margin-bottom: 4px; color: var(--text); }
	.badge { flex: none; display: grid; place-items: center; width: 28px; height: 28px; border-radius: 50%; font-size: 13px; font-weight: 600; color: hsl(var(--hue) 45% 34%); background: hsl(var(--hue) 55% 92%); }
	:global(:root:not([data-theme='light'])) .badge { color: hsl(var(--hue) 70% 80%); background: hsl(var(--hue) 22% 23%); }
	.where { display: flex; flex-direction: column; min-width: 0; line-height: 1.3; }
	.where .h { font-size: 14px; }
	.where .path { font-size: 12.5px; color: var(--text-3); }
	.found .title { display: inline-block; font-size: 19px; line-height: 1.3; color: var(--accent); }
	.found .title:hover, .found .title:focus-visible { text-decoration: underline; }
	.found .title:visited { color: var(--c-purple); }
	.found p { margin: 4px 0 0; font-size: 14px; line-height: 1.58; color: var(--text-2); display: -webkit-box; -webkit-line-clamp: 3; line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
	.found .date { color: var(--text-3); }
	.answer, .infobox { padding: 14px 16px; border-radius: var(--r-lg); background: var(--surface); border: 1px solid var(--pane-border); margin-bottom: 12px; font-size: 14.5px; line-height: 1.5; }
	.answer { font-size: 17px; }
	.infobox b { font-size: 18px; font-weight: 600; }
	.infobox p { margin: 6px 0 0; color: var(--text-2); }
	.infobox a { display: inline-flex; align-items: center; gap: 3px; margin-top: 8px; font-size: 13px; color: var(--accent); }
	.side { padding-top: 12px; }
	.narrow-only { display: none; }
	.images { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 10px; padding-top: 8px; }
	.images a { display: flex; flex-direction: column; border-radius: var(--r-md); overflow: hidden; background: var(--pane-sunken); }
	.images a.active { box-shadow: 0 0 0 2px var(--accent); }
	.images img, .noimg { width: 100%; aspect-ratio: 4 / 3; object-fit: cover; }
	.noimg { display: grid; place-items: center; padding: 8px; font-size: 12px; text-align: center; color: var(--text-3); }
	.images .cap { padding: 6px 8px; font-size: 12px; color: var(--text-2); }
	.moreBtn { display: flex; align-items: center; justify-content: center; gap: 6px; width: 100%; height: 44px; margin-top: 18px; border-radius: var(--r-sm); background: var(--pane-sunken); font-size: 14px; font-weight: 500; color: var(--text); }
	.moreBtn:hover:not(:disabled) { background: color-mix(in srgb, var(--text) 6%, var(--pane-sunken)); }
	.related { margin-top: 32px; }
	.related h2 { margin: 0 0 12px; font-size: 18px; font-weight: 500; }
	.related div { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 8px; }
	.related a { display: flex; align-items: center; gap: 10px; min-width: 0; padding: 10px 14px; border-radius: var(--r-sm); background: var(--pane-sunken); font-size: 14px; color: var(--text); }
	.related a > :global(svg) { flex: none; color: var(--text-3); }
	.related a:hover { background: color-mix(in srgb, var(--text) 6%, var(--pane-sunken)); }
	.keys { margin-top: 26px; font-size: 12.5px; color: var(--text-3); }
	.empty { display: flex; flex-direction: column; gap: 6px; padding: 28px 0; color: var(--text-2); font-size: 14px; }
	.empty b { color: var(--text); font-size: 17px; font-weight: 600; }

	.skel { display: flex; flex-direction: column; gap: 8px; padding: 14px 0; }
	.skel i { display: block; height: 12px; border-radius: var(--r-sm); background: var(--pane-sunken); animation: shimmer 1.2s ease-in-out infinite alternate; }
	.skel i:nth-child(1) { width: 30%; }
	.skel i:nth-child(2) { width: 70%; height: 16px; }
	.skel i:nth-child(3) { width: 90%; }
	@keyframes shimmer { to { opacity: 0.45; } }
	@media (prefers-reduced-motion: reduce) { .skel i { animation: none; } }

	@media (max-width: 1180px) {
		.found { grid-template-columns: minmax(0, var(--col)); }
		.wide-only { display: none; }
		.narrow-only { display: block; }
	}
	@media (max-width: 900px) {
		.results { --gut: 72px; }
		.mark { padding-right: 16px; }
		.day { grid-template-columns: 1fr 1fr; }
		.agenda { grid-column: 1 / -1; }
	}
	@media (max-width: 600px) {
		.results { --gut: 16px; }
		.rbar { padding: 10px 10px 8px 12px; flex-wrap: wrap; row-gap: 10px; }
		.mark { width: auto; padding: 0 6px 0 0; }
		.rsearch { order: 5; flex: 1 0 100%; }
		.tabs { padding-left: 4px; }
		.found { padding: 6px 16px 56px; }
		.found article.active::before { left: -10px; }
		.start { padding-top: 2vh; }
		.day { grid-template-columns: 1fr; margin-top: 32px; }
		.keys { display: none; }
	}
</style>
