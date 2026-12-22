<script lang="ts">
	import { page } from '$app/state';
	import { AppWindow, Calendar, LayoutDashboard, Kanban, Archive, ChevronDown, ChevronRight, CircleCheck, Database, FolderOpen, GitBranch, Hash, House, Layers, LayoutTemplate, Mail, Network, Plus, Search, Settings, Trash2, Globe, LogOut } from '@lucide/svelte';
	import { onMount } from 'svelte';
	import { mailToday, watchMailToday } from '#lib/mail/badge.svelte.js';
	import { logout, session } from '#lib/state/session.svelte.ts';
	import { counts } from '#lib/learn/util.svelte.ts';
	import { importFiles } from '#lib/data/download.ts';
	import Sparkle from '#lib/ai/Sparkle.svelte';
	import { Bookmark, Upload } from '@lucide/svelte';
	import { goto } from '$app/navigation';
	import { api } from '#lib/api.ts';
	import type { Doc, DbPayload } from '#lib/types.ts';
	import { newGroup, newPage } from '#lib/actions.ts';
	import { prefs } from '#lib/state/prefs.svelte.ts';
	import { open } from '#lib/state/tabs.ts';
	import { searchFromBox } from '#lib/state/searchOrigin.ts';
	import { ui } from '#lib/state/ui.svelte.ts';
	import { ws } from '#lib/state/workspace.svelte.ts';
	import { modKey } from '#lib/util.ts';
	import TreeNode, { endTreeDrag, treeDragId } from './TreeNode.svelte';
	import SidebarHead from './SidebarHead.svelte';

	let roots = $derived(ws.children(null).filter((d) => d.kind !== 'group'));
	onMount(() => watchMailToday());
	let path = $derived(page.url.pathname);
	let resizing = $state(false);

	const links = $derived([
		{ href: '/files', label: 'Files', icon: FolderOpen },
		{ href: '/git', label: 'Git', icon: GitBranch },
		...(session.site?.apps ? [{ href: '/apps', label: 'Apps', icon: AppWindow }] : []),
		{ href: '/web', label: 'Bookmarks', icon: Globe },
		{ href: '/tags', label: 'Tags', icon: Hash },
		{ href: '/graph', label: 'Graph', icon: Network },
		{ href: '/templates', label: 'Templates', icon: LayoutTemplate },
		{ href: '/archive', label: 'Archive', icon: Archive },
		{ href: '/trash', label: 'Trash', icon: Trash2 }
	]);

	function nav(e: MouseEvent, href: string) {
		e.preventDefault();
		open(href, e);
		ui.mobileNav = false;
	}

	async function createMenu(e: MouseEvent) {
		const anchor = e.currentTarget as Element;
		let templates: Doc[] = [];
		try {
			templates = (await api.get<Doc[]>('/templates')).filter((t) => !t.template_db);
		} catch {
			/* offline */
		}
		ui.menuBelow(anchor, [
			{ label: 'Page', icon: Plus, onSelect: () => newPage() },
			{ label: 'Group', icon: LayoutDashboard, onSelect: () => newGroup() },
			{ label: 'Database', icon: Database, onSelect: () => newDatabase() },
			{ label: 'Kanban board', icon: Kanban, onSelect: () => newDatabase('kanban') },
			{ label: 'Calendar', icon: Calendar, onSelect: () => newDatabase('calendar') },
			{ label: 'Import…', icon: Upload, onSelect: () => importInput?.click() },
			...(templates.length ? [{ heading: 'From template' }] : []),
			...templates.map((t) => ({
				label: `${t.icon ? t.icon + ' ' : ''}${t.title || 'Untitled'}`,
				onSelect: async () => {
					try {
						const doc = await api.post<Doc>('/documents', { template: t.id });
						ws.docs[doc.id] = doc;
						goto(`/doc/${doc.id}`);
					} catch (err) {
						ui.error(err);
					}
				}
			})),
			{ separator: true },
			{ label: 'Manage templates', icon: LayoutTemplate, onSelect: () => goto('/templates') }
		]);
	}

	async function newDatabase(preset?: string) {
		try {
			const p = await api.post<DbPayload>('/databases', { title: '', preset });
			await ws.load();
			goto(`/doc/${p.database.page}`);
		} catch (err) {
			ui.error(err);
		}
	}

	let importInput = $state<HTMLInputElement>();

	function startResize(e: PointerEvent) {
		resizing = true;
		const move = (ev: PointerEvent) => (prefs.sidebarWidth = Math.max(200, Math.min(460, ev.clientX)));
		const up = () => {
			resizing = false;
			removeEventListener('pointermove', move);
			removeEventListener('pointerup', up);
		};
		addEventListener('pointermove', move);
		addEventListener('pointerup', up);
		e.preventDefault();
	}

	function dropRoot(e: DragEvent) {
		const id = treeDragId();
		endTreeDrag();
		if (!id) return;
		e.preventDefault();
		ws.moveDoc(id, null);
	}
