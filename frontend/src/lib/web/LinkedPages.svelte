<script lang="ts">
	/* The pages saved with a bookmark: the ones it links to, and theirs, as a tree. Shown inside
	   Kern when clicked (and links between saved pages keep you inside the archive). */
	import { ChevronRight, Layers, RefreshCw, Search, Square, TriangleAlert } from '@lucide/svelte';
	import { api } from '#lib/api.ts';
	import { ui } from '#lib/state/ui.svelte.ts';
	import { fileSize } from '#lib/util.ts';
	import { DEPTHS, type Crawl, type SavedPage } from './types.ts';

	let {
		id, crawl, current, onopen, onupdate, ontitle
	}: {
		id: string; crawl: Crawl; current: number | null;
		onopen: (p: SavedPage | null) => void; onupdate: (c: Crawl) => void; ontitle?: (title: string) => void;
	} = $props();

	let pages = $state<SavedPage[]>([]);
	let q = $state('');
	let depth = $state(2);
	let starting = $state(false);
	let collapsed = $state<Record<number, boolean>>({});
	let poll: ReturnType<typeof setInterval> | undefined;

	$effect(() => {
		depth = crawl.depth || 2;
	});

	async function load(polling = false) {
		try {
			const r = await api.get<{ crawl: Crawl; pages: SavedPage[] }>(`/web/${id}/pages` + (q.trim() ? `?q=${encodeURIComponent(q.trim())}` : ''));
			pages = r.pages;
			if (r.crawl.status !== crawl.status || r.crawl.pages !== crawl.pages || r.crawl.progress.done !== crawl.progress.done) onupdate(r.crawl);
		} catch (e) {
			if (polling) clearInterval(poll); // offline: stop asking every 2 s instead of a toast each time
			ui.error(e);
		}
	}
	$effect(() => {
		void id; void q;
		const t = setTimeout(() => load(), q ? 200 : 0);
		return () => clearTimeout(t);
	});
	// While a crawl runs, keep the list and the progress current.
	$effect(() => {
		clearInterval(poll);
		// Hidden tab: skip the poll; the next tick after it is shown again brings the list up to date.
		if (busy) poll = setInterval(() => document.visibilityState === 'visible' && load(true), 2000);
		return () => clearInterval(poll);
	});

	// Stop a crawl that is running: what it saved so far stays.
	async function stop() {
		try {
			const d = await api.post<{ crawl: Crawl }>(`/web/${id}/pages`, { stop: true });
			onupdate(d.crawl);
		} catch (e) {
			ui.error(e);
		}
	}

	async function start() {
		starting = true;
		try {
			const d = await api.post<{ crawl: Crawl }>(`/web/${id}/pages`, { depth });
			onupdate(d.crawl);
			pages = [];
		} catch (e) {
			ui.error(e);
		}
		starting = false;
	}

	const host = (u: string) => { try { return new URL(u).hostname.replace(/^www\./, ''); } catch { return u; } };
	const path = (u: string) => { try { const x = new URL(u); return x.pathname + x.search; } catch { return u; } };
	// Searching shows a flat list; otherwise the tree, children under the page that links to them.
	let byParent = $derived.by(() => {
		const m = new Map<number | null, SavedPage[]>();
		const ids = new Set(pages.map((p) => p.id));
		for (const p of pages) {
			const k = p.parent != null && ids.has(p.parent) ? p.parent : null;
			if (!m.has(k)) m.set(k, []);
			m.get(k)!.push(p);
		}
		return m;
	});
	let flat = $derived(q.trim() !== '');
	let top = $derived(flat ? pages : (byParent.get(null) ?? []));
	// The open page's title, for the page above (it may have been reached by a link inside the archive).
	$effect(() => {
		const cur = pages.find((x) => x.id === current);
		if (cur) ontitle?.(cur.title || cur.url);
	});
	let p = $derived(crawl.progress);
	let busy = $derived(crawl.status === 'running' || crawl.status === 'stopping');
	const WHY: Record<string, string> = {
		asked: 'stopped by you', pages: 'page limit reached', bytes: 'size limit reached', disk: 'stopped to keep disk space free'
	};
</script>

