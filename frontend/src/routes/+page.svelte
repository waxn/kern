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
	import { modKey, relTime } from '#lib/util.ts';
	import HomeMail from '#lib/mail/HomeMail.svelte';
	import { surface } from '#lib/state/surface.ts';
	import PartMark from '#lib/components/PartMark.svelte';

	// On the mail address "/" is the inbox; on separate addresses mail lives there, not on this page.
	const here = surface();
	if (here === 'mail') goto('/mail/inbox', { replaceState: true });

	let edited = $derived(
		Object.values(ws.docs).filter((d) => !d.is_archived && !d.empty).sort((a, b) => (b.updated_at > a.updated_at ? 1 : -1)).slice(0, 14)
	);
	let total = $derived(Object.keys(ws.docs).length);
	// "Jump back in": the last few pages as cards (like a suite's suggested files), the rest as a list.
	let recent = $derived(edited.slice(0, 4));
	let older = $derived(edited.slice(4));
	const hour = new Date().getHours();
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

{#snippet row(d: Doc, time: string | null)}
	<a class="row" href="/doc/{d.id}" onclick={(e) => { e.preventDefault(); open(`/doc/${d.id}`, e); }}>
		<span class="ico">{#if d.icon}{d.icon}{:else}<FileText size={15} strokeWidth={1.75} />{/if}</span>
		<span class="title truncate" class:faint={!d.title}>{d.title || 'Untitled'}</span>
		<span class="path truncate">{ws.path(d.id).map((p) => p.title || 'Untitled').join(' / ')}</span>
		<span class="time">{relTime(time)}</span>
	</a>
{/snippet}

<div class="page-scroll">
	<div class="page home">
		<header class="hello">
			<PartMark part="notes" size={40} />
			<div><h1>{hello}{session.user ? `, ${session.user.username}` : ''}</h1>
				<p>{total} {total === 1 ? 'page' : 'pages'} · {ws.tags.length} {ws.tags.length === 1 ? 'tag' : 'tags'}</p></div>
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

		{#if ws.loaded && total === 0}
			<div class="empty" style="margin-top:28px">
				<b>Your workspace is empty</b>
				Create a page to start writing. Type <kbd>/</kbd> in a page for blocks and <kbd>[[</kbd> to link pages together.
			</div>
		{:else if recent.length}
			<h2 class="section-title">Jump back in</h2>
			<div class="cards">
				{#each recent as d (d.id)}
					<a class="card" href="/doc/{d.id}" onclick={(e) => { e.preventDefault(); open(`/doc/${d.id}`, e); }}>
						<span class="big">{#if d.icon}{d.icon}{:else}<FileText size={22} strokeWidth={1.6} />{/if}</span>
						<b class="truncate" class:faint={!d.title}>{d.title || 'Untitled'}</b>
						<span class="where truncate">{ws.path(d.id).map((p) => p.title || 'Untitled').join(' / ') || 'Top level'}</span>
						<span class="when">Edited {relTime(d.updated_at)}</span>
					</a>
				{/each}
			</div>
		{/if}

		{#if tasks.length || (cards && cards.due_today + cards.new_available)}
			<div class="today">
				<section class="panel">
					<div class="phead"><h2>Today</h2><span class="n">{tasks.length} {tasks.length === 1 ? 'task' : 'tasks'}</span><a class="more" href="/tasks?view=today">All tasks</a></div>
					{#if tasks.length}
						<div class="tasks">{#each tasks.slice(0, 8) as t (t.id)}<TaskRow task={t} onselect={() => goto(`/tasks?view=today&task=${t.id}`)} ontoggle={() => toggle(t)} />{/each}</div>
					{:else}<p class="faint">Nothing due today.</p>{/if}
				</section>
				{#if cards}
					<section class="panel study">
						<div class="phead"><h2>Flashcards</h2></div>
						<div class="studybox">
							<span class="stat"><b>{cards.due_today}</b>due</span>
							<span class="stat"><b>{cards.new_available}</b>new</span>
							<span class="stat"><b>{cards.reviewed_today}</b>done today</span>
						</div>
						<button class="btn primary" disabled={!cards.due_today && !cards.new_available} onclick={() => goto('/review')}><Layers size={15} />Study now</button>
					</section>
				{/if}
			</div>
		{/if}

		{#if here === 'all'}<HomeMail />{/if}

		{#if ws.loaded && total > 0}
			{#if ws.favorites.length}
				<h2 class="section-title">Favorites</h2>
				<div class="list">{#each ws.favorites as d (d.id)}{@render row(d, d.updated_at)}{/each}</div>
			{/if}
			{#if older.length}
				<h2 class="section-title">Recently edited</h2>
				<div class="list">{#each older as d (d.id)}{@render row(d, d.updated_at)}{/each}</div>
			{/if}
		{/if}
	</div>
</div>

<style>
	.home { max-width: 920px; }
	.hello { display: flex; align-items: center; gap: 14px; margin-bottom: 18px; }
	.hello h1 { margin: 0; font-size: 26px; font-weight: 600; letter-spacing: -0.02em; line-height: 1.2; }
	.hello p { margin: 2px 0 0; font-size: 13px; color: var(--text-3); }
	.actions { display: flex; gap: 10px; margin-bottom: 8px; }
	.find { flex: 1; display: flex; align-items: center; gap: 10px; height: 44px; padding: 0 10px 0 16px; border-radius: var(--r-full); background: var(--pane-sunken, var(--surface-2)); color: var(--text-3); font-size: 14.5px; text-align: left; }
	.find:hover { background: color-mix(in srgb, var(--text) 5%, var(--pane-sunken, var(--surface-2))); color: var(--text-2); }
	.find span { flex: 1; }
	.new { height: 44px; padding: 0 18px; border-radius: var(--r-full); font-size: 14px; }
	.news { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin: 18px 0 4px; padding: 14px 16px; border-radius: var(--r-lg); background: color-mix(in srgb, var(--accent) 8%, var(--surface)); }
	.news div { flex: 1; min-width: 240px; display: flex; flex-direction: column; gap: 2px; }
	.news span { color: var(--text-2); font-size: 12.5px; }
	.news a.btn { text-decoration: none; }

	.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 12px; }
	.card { display: flex; flex-direction: column; gap: 3px; min-width: 0; padding: 14px 16px 14px; border-radius: var(--r-lg); background: var(--surface); border: 1px solid var(--pane-border, var(--border)); text-decoration: none; color: var(--text); transition: background 0.12s; }
	.card:hover { background: var(--surface-2); }
	.big { display: grid; place-items: center; width: 40px; height: 40px; margin-bottom: 10px; border-radius: var(--r-md); font-size: 22px; line-height: 1; color: var(--part-notes); background: color-mix(in srgb, var(--part-notes) 12%, transparent); }
	.card b { font-size: 14.5px; font-weight: 600; }
	.where, .when { font-size: 12.5px; color: var(--text-3); }
	.when { margin-top: 6px; }

	.today { display: grid; grid-template-columns: minmax(0, 1.6fr) minmax(0, 1fr); gap: 12px; margin-top: 24px; }
	.panel { min-width: 0; padding: 14px 16px; border-radius: var(--r-lg); background: var(--surface); border: 1px solid var(--pane-border, var(--border)); }
	.phead { display: flex; align-items: baseline; gap: 8px; margin-bottom: 8px; }
	.phead h2 { margin: 0; font-size: 15px; font-weight: 600; }
	.phead .n { font-size: 12.5px; color: var(--text-3); }
	.more { margin-left: auto; font-size: 12.5px; color: var(--accent); text-decoration: none; }
	.more:hover { text-decoration: underline; }
	.study { display: flex; flex-direction: column; }
	.studybox { display: flex; gap: 18px; margin: 4px 0 14px; }
	.stat { display: flex; flex-direction: column; font-size: 12px; color: var(--text-3); }
	.stat b { font-size: 24px; font-weight: 500; color: var(--text); line-height: 1.1; }
	.study .btn { align-self: flex-start; margin-top: auto; }
	@media (max-width: 760px) { .today { grid-template-columns: 1fr; } .actions { flex-direction: column; } .new { align-self: flex-start; } }

	.list { border-radius: var(--r-lg); background: var(--surface); border: 1px solid var(--pane-border, var(--border)); overflow: hidden; }
	.row { display: grid; grid-template-columns: 22px minmax(0, 1.2fr) minmax(0, 1fr) auto; align-items: center; gap: 10px; height: 40px; padding: 0 14px; text-decoration: none; border-top: 1px solid var(--border); color: var(--text); }
	.row:first-child { border-top: 0; }
	.row:hover { background: var(--hover); }
	.ico { display: grid; place-items: center; color: var(--text-2); }
	.path, .time { color: var(--text-3); font-size: 12.5px; }
	.time { text-align: right; white-space: nowrap; }
	@media (max-width: 760px) { .row { grid-template-columns: 22px 1fr auto; } .path { display: none; } }
</style>
