<script lang="ts">
	import { FileText, Layers, Plus, Search } from '@lucide/svelte';
	import { goto } from '$app/navigation';
	import { onMount } from 'svelte';
	import { api } from '#lib/api.ts';
	import { counts, localDate, tzo } from '#lib/learn/util.svelte.ts';
	import TaskRow from '#lib/tasks/TaskRow.svelte';
	import type { CardStats, Task } from '#lib/types.ts';
	import { newPage } from '#lib/actions.ts';
	import { open } from '#lib/state/tabs.ts';
	import { ui } from '#lib/state/ui.svelte.ts';
	import { ws } from '#lib/state/workspace.svelte.ts';
	import { session } from '#lib/state/session.svelte.ts';
	import type { Doc } from '#lib/types.ts';
	import { ago, fullDate, modKey } from '#lib/util.ts';
	import HomeMail from '#lib/mail/HomeMail.svelte';
	import { surface } from '#lib/state/surface.ts';

	// On the mail address "/" is the inbox; on separate addresses mail lives there, not on this page.
	const here = surface();
	if (here === 'mail') goto('/mail/inbox', { replaceState: true });

	let edited = $derived(
		Object.values(ws.docs).filter((d) => !d.is_archived && !d.empty).sort((a, b) => (b.updated_at > a.updated_at ? 1 : -1)).slice(0, 14)
	);
	let total = $derived(Object.keys(ws.docs).length);
	// "Jump back in": the last few pages on the spread's right leaf, the rest as a list below.
	let recent = $derived(edited.slice(0, 5));
	let older = $derived(edited.slice(5));
	const hour = new Date().getHours();
	// The dateline over the greeting, like the head of a field book's page: day, date and ISO week.
	const dateline = (() => {
		const d = new Date();
		const t = new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()));
		t.setUTCDate(t.getUTCDate() + 4 - (t.getUTCDay() || 7));
		const week = Math.ceil(((t.getTime() - Date.UTC(t.getUTCFullYear(), 0, 1)) / 864e5 + 1) / 7);
		const day = d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
		return `${day} · week ${week}`;
	})();
	const hello = hour < 5 ? 'Good night' : hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening';
	let tasks = $state<Task[]>([]);
	let cards = $state<CardStats | null>(null);

	async function loadToday() {
		try {
			[tasks, cards] = await Promise.all([
				api.get<Task[]>(`/tasks?view=today&today=${localDate()}`),
				api.get<CardStats>(`/cards/stats?tzo=${tzo()}`)
			]);
		} catch {
			/* offline */
		}
	}
	onMount(() => {
		if (here !== 'mail') loadToday();
	});

	// Once, for administrators on one address: the separate addresses are new (Settings → Server).
	const NEWS_KEY = 'kern.news.addresses';
	let news = $state(here === 'all' && !!session.user?.is_admin && localStorage.getItem(NEWS_KEY) !== 'seen');
	function hideNews() {
		localStorage.setItem(NEWS_KEY, 'seen');
		news = false;
	}

	async function toggle(t: Task) {
		await api.patch(`/tasks/${t.id}`, { done: !t.done, today: localDate() }).catch(() => {});
		counts.refresh();
		loadToday();
	}
</script>