{#snippet row(pg: SavedPage, level: number)}
	{@const kids = byParent.get(pg.id) ?? []}
	<div class="row" class:on={current === pg.id} class:bad={pg.status !== 'done'} style:padding-left="{6 + level * 16}px">
		{#if kids.length && !flat}
			<button class="tw" class:open={!collapsed[pg.id]} title={collapsed[pg.id] ? 'Show' : 'Hide'} onclick={() => (collapsed[pg.id] = !collapsed[pg.id])}><ChevronRight size={12} /></button>
		{:else}<span class="tw"></span>{/if}
		<button class="pg" disabled={pg.status !== 'done'} title={pg.status === 'done' ? pg.url : pg.error} onclick={() => onopen(pg)}>
			<span class="t truncate">{#if pg.status !== 'done'}<TriangleAlert size={11} />{/if}{pg.title || path(pg.url)}</span>
			<span class="u truncate faint">{host(pg.url)}{path(pg.url) !== '/' ? path(pg.url) : ''}</span>
		</button>
		{#if kids.length && !flat}<span class="n faint">{kids.length}</span>{/if}
	</div>
	{#if kids.length && !flat && !collapsed[pg.id]}
		{#each kids as k (k.id)}{@render row(k, level + 1)}{/each}
	{/if}
{/snippet}

<section class="lp">
	<div class="head">
		<Layers size={14} />
		<b>Linked pages</b>
		{#if crawl.pages}<span class="faint">{crawl.pages} saved</span>{/if}
		<span class="grow"></span>
		<select bind:value={depth} aria-label="How deep to save" disabled={busy}>
			{#each DEPTHS.slice(1) as [d, label] (d)}<option value={d}>{label}</option>{/each}
		</select>
		{#if busy}
			<button class="btn" disabled={crawl.status === 'stopping'} onclick={stop}><Square size={12} />{crawl.status === 'stopping' ? 'Stopping…' : 'Stop'}</button>
		{:else}
			<button class="btn" disabled={starting} onclick={start}>
				<RefreshCw size={13} />{crawl.pages || crawl.status ? 'Save again' : 'Save them'}
			</button>
		{/if}
	</div>

	{#if busy}
		<div class="prog">
			<div class="bar"><div style:width="{p.done ? Math.min(100, (100 * (p.done ?? 0)) / ((p.done ?? 0) + (p.queued ?? 1))) : 3}%"></div></div>
			<span class="faint small truncate">{p.done ?? 0} saved{p.failed ? `, ${p.failed} failed` : ''}{p.queued ? ` · ${p.queued} to go` : ''}{p.bytes ? ` · ${fileSize(p.bytes)}` : ''} · layer {p.depth ?? 1} · {p.current ? host(p.current) + path(p.current) : 'starting…'}</span>
		</div>
	{:else if crawl.status === 'error'}
		<p class="small err">Stopped early: {p.error}</p>
	{:else if crawl.status === 'done' && !crawl.pages}
		<p class="small faint">No linked pages could be saved.</p>
	{:else if !crawl.status}
		<p class="small faint">Save the pages this one links to as well (a blog's posts, and the pages they link to), to read them here later.</p>
	{/if}

	{#if pages.length || q}
		<div class="search"><Search size={13} class="faint" /><input bind:value={q} placeholder="Search saved pages…" /></div>
		<div class="tree">
			<div class="row" class:on={current === null}>
				<span class="tw"></span>
				<button class="pg" onclick={() => onopen(null)}><span class="t">This bookmark</span></button>
			</div>
			{#each top as pg (pg.id)}{@render row(pg, flat ? 0 : 1)}{/each}
			{#if !pages.length}<p class="small faint pad">Nothing matches.</p>{/if}
		</div>
		{#if crawl.status === 'done' && p.bytes}<p class="small faint">{fileSize(p.bytes)} on disk{p.skipped ? ` · ${p.skipped} more links not followed (${WHY[p.stopped ?? ''] ?? 'limit reached'})` : ''}</p>{/if}
	{/if}
</section>

<style>
	.lp { display: flex; flex-direction: column; gap: 8px; margin-top: 14px; padding: 10px; border: 1px solid var(--border); border-radius: var(--r-md); }
	.head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 13.5px; }
	.grow { flex: 1; }
	select { border: 1px solid var(--field-border); border-radius: var(--radius); padding: 3px 6px; font: inherit; font-size: 12.5px; background: var(--surface); color: var(--text); }
	.small { font-size: 12.5px; margin: 0; }
	.err { color: var(--danger, #c0392b); }
	.prog { display: flex; flex-direction: column; gap: 4px; }
	.bar { height: 5px; border-radius: 3px; overflow: hidden; background: color-mix(in srgb, var(--text-3) 25%, transparent); }
	.bar div { height: 100%; background: var(--accent); transition: width 0.4s var(--ease); }
	.search { display: flex; align-items: center; gap: 6px; border: 1px solid var(--field-border); border-radius: var(--radius); padding: 0 8px; }
	.search input { flex: 1; border: 0; outline: 0; background: none; color: inherit; font: inherit; font-size: 13px; height: 28px; }
	.tree { display: flex; flex-direction: column; max-height: 420px; overflow: auto; }
	.row { display: flex; align-items: center; gap: 2px; border-radius: var(--r-sm); }
	.row:hover { background: var(--hover); }
	.row.on { background: color-mix(in srgb, var(--accent) 14%, transparent); }
	.tw { flex: none; display: grid; place-items: center; width: 18px; height: 18px; border-radius: var(--r-xs); color: var(--text-3); }
	button.tw { cursor: pointer; }
	.tw :global(svg) { transition: transform 0.12s; }
	.tw.open :global(svg) { transform: rotate(90deg); }
	.pg { flex: 1; min-width: 0; display: flex; flex-direction: column; align-items: flex-start; padding: 4px 4px; border: 0; background: none; color: var(--text); font: inherit; text-align: left; cursor: pointer; }
	.pg:disabled { cursor: default; opacity: 0.6; }
	.t { font-size: 13px; display: inline-flex; align-items: center; gap: 4px; max-width: 100%; }
	.u { font-size: 11.5px; max-width: 100%; }
	.n { font-size: 11px; padding: 0 6px; }
	.truncate { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
	.pad { padding: 6px; }
</style>
