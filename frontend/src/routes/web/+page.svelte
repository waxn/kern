<script lang="ts">
	import { ArrowLeft, Bookmark, Check, Download, ExternalLink, Eye, FileText, Film, History as HistoryIcon, Image as ImageIcon, Layers, Maximize2, Minimize2, Play, Plus, RefreshCw, Search, Trash2, X } from '@lucide/svelte';
	import { player } from '#lib/files/player.svelte.ts';
	import LinkedPages from '#lib/web/LinkedPages.svelte';
	import { onDestroy, onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, qs } from '#lib/api.ts';
	import { counts } from '#lib/learn/util.svelte.ts';
	import { ui } from '#lib/state/ui.svelte.ts';
	import { ws } from '#lib/state/workspace.svelte.ts';
	import { fullDate, relTime } from '#lib/util.ts';
	import History from '#lib/web/History.svelte';
	import WatchPanel from '#lib/web/WatchPanel.svelte';
	import { DEPTHS, type Crawl, type Monitor, type MonitorSummary, type SavedPage, type Version } from '#lib/web/types.ts';

	type Kind = 'web' | 'video' | 'image' | 'mixed';
	interface Todo { text: string; done: boolean }
	interface Progress {
		phase?: 'starting' | 'video' | 'audio' | 'merging'; part?: number; parts?: number; percent?: number | null;
		downloaded?: number; total?: number | null; speed?: number | null; eta?: number | null;
	}
	interface Item {
		id: string; url: string; title: string; kind: Kind; thumbnail: string; duration: number | null;
		author: string; description: string; is_processed: boolean; error_message: string | null;
		video_status: '' | 'downloading' | 'done' | 'error'; video_url: string; created_at: string; updated_at?: string;
		video_progress: Progress | null;
		todo_count: number;
		tags: string[];
		monitor: MonitorSummary | null;
	}
	interface Detail extends Omit<Item, 'monitor'> {
		has_html: boolean; has_snapshot: boolean; notes: string; todos: Todo[]; video_format: 'best' | 'audio'; video_quality: '' | '1080p' | '720p' | '480p';
		monitor: Monitor; versions: number; crawl: Crawl;
	}

	let list = $state<Item[]>([]);
	let loaded = $state(false);
	let q = $state('');
	let kind = $state('');
	let view = $state<'grid' | 'list'>('grid');
	let show = $state<'' | 'watched' | 'changed'>('');
	let tag = $state(page.url.searchParams.get('tag') ?? '');
	let newUrl = $state('');
	let adding = $state(false);
	// How many layers of linked pages a new bookmark saves with it (remembered on this device).
	let newDepth = $state(2);
	try { const d = localStorage.getItem('kern:web-depth'); if (d != null) newDepth = Math.max(0, Math.min(3, +d)); } catch { /* storage unavailable */ }
	// A saved linked page shown in place of the bookmark (?page=<id>), and the reader at full size.
	let pageId = $state<number | null>(null);
	let pageTitle = $state('');
	let expanded = $state(false);
	let tagText = $state('');
	// A saved version shown in place of the current page.
	let viewing = $state<Version | null>(null);

	let detail = $state<Detail | null>(null);
	let html = $state('');
	let title = $state('');
	let author = $state('');
	let description = $state('');
	let notes = $state('');
	let todoText = $state('');
	let poll: ReturnType<typeof setInterval> | undefined;
	// The online player loads only when asked, so opening a bookmark contacts no video site.
	let playing = $state(false);

	/** Privacy-enhanced embed URL for videos we know how to play in place. */
	function embedUrl(raw: string): string | null {
		let u: URL;
		try {
			u = new URL(raw);
		} catch {
			return null;
		}
		const host = u.hostname.replace(/^(www|m|music)\./, '');
		const start = (() => {
			const t = u.searchParams.get('t') ?? u.searchParams.get('start') ?? '';
			const m = t.match(/^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s?)?$/);
			const secs = m ? (+(m[1] ?? 0)) * 3600 + (+(m[2] ?? 0)) * 60 + (+(m[3] ?? 0)) : 0;
			return secs ? `&start=${secs}` : '';
		})();
		let id: string | null = null;
		if (host === 'youtu.be') id = u.pathname.slice(1).split('/')[0];
		else if (host === 'youtube.com' || host === 'youtube-nocookie.com') {
			id = u.searchParams.get('v') ?? u.pathname.match(/^\/(?:embed|shorts|live|v)\/([^/?#]+)/)?.[1] ?? null;
		}
		if (id && /^[\w-]{6,20}$/.test(id)) return `https://www.youtube-nocookie.com/embed/${id}?autoplay=1&rel=0${start}`;
		if (host === 'vimeo.com' || host === 'player.vimeo.com') {
			const v = u.pathname.match(/(?:^|\/)(\d{5,})(?:\/|$)/)?.[1];
			if (v) return `https://player.vimeo.com/video/${v}?autoplay=1&dnt=1`;
		}
		return null;
	}

	const kinds: { id: string; label: string }[] = [
		{ id: '', label: 'All' }, { id: 'web', label: 'Pages' }, { id: 'video', label: 'Videos' }, { id: 'image', label: 'Images' }
	];
	const icons = { web: FileText, video: Film, image: ImageIcon, mixed: Bookmark };

	async function load() {
		try {
			list = await api.get<Item[]>('/web/list' + qs({ q, kind, show, tag }));
		} catch (e) {
			ui.error(e);
		}
		loaded = true;
	}
	onMount(() => {
		const id = page.url.searchParams.get('open');
		if (id) open(id, page.url.searchParams.get('page'));
	});
	// Links between saved pages (and the browser's back button) change ?open / ?page.
	$effect(() => {
		const id = page.url.searchParams.get('open');
		const pg = page.url.searchParams.get('page');
		if (!id || !detail) return;
		if (id !== detail.id) open(id, pg);
		else pageId = pg ? +pg : null;
	});
	onDestroy(() => clearInterval(poll));
	$effect(() => {
		void q; void kind; void show; void tag;
		const t = setTimeout(load, 150);
		return () => clearTimeout(t);
	});

	function setDetail(d: Detail) {
		detail = d;
		title = d.title; author = d.author; description = d.description; notes = d.notes;
		clearInterval(poll);
		if (d.video_status === 'downloading') poll = setInterval(() => document.visibilityState === 'visible' && refresh(), 1000);
	}

	async function refresh() {
		if (!detail) return;
		const id = detail.id;
		try {
			const d = await api.get<Detail>('/web/' + id);
			if (detail?.id !== id) return; // another bookmark was opened meanwhile
			const was = detail.video_status;
			detail = { ...detail, video_status: d.video_status, video_progress: d.video_progress, video_url: d.video_url, error_message: d.error_message, duration: d.duration };
			if (d.video_status !== 'downloading') {
				clearInterval(poll);
				if (was === 'downloading' && d.video_status === 'done') ui.toast('Video downloaded');
				load();
			}
		} catch {
			clearInterval(poll);
		}
	}

	async function open(id: string, pg: string | null = null) {
		try {
			setDetail(await api.get<Detail>('/web/' + id));
			html = '';
			playing = false;
			viewing = null;
			pageId = pg ? +pg : null;
			pageTitle = '';
			if (detail?.monitor.unseen) {
				// Opening it counts as seeing the change; the panel still shows what it was.
				api.patch('/web/' + id, { seen: true }).then(() => counts.refresh()).catch(() => {});
			}
			if (detail?.has_html && !detail.has_snapshot && detail.kind !== 'video') {
				const p = await api.get<{ type: string; content?: string }>(`/web/${id}/preview`);
				if (p.type === 'html') html = p.content ?? '';
			}
		} catch (e) {
			ui.error(e);
		}
	}

	function back() {
		clearInterval(poll);
		detail = null;
		viewing = null;
		pageId = null;
		expanded = false;
		if (page.url.searchParams.has('open')) goto('/web', { replaceState: true });
		load();
	}

	async function reloadDetail() {
		if (!detail) return;
		try {
			const d = await api.get<Detail>('/web/' + detail.id);
			detail = { ...detail, ...d };
		} catch (e) {
			ui.error(e);
		}
	}

	// Tag edits run one after another, each on the result of the last, so quick entries all stick.
	let tagQueue: Promise<unknown> = Promise.resolve();
	const queueTags = (next: (tags: string[]) => Promise<string[]> | string[]) =>
		(tagQueue = tagQueue.then(async () => {
			if (!detail) return;
			const tags = await next(detail.tags);
			if (tags.join() !== detail.tags.join()) await patch({ tags });
		}).catch((e) => ui.error(e)));
	function addTag(name: string) {
		const n = name.trim().replace(/^#/, '');
		tagText = '';
		if (!n) return;
		queueTags(async (tags) => {
			const t = ws.tags.find((x) => x.name.toLowerCase() === n.toLowerCase()) ?? (await ws.createTag(n));
			return tags.includes(t.id) ? tags : [...tags, t.id];
		});
	}

	async function add() {
		const url = newUrl.trim();
		if (!url || adding) return;
		adding = true;
		try {
			try { localStorage.setItem('kern:web-depth', String(newDepth)); } catch { /* storage unavailable */ }
			const d = await api.post<Detail>('/web/archive', { url, crawl_depth: newDepth });
			newUrl = '';
			if (d.error_message) ui.toast(d.error_message, { kind: 'error' });
			await load();
		} catch (e) {
			ui.error(e);
		}
		adding = false;
	}

	async function patch(body: Record<string, unknown>) {
		if (!detail) return;
		try {
			const d = await api.patch<Detail>('/web/' + detail.id, body);
			detail = { ...detail, ...d };
		} catch (e) {
			ui.error(e);
		}
	}

	const saveMeta = () => {
		if (detail && (title !== detail.title || author !== detail.author || description !== detail.description)) patch({ title, author, description });
	};
	const saveNotes = () => {
		if (detail && notes !== detail.notes) patch({ notes });
	};

	function addTodo() {
		const text = todoText.trim();
		if (!text || !detail) return;
		todoText = '';
		patch({ todos: [...detail.todos, { text, done: false }] });
	}
	const toggleTodo = (i: number) => detail && patch({ todos: detail.todos.map((t, j) => (j === i ? { ...t, done: !t.done } : t)) });
	const removeTodo = (i: number) => detail && patch({ todos: detail.todos.filter((_, j) => j !== i) });

	async function reprocess() {
		if (!detail) return;
		try {
			const d = await api.post<Detail>(`/web/${detail.id}/process`);
			setDetail({ ...detail, ...d });
			viewing = null;
		} catch (e) {
			ui.error(e);
		}
	}

	async function download() {
		if (!detail) return;
		try {
			const d = await api.post<Detail>(`/web/${detail.id}/download-video`, { video_format: detail.video_format, video_quality: detail.video_quality });
			detail = { ...detail, video_status: d.video_status, error_message: null };
			clearInterval(poll);
			poll = setInterval(() => document.visibilityState === 'visible' && refresh(), 1000);
		} catch (e) {
			ui.error(e);
		}
	}

	async function remove() {
		if (!detail) return;
		const ok = await ui.confirm({
			title: `Delete “${detail.title || detail.url}”?`,
			message: 'The bookmark, its notes and any downloaded video are removed. This cannot be undone.',
			confirmLabel: 'Delete', danger: true
		});
		if (!ok) return;
		try {
			await api.del('/web/' + detail.id);
			back();
		} catch (e) {
			ui.error(e);
		}
	}

	const host = (u: string) => { try { return new URL(u).hostname.replace(/^www\./, ''); } catch { return u; } };
	const mb = (n: number) => (n >= 1e9 ? `${(n / 1e9).toFixed(2)} GB` : `${(n / 1e6).toFixed(n >= 1e8 ? 0 : 1)} MB`);
	function progressLabel(p: Progress): string {
		if (!p.phase || p.phase === 'starting') return 'Starting…';
		if (p.phase === 'merging') return 'Merging video and audio…';
		const parts: string[] = [];
		parts.push((p.phase === 'audio' ? 'Audio' : 'Video') + (p.parts && p.parts > 1 ? ` (${p.part} of ${p.parts})` : ''));
		if (p.downloaded) parts.push(p.total ? `${mb(p.downloaded)} of ${mb(p.total)}` : mb(p.downloaded));
		if (p.speed) parts.push(`${mb(p.speed)}/s`);
		if (p.eta != null && p.eta > 0) parts.push(`${dur(p.eta)} left`);
		return parts.join(' · ');
	}
	const dur = (s: number | null) => (s ? `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}` : '');
	function showPage(p: SavedPage | null) {
		if (!detail) return;
		viewing = null;
		pageId = p ? p.id : null;
		pageTitle = p ? p.title || p.url : '';
		goto(`/web?open=${detail.id}` + (p ? `&page=${p.id}` : ''));
	}
	function playVideo() {
		if (!detail) return;
		const audio = detail.video_format === 'audio' && !/\.(mp4|webm|mkv|mov)$/i.test(detail.video_url);
		player.open({ url: detail.video_url, name: detail.title || host(detail.url), mime: audio ? 'audio/x-unknown' : 'video/mp4' });
	}
	// Saved pages may navigate Kern's tab, but only through links to other saved pages (the server
	// drops every other link target), so the archive can be read from page to page.
	const SNAP_SANDBOX = 'allow-popups allow-popups-to-escape-sandbox allow-top-navigation-by-user-activation';
	const frameDoc = (h: string) => `<base target="_blank"><style>body{font-family:system-ui,sans-serif;line-height:1.5;padding:12px;max-width:900px;margin:auto}img{max-width:100%;height:auto}</style>${h}`;
</script>

<svelte:window onkeydown={(e) => { if (e.key === 'Escape' && expanded && !ui.confirmState) expanded = false; }} />

<div class="page-scroll">
	<div class="page wide">
		{#if detail}
			{@const Icon = icons[detail.kind]}
			<div class="titlebar">
				<button class="btn ghost" onclick={back}><ArrowLeft size={14} />Back</button>
				<h1 class="truncate">{detail.title || host(detail.url)}</h1>
				{#if detail.monitor.enabled}<span class="watching" title="Watching for {detail.monitor.resolved_mode === 'price' ? 'price changes' : detail.monitor.resolved_mode === 'posts' ? 'new posts' : 'changes'}"><Eye size={13} />Watching</span>{/if}
				<span class="grow"></span>
				{#if detail.has_snapshot || pageId || viewing}
					<button class="icon-btn" title={expanded ? 'Exit full screen (Esc)' : 'Read full screen'} onclick={() => (expanded = !expanded)}>
						{#if expanded}<Minimize2 size={14} />{:else}<Maximize2 size={14} />{/if}
					</button>
				{/if}
				<button class="icon-btn" title="Re-fetch page" onclick={reprocess}><RefreshCw size={14} /></button>
				<a class="icon-btn" title="Open original" href={detail.url} target="_blank" rel="noopener noreferrer"><ExternalLink size={14} /></a>
				<button class="icon-btn" title="Delete" onclick={remove}><Trash2 size={14} /></button>
			</div>

			<div class="content">
				<div class="main" class:expanded>
					{#if expanded}
						<div class="xbar">
							<b class="truncate">{viewing ? 'Saved version' : pageId ? pageTitle || 'Linked page' : detail.title || host(detail.url)}</b>
							<span class="grow"></span>
							<button class="icon-btn" title="Exit full screen (Esc)" onclick={() => (expanded = false)}><Minimize2 size={14} /></button>
						</div>
					{/if}
					{#if pageId && !viewing}
						{#if !expanded}
							<div class="vbanner">
								<Layers size={14} />
								<span class="truncate">Linked page{pageTitle ? ':' : ''} <b>{pageTitle}</b> <span class="faint">saved with this bookmark</span></span>
								<span class="grow"></span>
								<button class="btn ghost" onclick={() => showPage(null)}>Back to bookmark</button>
							</div>
						{/if}
						<iframe class="frame snap" title="Saved linked page" src="/api/web/{detail.id}/pages/{pageId}"
							sandbox={SNAP_SANDBOX} referrerpolicy="no-referrer"></iframe>
					{:else if viewing}
						<div class="vbanner">
							<HistoryIcon size={14} />
							<span>Saved version from <b>{fullDate(viewing.created_at)}</b> <span class="faint">({relTime(viewing.created_at)})</span></span>
							<span class="grow"></span>
							<button class="btn ghost" onclick={() => (viewing = null)}>Back to current</button>
						</div>
						<iframe class="frame snap" title="Saved version" src="/api/web/{detail.id}/versions/{viewing.id}/page"
							sandbox={SNAP_SANDBOX} referrerpolicy="no-referrer"></iframe>
					{:else if detail.video_url}
						<div class="poster">
							{#if detail.thumbnail}<img src={detail.thumbnail} alt="" referrerpolicy="no-referrer" />{:else}<Film size={72} strokeWidth={1.25} />{/if}
							<button class="play" title="Play" onclick={playVideo}><Play size={30} fill="currentColor" /></button>
							{#if detail.duration}<span class="dur">{dur(detail.duration)}</span>{/if}
						</div>
					{:else if detail.kind === 'video'}
						{@const embed = embedUrl(detail.url)}
						{#if embed && playing}
							<iframe class="player" title={detail.title || 'Video'} src={embed} allow="autoplay; encrypted-media; fullscreen; picture-in-picture"
								allowfullscreen referrerpolicy="strict-origin-when-cross-origin"></iframe>
						{:else}
							<div class="poster">
								{#if detail.thumbnail}<img src={detail.thumbnail} alt="" referrerpolicy="no-referrer" />{:else}<Film size={72} strokeWidth={1.25} />{/if}
								{#if embed}
									<button class="play" title="Play here" onclick={() => (playing = true)}><Play size={30} fill="currentColor" /></button>
								{:else}
									<a class="play" title="Watch on {host(detail.url)}" href={detail.url} target="_blank" rel="noopener noreferrer"><Play size={30} fill="currentColor" /></a>
								{/if}
								{#if detail.duration}<span class="dur">{dur(detail.duration)}</span>{/if}
							</div>
							<p class="faint small hint">{embed ? `Plays from ${host(detail.url)}. Download it to keep a copy that plays offline.` : `Opens on ${host(detail.url)}. Download it to watch here.`}</p>
						{/if}
					{:else if detail.has_snapshot}
						<!-- The server sandboxes it too (CSP): no scripts, nothing loaded from the internet. -->
						<iframe class="frame snap" title="Saved page" src="/api/web/{detail.id}/snapshot?v={encodeURIComponent(detail.updated_at ?? '')}"
							sandbox={SNAP_SANDBOX} referrerpolicy="no-referrer"></iframe>
					{:else if html}
						<iframe class="frame" title="Archived page" sandbox="" srcdoc={frameDoc(html)}></iframe>
					{:else if detail.kind === 'image' && detail.thumbnail}
						<img class="media" src={detail.thumbnail} alt={detail.title} />
					{:else}
						<div class="placeholder">
							{#if detail.thumbnail}<img src={detail.thumbnail} alt="" />{:else}<Icon size={96} strokeWidth={1.25} />{/if}
						</div>
					{/if}
					{#if (detail.kind === 'web' || detail.kind === 'mixed') && detail.has_html}
						<LinkedPages id={detail.id} crawl={detail.crawl} current={pageId} ontitle={(t) => (pageTitle = t)}
							onopen={showPage} onupdate={(c) => { if (detail) detail = { ...detail, crawl: c }; }} />
					{/if}
					{#if detail.kind === 'web' || detail.kind === 'mixed' || detail.versions}
						<History id={detail.id} count={detail.versions} {viewing} canSave={detail.kind === 'web' || detail.kind === 'mixed'}
							onview={(v) => (viewing = v)} onsaved={reloadDetail} />
					{/if}
				</div>

				<div class="side">
					{#if detail.error_message}<div class="error">{detail.error_message}</div>{/if}
					<div class="faint small">{host(detail.url)} · saved {relTime(detail.created_at)}{detail.duration ? ' · ' + dur(detail.duration) : ''}</div>

					<label>Title<input bind:value={title} onblur={saveMeta} onkeydown={(e) => e.key === 'Enter' && (e.target as HTMLElement).blur()} /></label>
					<label>Author<input bind:value={author} onblur={saveMeta} /></label>
					<label>Description<textarea rows="3" bind:value={description} onblur={saveMeta}></textarea></label>

					<div class="tagbox">
						<span class="lbl">Tags</span>
						<div class="tags">
							{#each detail.tags as id (id)}
								{#if ws.tagMap[id]}
									<span class="chip" data-c={ws.tagMap[id].color || undefined}>#{ws.tagMap[id].name}
										<button title="Remove tag" onclick={() => queueTags((tags) => tags.filter((t) => t !== id))}><X size={10} /></button></span>
								{/if}
							{/each}
							<input class="tagin" list="bookmark-tags" bind:value={tagText} placeholder="Add tag…" aria-label="Add tag"
								onkeydown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addTag(tagText); } }} onchange={(e) => addTag(e.currentTarget.value)} />
							<datalist id="bookmark-tags">{#each ws.tags.filter((t) => !detail?.tags.includes(t.id)) as t (t.id)}<option value={t.name}></option>{/each}</datalist>
						</div>
					</div>

					{#if detail.kind === 'web' || detail.kind === 'mixed'}
						<WatchPanel id={detail.id} monitor={detail.monitor}
							onupdate={(d) => { if (detail) { detail = { ...detail, monitor: d.monitor, versions: d.versions }; counts.refresh(); } }} />
					{/if}

					{#if detail.kind === 'video'}
						<div class="box">
							<b>Download video</b>
							<div class="row">
								<select value={detail.video_format} onchange={(e) => detail && (detail.video_format = (e.target as HTMLSelectElement).value as 'best' | 'audio')}>
									<option value="best">Video</option><option value="audio">Audio only</option>
								</select>
								{#if detail.video_format === 'best'}
									<select value={detail.video_quality} onchange={(e) => detail && (detail.video_quality = (e.target as HTMLSelectElement).value as Detail['video_quality'])}>
										<option value="">Best quality</option><option value="1080p">1080p</option><option value="720p">720p</option><option value="480p">480p</option>
									</select>
								{/if}
								<button class="btn primary" disabled={detail.video_status === 'downloading'} onclick={download}>
									{#if detail.video_status === 'downloading'}Downloading…
									{:else if detail.video_status === 'done'}<Check size={14} />Re-download
									{:else}<Download size={14} />Download{/if}
								</button>
							</div>
							{#if detail.video_status === 'downloading'}
								{@const p = detail.video_progress ?? {}}
								<div class="progress" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow={p.percent ?? undefined}
									aria-label="Download progress">
									<div class="bar" class:indeterminate={p.percent == null || p.phase === 'merging'} style:width="{p.percent ?? 0}%"></div>
								</div>
								<div class="pmeta faint small">
									<span>{progressLabel(p)}</span>
									{#if p.percent != null && p.phase !== 'merging'}<b>{Math.floor(p.percent)}%</b>{/if}
								</div>
							{/if}
						</div>
					{/if}

					<label>Notes<textarea rows="5" bind:value={notes} onblur={saveNotes} placeholder="Add notes about this bookmark…"></textarea></label>

					<div class="todos">
						<b>To-do</b>
						{#each detail.todos as t, i}
							<div class="todo" class:done={t.done}>
								<input type="checkbox" checked={t.done} onchange={() => toggleTodo(i)} />
								<span class="grow">{t.text}</span>
								<button class="icon-btn" title="Remove" onclick={() => removeTodo(i)}><X size={12} /></button>
							</div>
						{/each}
						<input placeholder="Add a to-do and press Enter" bind:value={todoText} onkeydown={(e) => e.key === 'Enter' && addTodo()} />
					</div>
				</div>
			</div>
		{:else}
			<div class="titlebar">
				<h1>Bookmarks</h1>
				<span class="faint">{list.length} {list.length === 1 ? 'item' : 'items'}</span>
				<span class="grow"></span>
				<form class="add" onsubmit={(e) => { e.preventDefault(); add(); }}>
					<input placeholder="Paste a URL to save…" bind:value={newUrl} disabled={adding} />
					<select bind:value={newDepth} title="Also save the pages it links to" aria-label="Linked pages to save">
						{#each DEPTHS as [d, label] (d)}<option value={d}>{label}</option>{/each}
					</select>
					<button class="btn primary" disabled={adding || !newUrl.trim()}><Plus size={14} />{adding ? 'Saving…' : 'Save'}</button>
				</form>
			</div>

			<div class="bar">
				<div class="search"><Search size={14} class="faint" /><input bind:value={q} placeholder="Search bookmarks…" /></div>
				<div class="seg">
					{#each kinds as k}<button class:on={kind === k.id} onclick={() => (kind = k.id)}>{k.label}</button>{/each}
				</div>
				<div class="seg">
					<button class:on={show === ''} onclick={() => (show = '')}>Everything</button>
					<button class:on={show === 'watched'} onclick={() => (show = 'watched')}><Eye size={12} />Watching</button>
					<button class:on={show === 'changed'} onclick={() => (show = 'changed')}>Updated{#if counts.web}<em class="count">{counts.web}</em>{/if}</button>
				</div>
				{#if ws.tags.length}
					<select class="tagsel" bind:value={tag} aria-label="Filter by tag">
						<option value="">All tags</option>
						{#each ws.tags as t (t.id)}<option value={t.id}>#{t.name}</option>{/each}
					</select>
				{/if}
				<div class="seg">
					<button class:on={view === 'grid'} onclick={() => (view = 'grid')}>Grid</button>
					<button class:on={view === 'list'} onclick={() => (view = 'list')}>List</button>
				</div>
			</div>

			{#if list.length}
				<div class={view}>
					{#each list as a (a.id)}
						{@const AIcon = icons[a.kind]}
						<button class="card" onclick={() => open(a.id)}>
							<span class="thumb">
								{#if a.thumbnail}<img src={a.thumbnail} alt="" loading="lazy" referrerpolicy="no-referrer" />{:else}<AIcon size={40} strokeWidth={1.5} />{/if}
								{#if a.duration}<span class="badge">{dur(a.duration)}</span>{/if}
								{#if a.video_status === 'done'}<span class="badge left"><Download size={11} /></span>{/if}
								{#if a.monitor?.unseen}<span class="badge new">{a.monitor.unseen} new</span>
								{:else if a.monitor?.enabled}<span class="badge watch" title="Watching for changes"><Eye size={11} /></span>{/if}
							</span>
							<span class="info">
								<span class="t">{a.title || host(a.url)}</span>
								<span class="faint small">{host(a.url)}{a.author ? ' · ' + a.author : ''}</span>
								{#if view === 'list' && a.description}<span class="faint small d">{a.description}</span>{/if}
								{#if a.error_message}<span class="small err">Couldn't fetch</span>{/if}
								{#if a.tags.length || a.monitor?.price}
									<span class="meta">
										{#if a.monitor?.price}<span class="price">{a.monitor.price}</span>{/if}
										{#each a.tags.slice(0, 4) as id (id)}
											{#if ws.tagMap[id]}<span class="chip" data-c={ws.tagMap[id].color || undefined}>#{ws.tagMap[id].name}</span>{/if}
										{/each}
									</span>
								{/if}
							</span>
						</button>
					{/each}
				</div>
			{:else if loaded}
				<div class="empty">
					<Bookmark size={40} class="faint" />
					{#if show === 'changed' && !q && !kind && !tag}
						<b>Nothing new</b>
						<p class="faint">Watched pages with new posts, price changes or edits show up here.</p>
					{:else if show === 'watched' && !q && !kind && !tag}
						<b>No watched pages</b>
						<p class="faint">Open a bookmark and turn on “Watch for changes” to have Kern check it on a schedule.</p>
					{:else}
						<b>{q || kind || tag || show ? 'Nothing matches' : 'No bookmarks yet'}</b>
						<p class="faint">Paste a link above to save a page, video or image. YouTube and similar videos can be downloaded.</p>
					{/if}
				</div>
			{/if}
		{/if}
	</div>
</div>

<style>
	.page.wide { max-width: 1400px; }
	.titlebar { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; flex-wrap: wrap; }
	.truncate { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
	.add { display: flex; gap: 6px; flex: 1; max-width: 520px; }
	.add input, label input, label textarea, .todos > input, select {
		border: 1px solid var(--border-strong); border-radius: var(--radius); padding: 5px 8px; font: inherit; font-size: 13.5px; background: var(--surface); color: var(--text); outline: none; min-width: 0;
	}
	.add input { flex: 1; }
	input:focus, textarea:focus, select:focus { box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent) 30%, transparent); }
	.bar { display: flex; align-items: center; gap: 10px; margin-bottom: 14px; flex-wrap: wrap; }
	.search { display: flex; align-items: center; gap: 6px; flex: 1; min-width: 180px; border: 1px solid var(--border-strong); border-radius: var(--radius); padding: 0 8px; }
	.search input { border: none; outline: none; flex: 1; background: none; color: inherit; height: 28px; font: inherit; box-shadow: none; }
	.small { font-size: 12.5px; }
	.seg { display: flex; padding: 2px; border-radius: var(--r-sm); background: var(--surface-2); }
	.seg button { padding: 2px 9px; border-radius: var(--r-xs); color: var(--text-2); font-size: 12.5px; }
	.seg button.on { background: var(--bg); color: var(--text); box-shadow: 0 0 0 1px var(--border-strong); }

	.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 14px; }
	.list { display: flex; flex-direction: column; gap: 6px; }
	.card { display: flex; flex-direction: column; text-align: left; gap: 8px; padding: 0; border: 1px solid var(--border); border-radius: var(--r-lg); background: var(--surface); overflow: hidden; cursor: pointer; color: inherit; font: inherit; transition: background 0.15s; }
	.card:hover { background: var(--surface-2); }
	.list .card { flex-direction: row; align-items: center; padding: 6px; }
	.thumb { position: relative; display: grid; place-items: center; aspect-ratio: 16 / 9; background: var(--surface-2); color: var(--text-3); overflow: hidden; }
	.list .thumb { width: 120px; flex: none; border-radius: var(--r-sm); }
	.thumb img { width: 100%; height: 100%; object-fit: cover; }
	.badge { position: absolute; right: 6px; bottom: 6px; background: rgba(0, 0, 0, 0.7); color: #fff; font-size: 11px; padding: 1px 5px; border-radius: 4px; display: flex; align-items: center; gap: 3px; }
	.badge.left { right: auto; left: 6px; }
	.badge.new { top: 6px; bottom: auto; background: var(--accent); color: var(--on-accent); font-weight: 600; }
	.badge.watch { top: 6px; bottom: auto; }
	.meta { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; margin-top: 4px; }
	.price { font-size: 12.5px; font-weight: 600; font-variant-numeric: tabular-nums; }
	.seg button { display: inline-flex; align-items: center; gap: 4px; }
	.count { font-style: normal; font-size: 10.5px; font-weight: 600; padding: 0 5px; border-radius: var(--r-sm); color: var(--accent); background: color-mix(in srgb, var(--accent) 15%, transparent); }
	.tagsel { height: 28px; }
	.watching { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; padding: 2px 8px; border-radius: var(--r-md); color: var(--accent); background: color-mix(in srgb, var(--accent) 14%, transparent); }
	.vbanner { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 6px 6px 6px 10px; margin-bottom: 8px; border-radius: var(--r-sm); font-size: 13px; background: color-mix(in srgb, var(--accent) 12%, transparent); }
	.grow { flex: 1; }
	.tagbox { display: flex; flex-direction: column; gap: 4px; }
	.tagbox .lbl { font-size: 12.5px; color: var(--text-2); }
	.tags { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }
	.tags .chip button { display: grid; color: inherit; opacity: 0.6; }
	.tags .chip button:hover { opacity: 1; }
	.tagin { width: 120px; border: 1px solid var(--border-strong); border-radius: var(--radius); padding: 3px 7px; font: inherit; font-size: 13px; background: var(--surface); color: var(--text); outline: none; }
	.info { display: flex; flex-direction: column; gap: 2px; padding: 0 10px 10px; min-width: 0; }
	.list .info { padding: 0; }
	.t { font-weight: 600; font-size: 14px; display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
	.d { display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
	.err { color: var(--danger, #c0392b); }

	.empty { display: flex; flex-direction: column; align-items: center; gap: 6px; padding: 60px 0; text-align: center; }

	.content { display: grid; grid-template-columns: minmax(0, 1.8fr) minmax(280px, 380px); gap: 24px; align-items: start; }
	.media { width: 100%; max-height: 70vh; border-radius: var(--r-md); background: #000; object-fit: contain; }
	.frame { display: block; width: 100%; height: calc(100vh - 170px); min-height: 420px; border: 1px solid var(--border); border-radius: var(--r-md); background: #fff; }
	/* Reading full screen: the saved page fills the window, the panels below it hidden. */
	.main.expanded { position: fixed; inset: 0; z-index: 900; display: flex; flex-direction: column; background: var(--bg); }
	.main.expanded > :global(:not(.xbar):not(.frame)) { display: none; }
	.main.expanded .frame { flex: 1; height: auto; min-height: 0; border: 0; border-radius: 0; }
	.xbar { display: flex; align-items: center; gap: 8px; height: 40px; padding: 0 8px 0 14px; border-bottom: 1px solid var(--border); flex: none; }
	.player { display: block; width: 100%; aspect-ratio: 16 / 9; border: 0; border-radius: var(--r-md); background: #000; }
	.poster { position: relative; display: grid; place-items: center; aspect-ratio: 16 / 9; border-radius: var(--r-md); overflow: hidden; background: #000; color: var(--text-3); }
	.poster img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; opacity: 0.85; }
	.play { position: relative; display: grid; place-items: center; width: 76px; height: 76px; padding-left: 4px; border-radius: 50%; color: #fff; background: rgba(0, 0, 0, 0.6); backdrop-filter: blur(4px); box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.25); transition: transform .15s var(--ease), background .15s var(--ease); }
	.play:hover { transform: scale(1.06); background: color-mix(in srgb, var(--accent) 85%, #000); color: var(--on-accent); }
	.dur { position: absolute; right: 10px; bottom: 10px; padding: 2px 6px; border-radius: 4px; font-size: 12px; color: #fff; background: rgba(0, 0, 0, 0.75); }
	.hint { margin: 8px 2px 0; }
	.progress { position: relative; height: 6px; margin-top: 4px; border-radius: 3px; overflow: hidden; background: color-mix(in srgb, var(--text-3) 25%, transparent); }
	.progress .bar { height: 100%; border-radius: 3px; background: var(--accent); transition: width 0.4s var(--ease); }
	.progress .bar.indeterminate { position: absolute; width: 35% !important; animation: slide 1.2s ease-in-out infinite; }
	@keyframes slide { from { left: -35%; } to { left: 100%; } }
	.pmeta { display: flex; justify-content: space-between; gap: 8px; }
	.pmeta b { color: var(--text-2); font-variant-numeric: tabular-nums; }
	.placeholder { display: grid; place-items: center; min-height: 260px; background: var(--surface-2); border-radius: var(--r-md); color: var(--text-3); overflow: hidden; }
	.placeholder img { max-width: 100%; max-height: 420px; }
	.side { display: flex; flex-direction: column; gap: 12px; }
	label { display: flex; flex-direction: column; gap: 4px; font-size: 12.5px; color: var(--text-2); }
	textarea { resize: vertical; }
	.box { display: flex; flex-direction: column; gap: 6px; padding: 10px; border: 1px solid var(--border); border-radius: var(--r-sm); background: var(--surface-2); }
	.row { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
	.error { background: color-mix(in srgb, var(--danger) 15%, transparent); padding: 8px; border-radius: var(--r-sm); font-size: 13px; }
	.todos { display: flex; flex-direction: column; gap: 4px; }
	.todo { display: flex; align-items: center; gap: 6px; font-size: 13.5px; }
	.todo.done span { text-decoration: line-through; opacity: 0.6; }
	.icon-btn { display: inline-flex; align-items: center; justify-content: center; min-width: 28px; height: 28px; border-radius: var(--r-sm); border: 1px solid transparent; color: var(--text-2); background: none; cursor: pointer; }
	.icon-btn:hover { color: var(--text); background: var(--hover); }

	@media (max-width: 800px) {
		.content { grid-template-columns: 1fr; }
	}
</style>