{#snippet row(d: Doc, time: string | null, where: boolean)}
	<a class="row" href="/doc/{d.id}" onclick={(e) => { e.preventDefault(); open(`/doc/${d.id}`, e); }}>
		<span class="ico">{#if d.icon}{d.icon}{:else}<FileText size={15} strokeWidth={1.75} />{/if}</span>
		<span class="title truncate" class:faint={!d.title}>{d.title || 'Untitled'}</span>
		{#if where}<span class="path truncate">{ws.path(d.id).map((p) => p.title || 'Untitled').join(' / ') || 'Top level'}</span>{/if}
		<span class="time readout" title={fullDate(time)}>{ago(time)}</span>
	</a>
{/snippet}

<div class="page-scroll">
	<div class="page home">
		<header class="hello">
			<div class="greet">
				<p class="dateline readout">{dateline}</p>
				<h1>{hello}{session.user ? `, ${session.user.username}` : ''}</h1>
			</div>
			<dl class="stats">
				<div><dt>{total === 1 ? 'page' : 'pages'}</dt><dd class="readout">{total}</dd></div>
				<div><dt>{ws.tags.length === 1 ? 'tag' : 'tags'}</dt><dd class="readout">{ws.tags.length}</dd></div>
				<div class:due={tasks.length}><dt>due</dt><dd class="readout">{tasks.length}</dd></div>
			</dl>
		</header>
		<div class="actions">
			<button class="find" onclick={() => ui.openSearch()}><Search size={17} /><span>Search your notes</span><kbd class="kbd">{modKey} K</kbd></button>
			<button class="btn primary new" onclick={() => newPage()}><Plus size={16} />New page</button>
		</div>

		{#if news}
			<aside class="news">
				<div><b>New: separate addresses for home, notes, mail and apps</b>
					<span>Give each part of Kern its own address, so an app or page on one can't reach your mail. Search and your day move to a home page.</span></div>
				<a class="btn" href="/settings?s=server#addresses" onclick={hideNews}>Set up</a>
				<button class="btn ghost" onclick={hideNews}>Not now</button>
			</aside>
		{/if}

		<!-- The spread: today's log on the left leaf, the pages you were in on the right, a fold between. -->
		<div class="spread-wrap">
			<div class="spread">
				<section class="leaf" aria-labelledby="h-today">
					<h2 class="section-title" id="h-today"><span>Today</span><a class="more" href="/tasks?view=today">All tasks</a></h2>
					{#if tasks.length}
						<div class="tasks">{#each tasks.slice(0, 8) as t (t.id)}<TaskRow task={t} onselect={() => goto(`/tasks?view=today&task=${t.id}`)} ontoggle={() => toggle(t)} />{/each}</div>
						{#if tasks.length > 8}<a class="more-row" href="/tasks?view=today">{tasks.length - 8} more</a>{/if}
					{:else}
						<p class="none">Nothing due today.</p>
					{/if}
					{#if cards && cards.due_today + cards.new_available}
						<div class="study">
							<Layers size={15} strokeWidth={1.75} />
							<span class="what">Flashcards: <span class="readout">{cards.due_today}</span> due, <span class="readout">{cards.new_available}</span> new</span>
							<button class="btn" onclick={() => goto('/review')}>Study</button>
						</div>
					{/if}
				</section>
				<i class="fold" aria-hidden="true"></i>
				<section class="leaf" aria-labelledby="h-jump">
					<h2 class="section-title" id="h-jump"><span>Jump back in</span></h2>
					{#if ws.loaded && total === 0}
						<p class="none">Your workspace is empty. Create a page to start writing: type <kbd>/</kbd> in a page for blocks and <kbd>[[</kbd> to link pages together.</p>
					{:else}
						<div class="list">{#each recent as d (d.id)}{@render row(d, d.updated_at, false)}{/each}</div>
					{/if}
				</section>
			</div>
		</div>

		{#if here === 'all'}<HomeMail />{/if}

		{#if ws.loaded && total > 0}
			{#if ws.favorites.length}
				<h2 class="section-title">Favorites</h2>
				<div class="list">{#each ws.favorites as d (d.id)}{@render row(d, d.updated_at, true)}{/each}</div>
			{/if}
			{#if older.length}
				<h2 class="section-title">Recently edited</h2>
				<div class="list">{#each older as d (d.id)}{@render row(d, d.updated_at, true)}{/each}</div>
			{/if}
		{/if}
	</div>
</div>

<style>
	/* Clear of the open-tab mark in the corner: the dateline starts on the same beat as other pages' headings. */
	.page.home { max-width: 980px; padding-top: 56px; }
	.hello { display: flex; align-items: flex-end; gap: 20px; margin-bottom: 18px; }
	.greet { flex: 1; min-width: 0; }
	.dateline { margin: 0 0 4px; font-size: 11.5px; letter-spacing: 0.08em; text-transform: uppercase; color: var(--text-3); }
	.hello h1 { margin: 0; font-size: 26px; font-weight: 700; letter-spacing: -0.015em; line-height: 1.2; }
	/* Stat readouts: mono numerals over small labels; what is due is in the accent. */
	.stats { display: flex; gap: 22px; margin: 0; }
	.stats div { display: flex; flex-direction: column-reverse; align-items: flex-end; }
	.stats dt { font-size: 12px; color: var(--text-3); }
	.stats dd { margin: 0; font-size: 22px; line-height: 1.1; color: var(--text); }
	.stats .due dd { color: var(--accent); }
	.actions { display: flex; gap: 10px; margin-bottom: 8px; }
	.find { flex: 1; display: flex; align-items: center; gap: 10px; height: 42px; padding: 0 10px 0 14px; border-radius: var(--r-sm); border: 1px solid var(--field-border); background: var(--pane-sunken, var(--surface-2)); color: var(--text-3); font-size: 14.5px; text-align: left; transition: border-color 0.12s var(--ease); }
	.find:hover { border-color: var(--accent); color: var(--text-2); }
	.find span { flex: 1; }
	.find kbd { border: 0; background: none; }
	/* A shortcut hint means nothing on a touch screen. */
	@media (hover: none) and (pointer: coarse) { .find kbd { display: none; } }
	.new { height: 42px; padding: 0 18px; font-size: 14px; }
	/* A notice: square on the side of the level line, which marks it. */
	.news { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin: 18px 0 4px; padding: 12px 14px 12px 16px; border-radius: 0 var(--r-sm) var(--r-sm) 0; background: var(--surface); border: 1px solid var(--border); box-shadow: inset var(--level-w) 0 0 var(--level); }
	.news div { flex: 1; min-width: 240px; display: flex; flex-direction: column; gap: 2px; }
	.news span { color: var(--text-2); font-size: 12.5px; }
	.news a.btn { text-decoration: none; }

	.spread-wrap { container-type: inline-size; }
	.spread { display: grid; grid-template-columns: minmax(0, 1fr) 1px minmax(0, 1fr); column-gap: 28px; margin-top: 6px; }
	.fold { background: var(--rule); margin-top: 24px; }
	@container (max-width: 600px) {
		.spread { grid-template-columns: 1fr; }
		.fold { height: 1px; margin: 22px 0 0; }
	}
	.leaf { min-width: 0; }
	.leaf .section-title { margin-top: 24px; }
	.leaf .section-title span { flex: none; }
	.more { order: 2; margin-left: auto; flex: none; font-size: 12.5px; font-weight: 550; color: var(--accent); text-decoration: none; }
	.more:hover { text-decoration: underline; }
	.tasks { border-top: 1px solid var(--border); }
	.tasks :global(.task) { border-bottom: 1px solid var(--border); border-radius: 0; }
	.more-row { display: block; padding: 8px 2px; font-size: 12.5px; color: var(--accent); text-decoration: none; }
	.none { margin: 6px 2px; color: var(--text-3); }
	.study { display: flex; align-items: center; gap: 10px; height: 40px; padding: 0 2px; border-bottom: 1px solid var(--border); color: var(--part-notes); }
	.study .what { flex: 1; color: var(--text); }
	.study .btn { height: 26px; }

	/* Ruled rows on the page, not a card: icon, title, where it lives, and when, as a readout. */
	.list { border-top: 1px solid var(--border); }
	.row { display: grid; grid-template-columns: 22px minmax(0, 1.4fr) minmax(0, 1fr) 6em; align-items: center; gap: 10px; height: 38px; padding: 0 4px; text-decoration: none; border-bottom: 1px solid var(--border); color: var(--text); }
	.leaf .row { grid-template-columns: 22px minmax(0, 1fr) 6em; }
	.leaf .row .path { display: none; }
	.row:hover { background: var(--hover); }
	.ico { display: grid; place-items: center; color: var(--text-2); }
	.path { color: var(--text-3); font-size: 12.5px; }
	.time { color: var(--text-3); font-size: 12px; text-align: right; white-space: nowrap; }
	@media (max-width: 760px) {
		.hello { flex-direction: column; align-items: flex-start; gap: 12px; }
		.stats div { align-items: flex-start; }
		.actions { flex-direction: column; } .new { align-self: flex-start; }
		.row { grid-template-columns: 22px 1fr 6em; } .path { display: none; }
	}
</style>