</script>

{#snippet section(key: string, label: string)}
	<button class="sec" aria-expanded={!prefs.sections[key]} onclick={() => (prefs.sections[key] = !prefs.sections[key])}>
		<ChevronRight size={11} class={prefs.sections[key] ? '' : 'open'} /><span>{label}</span>
	</button>
{/snippet}

<input type="file" multiple hidden bind:this={importInput} accept=".md,.markdown,.txt,.html,.htm,.opml,.csv,.json,.zip,.apkg"
	onchange={async (e) => { const f = [...(e.currentTarget.files ?? [])]; e.currentTarget.value = ''; if (f.length && (await importFiles(f))) ws.load(); }} />

<aside class="sidebar" class:resizing style:width="{prefs.sidebarWidth}px">
	<SidebarHead mode="notes" />

	<div class="top">
		<button class="nav searchbox" onclick={(e) => { searchFromBox(e); ui.openSearch(); ui.mobileNav = false; }}>
			<Search size={15} strokeWidth={1.75} /><span>Search</span><kbd>{modKey} K</kbd>
		</button>
		<div class="split">
			<button class="nav cta" onclick={() => { newPage(); ui.mobileNav = false; }}>
				<Plus size={15} strokeWidth={1.75} /><span>New page</span><kbd>Alt N</kbd>
			</button>
			<button class="icon-btn more" title="New database or page from template" onclick={createMenu}><ChevronDown size={13} /></button>
		</div>
		<a class="nav" class:active={path === '/'} aria-current={path === '/' ? 'page' : undefined} href="/" onclick={(e) => nav(e, '/')}>
			<House size={15} strokeWidth={1.75} /><span>Home</span>
		</a>
		<a class="nav" class:active={path === '/tasks'} aria-current={path === '/tasks' ? 'page' : undefined} href="/tasks" onclick={(e) => nav(e, '/tasks')}>
			<CircleCheck size={15} strokeWidth={1.75} /><span>Tasks</span>{#if counts.today}<em class="badge due"><span aria-hidden="true">{counts.today}</span><span class="sr-only">, {counts.today} due today</span></em>{/if}
		</a>
		<a class="nav" class:active={path === '/calendar'} aria-current={path === '/calendar' ? 'page' : undefined} href="/calendar" onclick={(e) => nav(e, '/calendar')}>
			<Calendar size={15} strokeWidth={1.75} /><span>Calendar</span>
		</a>
		<a class="nav" class:active={path === '/cards' || path === '/review'} aria-current={path === '/cards' || path === '/review' ? 'page' : undefined} href="/cards" onclick={(e) => nav(e, '/cards')}>
			<Layers size={15} strokeWidth={1.75} /><span>Flashcards</span>{#if counts.due}<em class="badge due"><span aria-hidden="true">{counts.due}</span><span class="sr-only">, {counts.due} cards due</span></em>{/if}
		</a>
		<a class="nav intel" class:active={path === '/intelligence'} aria-current={path === '/intelligence' ? 'page' : undefined} href="/intelligence" onclick={(e) => nav(e, '/intelligence')}>
			<Sparkle size={15} /><span>Intelligence</span>
		</a>
	</div>

	<div class="scroll">
		{#if ws.favorites.length && prefs.sidebarShow?.favorites !== false}
			{@render section('fav', 'Favorites')}
			{#if !prefs.sections.fav}
				{#each ws.favorites as doc (doc.id)}<TreeNode {doc} flat />{/each}
			{/if}
		{/if}

		{#if ws.recents.length && prefs.sidebarShow?.recent !== false}
			{@render section('recent', 'Recent')}
			{#if !prefs.sections.recent}
				{#each ws.recents.slice(0, 5) as doc (doc.id)}<TreeNode {doc} flat />{/each}
			{/if}
		{/if}

		{#if prefs.savedSearches?.length}
			{@render section('saved', 'Saved searches')}
			{#if !prefs.sections.saved}
				{#each prefs.savedSearches as s (s.id)}
					{@const href = `/search?q=${encodeURIComponent(s.q)}${s.kind ? '&kind=' + s.kind : ''}`}
					<a class="nav saved" class:active={path === '/search' && page.url.searchParams.get('q') === s.q} aria-current={path === '/search' && page.url.searchParams.get('q') === s.q ? 'page' : undefined} {href} onclick={(e) => nav(e, href)}>
						<Bookmark size={14} strokeWidth={1.75} /><span class="truncate">{s.name}</span>
					</a>
				{/each}
			{/if}
		{/if}

		{#if ws.databases.length && prefs.sidebarShow?.databases !== false}
			{@render section('dbs', 'Databases')}
			{#if !prefs.sections.dbs}
				{#each ws.databases as doc (doc.id)}<TreeNode {doc} flat />{/each}
			{/if}
		{/if}

		<div class="sec-row">
			{@render section('groups', 'Groups')}
			<button class="icon-btn add" title="New group" onclick={() => newGroup()}><Plus size={13} /></button>
		</div>
		{#if !prefs.sections.groups}
			{#each ws.groups as doc (doc.id)}<TreeNode {doc} />{/each}
			{#if ws.loaded && !ws.groups.length}
				<button class="hint" onclick={() => newGroup()}>Make a dashboard for a class or project…</button>
			{/if}
		{/if}

		<!-- svelte-ignore a11y_no_static_element_interactions -->
		<div class="sec-row" ondragover={(e) => treeDragId() && e.preventDefault()} ondrop={dropRoot}>
			{@render section('pages', 'Pages')}
			<button class="icon-btn add" title="New page" onclick={() => newPage()}><Plus size={13} /></button>
		</div>
		{#if !prefs.sections.pages}
			{#each roots as doc (doc.id)}<TreeNode {doc} />{/each}
			{#if ws.loaded && !roots.length}
				<button class="hint" onclick={() => newPage()}>No pages yet. Create one…</button>
			{/if}
		{/if}
	</div>

	<!-- The rest of Kern, labelled (not a row of bare icons): a ruled section that folds away like the others. -->
	<nav class="index" aria-label="Index">
		<div class="sec-row">{@render section('index', 'Index')}</div>
		{#if !prefs.sections.index}
			<div class="grid">
				{#each links as l (l.href)}
					{@const on = path === l.href || (l.href === '/tags' && path.startsWith('/tag/')) || (l.href === '/git' && path.startsWith('/git/')) || (l.href === '/apps' && path.startsWith('/apps/'))}
					<a class="nav sm" class:active={on} aria-current={on ? 'page' : undefined} title={l.label} href={l.href} onclick={(e) => nav(e, l.href)}>
						<l.icon size={14} strokeWidth={1.75} /><span class="truncate">{l.label}</span>{#if l.href === '/web' && counts.web}<em class="badge"><span aria-hidden="true">{counts.web}</span><span class="sr-only">, {counts.web} watched bookmarks changed</span></em>{/if}
					</a>
				{/each}
			</div>
		{/if}
	</nav>
	{#if session.user}
		<div class="who">
			<span class="av" aria-hidden="true">{session.user.username.slice(0, 1).toUpperCase()}</span>
			<a class="nm truncate" href="/settings?s=account" onclick={(e) => nav(e, '/settings?s=account')} title="Account settings">{session.user.username}</a>
			<a class="icon-btn" class:on={path === '/settings'} aria-current={path === '/settings' ? 'page' : undefined} href="/settings" title="Settings" aria-label="Settings" onclick={(e) => nav(e, '/settings')}><Settings size={15} strokeWidth={1.75} /></a>
			<button class="icon-btn" title="Sign out" aria-label="Sign out" onclick={logout}><LogOut size={14} /></button>
		</div>
	{/if}

	<!-- svelte-ignore a11y_no_static_element_interactions -->
	<div class="resizer" onpointerdown={startResize}></div>
</aside>

<style>
	/* A step under the page, so the work leads. Rows are ruled, not pills; the page you are on carries the
	   level line at the sidebar's edge. */
	.sidebar { position: relative; flex: none; display: flex; flex-direction: column; height: 100%; background: var(--bg-side); border-right: 1px solid var(--border); user-select: none; }
	.top { padding: 2px 8px 4px; }
	.nav { position: relative; display: flex; align-items: center; gap: 9px; width: 100%; height: var(--row-h); padding: 0 8px; border-radius: var(--r-sm); color: var(--text-2); text-decoration: none; }
	.nav:hover { background: var(--hover); color: var(--text); }
	.nav.active { background: var(--active); color: var(--text); }
	.nav.active::before { content: ''; position: absolute; left: -8px; top: 5px; bottom: 5px; width: var(--level-w); background: var(--level); border-radius: 0 1px 1px 0; }
	.nav span { flex: 1; text-align: left; }
	.intel :global(.sparkle) { transition: transform .35s var(--ease); }
	.intel:hover :global(.sparkle) { transform: rotate(45deg) scale(1.08); }
	/* Counts are readouts: bare mono numerals, in the accent when something is due. */
	.badge { font: 600 12px var(--font-num); font-style: normal; min-width: 14px; text-align: right; color: var(--text-3); }
	.badge.due { color: var(--accent); }
	.split { display: flex; align-items: center; gap: 2px; }
	.split .nav { flex: 1; }
	.more { width: 24px; height: 24px; color: var(--text-3); }
	/* Search looks like the field it opens. */
	.nav.searchbox { height: 30px; margin: 4px 0 6px; padding: 0 8px 0 9px; color: var(--text-3); background: var(--bg); border: 1px solid var(--field-border); transition: border-color 0.12s var(--ease); }
	.nav.searchbox:hover { color: var(--text-2); background: var(--bg); border-color: var(--accent); }
	.nav.searchbox kbd { opacity: 1; }
	/* New page: a row in ink with the accent on its + (the one filled accent control lives on the page). */
	.nav.cta { color: var(--text); font-weight: 650; }
	.nav.cta :global(svg) { color: var(--accent); }
	.nav kbd { opacity: 0; border: 0; background: none; padding: 0; transition: opacity 0.12s; }
	.nav:hover kbd, .nav.cta kbd { opacity: 1; }
	.scroll { flex: 1; min-height: 120px; overflow-y: auto; padding: 0 8px 12px; }
	.sec-row { display: flex; align-items: center; }
	.sec-row :global(.sec) { flex: 1; }
	/* A section head: sentence case, then a hairline ruled out to the edge. The chevron shows on hover. */
	.sec { display: flex; align-items: center; gap: 6px; width: 100%; padding: 14px 4px 5px 2px; font-size: 12.5px; font-weight: 650; color: var(--text-3); }
	.sec span { flex: none; }
	.sec::after { content: ''; flex: 1; height: 1px; background: var(--border); }
	.sec:hover { color: var(--text-2); }
	.sec :global(svg) { flex: none; transition: transform 0.12s var(--ease), opacity 0.12s; opacity: 0; margin-right: -4px; }
	.sec:hover :global(svg), .sec:focus-visible :global(svg), .sec[aria-expanded='false'] :global(svg) { opacity: 1; }
	.sec :global(svg.open) { transform: rotate(90deg); }
	.add { width: 22px; height: 22px; margin-top: 9px; }
	.hint { padding: 6px 8px; color: var(--text-3); text-align: left; }
	.hint:hover { color: var(--text-2); }
	.index { flex: none; padding: 0 8px 6px; border-top: 1px solid var(--border); container-type: inline-size; }
	.index .sec { padding-top: 8px; }
	/* Three columns once the sidebar is wide enough for "Bookmarks", so the index takes three rows, not five,
	   and the page tree above keeps the height. */
	.grid { display: grid; grid-template-columns: 1fr 1fr; gap: 1px 2px; }
	@container (min-width: 250px) { .grid { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
	.nav.sm { height: 24px; gap: 6px; padding: 0 6px; font-size: 12.5px; }
	.nav.sm.active::before { left: 0; top: 4px; bottom: 4px; }
	/* On a short window the page tree needs the height: the index folds to one row of icons. Each keeps its
	   name for screen readers and as a tooltip. */
	@media (max-height: 820px) {
		.grid { grid-template-columns: none; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); gap: 1px; }
		.nav.sm { justify-content: center; padding: 0; height: 28px; }
		.nav.sm span { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
		.nav.sm .badge { position: absolute; top: 1px; right: 1px; font-size: 9.5px; }
		.nav.sm.active::before { left: 3px; right: 3px; top: auto; bottom: 0; width: auto; height: var(--level-w); }
	}
	.who { flex: none; display: flex; align-items: center; gap: 6px; height: 42px; padding: 0 8px 0 10px; border-top: 1px solid var(--border); }
	.av { flex: none; width: 20px; height: 20px; display: grid; place-items: center; border-radius: var(--r-sm); font-size: 11px; font-weight: 700; color: var(--text-2); background: var(--surface-2); box-shadow: inset 0 0 0 1px var(--border-strong); }
	.nm { flex: 1; color: var(--text-2); text-decoration: none; }
	.nm:hover { color: var(--text); }
	.resizer { position: absolute; top: 0; right: -3px; width: 6px; height: 100%; cursor: col-resize; z-index: 5; }
	.resizer:hover, .resizing .resizer { background: color-mix(in srgb, var(--accent) 40%, transparent); }
</style>
