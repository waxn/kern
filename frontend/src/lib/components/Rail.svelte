<script lang="ts">
	// The rail: every part of Kern down the far left, on every page, beside the sidebar of the part you
	// are in. The part you are in is a tab cut from the sidebar next to it (a dictionary's thumb index).
	// Parts this address serves come first; after a thin rule, the parts on Kern's other addresses (on one
	// address: the tools, Files to Bookmarks). A part here replaces the open tab (a modified click still
	// opens a new one); a part on another address is a plain link in this tab.
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import { AppWindow, Calendar, CircleCheck, FolderOpen, GitBranch, Globe, Mail, NotebookPen, Search } from '@lucide/svelte';
	import { mailToday, watchMailToday } from '#lib/mail/badge.svelte.js';
	import { counts } from '#lib/learn/util.svelte.ts';
	import { isShared } from '#lib/state/mode.ts';
	import { partOf } from '#lib/state/parts.ts';
	import { prefs } from '#lib/state/prefs.svelte.ts';
	import { safeNext, session } from '#lib/state/session.svelte.ts';
	import { addresses, link, searchHref, separate, surface } from '#lib/state/surface.ts';
	import { open } from '#lib/state/tabs.ts';
	import { ui } from '#lib/state/ui.svelte.ts';

	type Key = 'search' | 'notes' | 'tasks' | 'calendar' | 'mail' | 'files' | 'git' | 'apps' | 'web';
	type Item = { key: Key; label: string; href: string; icon: typeof Mail; badge?: number; badgeLabel?: string; tool?: boolean };

	onMount(() => watchMailToday());

	const path = $derived(page.url.pathname);
	const unread = $derived((mailToday as { data?: { unread?: number } }).data?.unread ?? 0);

	/** The part a page belongs to. Home, Settings and Intelligence keep the side you came from. */
	function current(p: string): Key {
		if (p === '/mail' || p.startsWith('/mail/')) return 'mail';
		if (p === '/tasks') return 'tasks';
		if (p === '/calendar') return 'calendar';
		if (p === '/files') return 'files';
		if (p === '/git' || p.startsWith('/git/')) return 'git';
		if (p === '/apps' || p.startsWith('/apps/')) return 'apps';
		if (p === '/web') return 'web';
		if (p === '/home' || (p === '/' && surface() === 'home')) return 'search';
		if (surface() === 'mail' || (isShared(p) && prefs.appMode === 'mail')) return 'mail';
		return 'notes';
	}
	const on = $derived(current(path));

	const items = $derived.by(() => {
		const site = session.site;
		// Notes opens where it was left (a page of Notes itself: Calendar and Files have their own items).
		// Saved paths are checked like a sign-in redirect (safeNext): only a path on this site becomes a link.
		const last = safeNext(prefs.lastNotesPath) ?? '/';
		const lastPath = last.split(/[?#]/)[0];
		const notesPath = partOf(lastPath, 'all') === 'notes' && !['/tasks', '/web'].includes(lastPath) && !lastPath.startsWith('/git') ? last : '/';
		const mailLast = safeNext(prefs.lastMailPath);
		const mailPath = mailLast && /^\/mail(\/|$|\?)/.test(mailLast) ? mailLast : '/mail/inbox';
		const onNotes = surface() === 'notes' || surface() === 'all';
		const all: (Item | false)[] = [
			{ key: 'notes', label: 'Notes', href: onNotes ? notesPath : (addresses().notes ?? '') + notesPath, icon: NotebookPen },
			{ key: 'tasks', label: 'Tasks', href: link('/tasks'), icon: CircleCheck, badge: surface() === 'mail' ? 0 : counts.today, badgeLabel: 'due today' },
			{ key: 'calendar', label: 'Calendar', href: link('/calendar'), icon: Calendar },
			site?.allow_mail !== false &&
				{ key: 'mail', label: 'Mail', href: link(mailPath), icon: Mail, badge: unread, badgeLabel: 'unread' },
			{ key: 'files', label: 'Files', href: link('/files'), icon: FolderOpen, tool: true },
			{ key: 'git', label: 'Git', href: link('/git'), icon: GitBranch, tool: true },
			!!site?.apps && { key: 'apps', label: 'Apps', href: link('/apps'), icon: AppWindow, tool: true },
			{ key: 'web', label: 'Web', href: link('/web'), icon: Globe, tool: true, badge: surface() === 'mail' ? 0 : counts.web, badgeLabel: 'watched bookmarks changed' },
			!!searchHref() && { key: 'search', label: 'Search', href: searchHref()!, icon: Search }
		];
		return all.filter((p): p is Item => !!p);
	});
	// A full URL means another address serves it.
	const away = (p: Item) => /^https?:/.test(p.href);
	const groups = $derived.by(() => {
		const there = items.filter(away);
		if (there.length) return [items.filter((p) => !away(p)), there];
		return [items.filter((p) => !p.tool), items.filter((p) => p.tool)];
	});

	function go(e: MouseEvent, p: Item) {
		ui.mobileNav = false;
		if (away(p)) return; // the browser loads the other address in this tab
		e.preventDefault();
		if (p.key === 'notes') prefs.appMode = 'notes';
		open(p.href, e);
	}
</script>

<nav class="rail" aria-label="Parts">
	{#each groups as group, g (g)}
		{#if g && group.length}<hr />{/if}
		{#each group as p (p.key)}
			<a class="part" class:on={on === p.key} aria-current={on === p.key ? 'page' : undefined} href={p.href} title={p.label} onclick={(e) => go(e, p)}>
				<p.icon size={18} strokeWidth={1.75} />
				<span class="lbl">{p.label}</span>
				{#if p.badge}<em class="n"><span aria-hidden="true">{p.badge > 99 ? '99+' : p.badge}</span><span class="sr-only">, {p.badge} {p.badgeLabel}</span></em>{/if}
			</a>
		{/each}
	{/each}
</nav>

<style>
	/* A step under the sidebar. --join is the ground to the rail's right, so the current part's tab is
	   cut from it (AppShell sets it: the sidebar, or the page when the sidebar is hidden). */
	.rail { flex: none; width: 64px; height: 100%; display: flex; flex-direction: column; gap: 2px; padding: 8px 0 8px 6px; overflow-y: auto; scrollbar-width: none; background: var(--bg-rail); user-select: none; }
	.rail::-webkit-scrollbar { display: none; }
	.part { position: relative; flex: none; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 4px; height: 50px; margin-right: 6px; border-radius: var(--r-md); color: var(--text-2); text-decoration: none; }
	.part:hover { color: var(--text); background: var(--hover); }
	.part:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
	/* Small text: in --text-2, the sidebar rows' ink, so it reads at 4.5:1 or better on the rail (theme.test.ts). */
	.lbl { font-size: 10.5px; font-weight: 550; line-height: 1; letter-spacing: 0.01em; }
	/* The part you are in: the sidebar's own ground reaching out to the rail, with curved corners where
	   the tab meets it. */
	/* Same box as every other item, so the icon stays centred: the 6px to the sidebar is a shadow. */
	.part.on { border-radius: var(--r-md) 0 0 var(--r-md); background: var(--join, var(--bg-side)); box-shadow: 6px 0 0 var(--join, var(--bg-side)); color: var(--text); }
	.part.on :global(svg) { color: var(--accent); }
	.part.on::before, .part.on::after { content: ''; position: absolute; right: -6px; width: 10px; height: 10px; pointer-events: none; }
	.part.on::before { top: -10px; background: radial-gradient(circle at 0 0, transparent 9.5px, var(--join, var(--bg-side)) 10px); }
	.part.on::after { bottom: -10px; background: radial-gradient(circle at 0 100%, transparent 9.5px, var(--join, var(--bg-side)) 10px); }
	.n { position: absolute; top: 5px; left: calc(50% + 5px); min-width: 16px; height: 15px; padding: 0 4px; border-radius: 99px; font: 650 10px/15px var(--font-num); font-style: normal; text-align: center; color: var(--text); background: var(--surface-2); box-shadow: 0 0 0 2px var(--bg-rail); }
	.part.on .n { box-shadow: 0 0 0 2px var(--join, var(--bg-side)); color: var(--accent); }
	hr { flex: none; width: 28px; height: 1px; margin: 7px auto 7px 12px; border: 0; background: var(--border-strong); }
	/* A short window: smaller items, labels kept. */
	@media (max-height: 600px) {
		.part { height: 42px; gap: 2px; }
		.part :global(svg) { width: 16px; height: 16px; }
	}
	@media (forced-colors: active) {
		.part.on { outline: 2px solid Highlight; outline-offset: -2px; }
		.part.on::before, .part.on::after { display: none; }
	}
</style>
