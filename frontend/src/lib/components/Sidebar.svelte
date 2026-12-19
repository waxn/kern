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
		{ href: '/web', label: 'Bookmarks', icon: Globe },
		{ href: '/graph', label: 'Graph', icon: Network },
		{ href: '/templates', label: 'Templates', icon: LayoutTemplate },
		{ href: '/files', label: 'Files', icon: FolderOpen },
		{ href: '/git', label: 'Git', icon: GitBranch },
		...(session.site?.apps ? [{ href: '/apps', label: 'Apps', icon: AppWindow }] : []),
		{ href: '/tags', label: 'Tags', icon: Hash },
		{ href: '/archive', label: 'Archive', icon: Archive },
		{ href: '/trash', label: 'Trash', icon: Trash2 },
		{ href: '/settings', label: 'Settings', icon: Settings }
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
	<button class="sec" onclick={() => (prefs.sections[key] = !prefs.sections[key])}>
		<ChevronRight size={11} class={prefs.sections[key] ? '' : 'open'} />{label}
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
		<a class="nav" class:active={path === '/'} href="/" onclick={(e) => nav(e, '/')}>
			<House size={15} strokeWidth={1.75} /><span>Home</span>
		</a>
		<a class="nav" class:active={path === '/tasks'} href="/tasks" onclick={(e) => nav(e, '/tasks')}>
			<CircleCheck size={15} strokeWidth={1.75} /><span>Tasks</span>{#if counts.today}<em class="badge">{counts.today}</em>{/if}
		</a>
		<a class="nav" class:active={path === '/calendar'} href="/calendar" onclick={(e) => nav(e, '/calendar')}>
			<Calendar size={15} strokeWidth={1.75} /><span>Calendar</span>
		</a>
		<a class="nav" class:active={path === '/cards' || path === '/review'} href="/cards" onclick={(e) => nav(e, '/cards')}>
			<Layers size={15} strokeWidth={1.75} /><span>Flashcards</span>{#if counts.due}<em class="badge">{counts.due}</em>{/if}
		</a>
		<a class="nav intel" class:active={path === '/intelligence'} href="/intelligence" onclick={(e) => nav(e, '/intelligence')}>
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
					<a class="nav saved" class:active={path === '/search' && page.url.searchParams.get('q') === s.q} {href} onclick={(e) => nav(e, href)}>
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

	<nav class="foot">
		{#each links as l (l.href)}
			<a class="nav" class:active={path === l.href || (l.href === '/tags' && path.startsWith('/tag/')) || (l.href === '/git' && path.startsWith('/git/')) || (l.href === '/apps' && path.startsWith('/apps/'))} href={l.href} title={l.label} onclick={(e) => nav(e, l.href)}>
				<l.icon size={15} strokeWidth={1.75} /><span>{l.label}</span>{#if l.href === '/web' && counts.web}<em class="badge" title="Watched bookmarks with changes">{counts.web}</em>{/if}
			</a>
		{/each}
		{#if session.user}
			<div class="who">
				<span class="av">{session.user.username.slice(0, 1).toUpperCase()}</span>
				<a class="nm truncate" href="/settings?s=account" onclick={(e) => nav(e, '/settings?s=account')} title="Account settings">{session.user.username}</a>
				<button class="icon-btn" title="Sign out" aria-label="Sign out" onclick={logout}><LogOut size={14} /></button>
			</div>
		{/if}
	</nav>

	<!-- svelte-ignore a11y_no_static_element_interactions -->
	<div class="resizer" onpointerdown={startResize}></div>
</aside>

<style>
	.sidebar { position: relative; flex: none; display: flex; flex-direction: column; height: 100%; background: var(--bg-side); border-right: 1px solid var(--border); user-select: none; }
	.top, .foot { padding: 2px 6px; }
	.foot { border-top: 1px solid var(--border); padding: 6px; }
	.nav { display: flex; align-items: center; gap: 8px; width: 100%; height: var(--row-h); padding: 0 8px; border-radius: var(--radius-sm); color: var(--text-2); text-decoration: none; }
	.nav:hover { background: var(--hover); color: var(--text); }
	.nav.active { background: var(--active); color: var(--text); }
	.nav span { flex: 1; text-align: left; }
	.intel :global(.sparkle) { transition: transform .35s var(--ease); }
	.intel:hover :global(.sparkle) { transform: rotate(45deg) scale(1.08); }
	.badge { font-style: normal; min-width: 18px; padding: 0 5px; border-radius: var(--r-md); font-size: 11px; font-weight: 600; text-align: center; color: var(--accent); background: color-mix(in srgb, var(--accent) 15%, transparent); }
	.split { display: flex; align-items: center; }
	.split .nav { flex: 1; }
	.more { width: 22px; height: 22px; margin-left: 2px; }
	/* Search looks like the field it opens: a recessed box that lights up like the focused field on hover. */
	.nav.searchbox { height: 30px; margin: 3px 0 5px; padding: 0 10px 0 11px; border-radius: var(--r-full); color: var(--text-3); background: var(--bg); border: 1px solid var(--border); box-shadow: inset 0 1px 2px rgb(0 0 0 / 0.08); transition: border-color 0.12s var(--ease), box-shadow 0.12s var(--ease); }
	.nav.searchbox:hover { color: var(--text-2); background: var(--bg); border-color: color-mix(in srgb, var(--accent) 55%, var(--border)); box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 16%, transparent); }
	.nav.searchbox kbd { opacity: 1; }
	/* The thing you came to do: filled with the accent, the one coloured row in the sidebar. */
	.nav.cta { padding: 0 10px 0 11px; border-radius: var(--r-full); color: var(--on-accent, #17130c); background: var(--accent); font-weight: 600; margin-bottom: 2px; }
	.nav.cta:hover { color: var(--on-accent, #17130c); background: color-mix(in srgb, var(--accent) 88%, white); }
	.nav.cta kbd { color: inherit; opacity: 0.55; }
	.nav.cta:hover kbd { opacity: 0.8; }
	.split .more { color: var(--text-3); }
	.nav kbd { opacity: 0; border: 0; background: none; transition: opacity 0.12s; }
	.nav:hover kbd { opacity: 1; }
	.scroll { flex: 1; min-height: 120px; overflow-y: auto; padding: 0 6px 12px; }
	/* Short windows: the ten fixed links under the page list collapse into an icon grid (labels
	   become tooltips) so the list of pages, the part you use, keeps the room — like Mail's. */
	@media (max-height: 860px) {
		.foot { display: flex; flex-wrap: wrap; gap: 2px; padding: 4px 6px; }
		.foot .nav { width: 32px; height: 30px; padding: 0; justify-content: center; position: relative; }
		.foot .nav span { display: none; }
		.foot .nav .badge { position: absolute; top: 1px; right: -1px; min-width: 14px; padding: 0 3px; font-size: 9.5px; }
		.who { flex: 1 0 100%; margin-top: 2px; padding-top: 4px; }
	}
	.sec-row { display: flex; align-items: center; }
	.sec-row :global(.sec) { flex: 1; }
	.sec { display: flex; align-items: center; gap: 4px; width: 100%; padding: 14px 8px 4px; font-size: 11px; font-weight: 600; letter-spacing: 0.05em; text-transform: uppercase; color: var(--text-3); }
	.sec:hover { color: var(--text-2); }
	.sec :global(svg) { transition: transform 0.12s var(--ease); }
	.sec :global(svg.open) { transform: rotate(90deg); }
	.add { width: 20px; height: 20px; margin-top: 10px; margin-right: 4px; }
	.hint { padding: 6px 10px; color: var(--text-3); text-align: left; }
	.hint:hover { color: var(--text-2); }
	.who { display: flex; align-items: center; gap: 8px; margin-top: 4px; padding: 5px 2px 0 8px; border-top: 1px solid var(--border); }
	.av { flex: none; width: 20px; height: 20px; display: grid; place-items: center; border-radius: 50%; font-size: 11px; font-weight: 650; color: var(--accent); background: color-mix(in srgb, var(--accent) 15%, var(--surface-2)); }
	.nm { flex: 1; color: var(--text-2); text-decoration: none; }
	.nm:hover { color: var(--text); }
	.resizer { position: absolute; top: 0; right: -3px; width: 6px; height: 100%; cursor: col-resize; z-index: 5; }
	.resizer:hover, .resizing .resizer { background: color-mix(in srgb, var(--accent) 40%, transparent); }
</style>
