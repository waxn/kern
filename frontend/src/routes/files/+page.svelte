<script lang="ts">
	// Files, laid out like a cloud drive: a rail with New and the places to look (My files, Recent, Unused),
	// a pill search above one rounded panel, folders as cards, then files as cards or a sortable table.
	// Right-click (or ⋮) on anything for its actions; drag a file onto a folder or a crumb to move it.
	import { ArrowDown, ArrowUp, AudioLines, ChevronRight, Clock, Copy, Download, EllipsisVertical, Eye, FileText, FilePlus2, FileX, Film, Folder as FolderIcon, FolderInput, FolderOpen, FolderPlus, HardDrive, Headphones, Image, LayoutGrid, List, Pencil, Play, Plus, Presentation, Search, Table2, Trash2, Upload, X } from '@lucide/svelte';
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, qs } from '#lib/api.ts';
	import TabCorner from '#lib/components/TabCorner.svelte';
	import AppSwitcher from '#lib/components/AppSwitcher.svelte';
	import PartMark from '#lib/components/PartMark.svelte';
	import { fileKind, isMedia } from '#lib/files/kind.ts';
	import { player } from '#lib/files/player.svelte.ts';
	import { prefs } from '#lib/state/prefs.svelte.ts';
	import { open } from '#lib/state/tabs.ts';
	import { ui, type MenuItem } from '#lib/state/ui.svelte.ts';
	import { fileSize, relTime } from '#lib/util.ts';

	interface F { id: string; url: string; name: string; mime: string; size: number; created_at: string; folder: string | null; used_in: { id: string | null; title: string; trashed: boolean }[] }
	interface Folder { id: string; name: string; parent: string | null; files: number; folders: number }
	type Place = 'files' | 'recent' | 'unused';
	type SortKey = 'name' | 'modified' | 'size';

	let list = $state<F[]>([]);
	let folders = $state<Folder[]>([]);
	let loaded = $state(false);
	let q = $state('');
	let type = $state('');
	let view = $state<'grid' | 'list'>((typeof localStorage !== 'undefined' && localStorage.getItem('kern.files.view') === 'list') ? 'list' : 'grid');
	let sort = $state<{ key: SortKey; dir: 1 | -1 }>({ key: 'modified', dir: -1 });
	let picker = $state<HTMLInputElement>();
	let searchBox = $state<HTMLInputElement>();
	let dropping = $state(false);
	let dragId = $state<string | null>(null); // a file being dragged inside the page (to move into a folder)
	let overFolder = $state<string | null>(null);

	$effect(() => localStorage.setItem('kern.files.view', view));

	// Where you are lives in the address (?folder=… or ?in=recent|unused), so it survives reloads and the back button.
	let place = $derived<Place>((['recent', 'unused'] as const).find((p) => p === page.url.searchParams.get('in')) ?? 'files');
	let cur = $derived(place === 'files' ? page.url.searchParams.get('folder') || '' : '');
	let here = $derived(folders.find((f) => f.id === cur) ?? null);
	let crumbs = $derived.by(() => {
		const out: Folder[] = [];
		for (let f = here; f; f = folders.find((x) => x.id === f!.parent) ?? null) out.unshift(f);
		return out;
	});
	let searching = $derived(!!q.trim());
	/** Every file, from all folders: a search, Recent and Unused look everywhere. */
	let everywhere = $derived(searching || place !== 'files');
	let subfolders = $derived(
		type || place !== 'files' ? [] : searching ? folders.filter((f) => f.name.toLowerCase().includes(q.trim().toLowerCase())) : folders.filter((f) => (f.parent ?? '') === cur)
	);

	function go(id: string) {
		goto(id ? `/files?folder=${id}` : '/files');
	}
	function goPlace(p: Place) {
		q = '';
		goto(p === 'files' ? '/files' : `/files?in=${p}`);
	}

	async function load() {
		try {
			const [files, tree] = await Promise.all([
				api.get<F[]>('/library' + qs({ q, type, ...(everywhere ? {} : { folder: cur || 'root' }) })),
				api.get<Folder[]>('/library/folders')
			]);
			list = files;
			folders = tree;
		} catch (e) {
			ui.error(e);
		}
		loaded = true;
	}
	onMount(load);
	$effect(() => {
		void q; void type; void cur; void place;
		const t = setTimeout(load, 150);
		return () => clearTimeout(t);
	});

	let filtered = $derived(place === 'unused' ? list.filter((f) => !f.used_in.length) : list);
	let shown = $derived.by(() => {
		if (place === 'recent') return filtered; // the server sends newest first
		const by = (f: F) => (sort.key === 'name' ? f.name.toLowerCase() : sort.key === 'size' ? f.size : f.created_at);
		return [...filtered].sort((a, b) => (by(a) < by(b) ? -sort.dir : by(a) > by(b) ? sort.dir : 0));
	});
	let total = $derived(filtered.reduce((n, f) => n + f.size, 0));

	// Recent reads like a timeline: Today, Yesterday, This week, This month, then by month.
	function bucket(iso: string): string {
		const d = new Date(iso), now = new Date();
		const day = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
		const ago = Math.round((day(now) - day(d)) / 86400000);
		if (ago <= 0) return 'Today';
		if (ago === 1) return 'Yesterday';
		if (ago < 7) return 'Earlier this week';
		if (d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth()) return 'Earlier this month';
		return d.toLocaleDateString(undefined, { month: 'long', year: 'numeric' });
	}
	let groups = $derived.by(() => {
		if (place !== 'recent') return [{ label: subfolders.length ? 'Files' : '', files: shown }];
		const out: { label: string; files: F[] }[] = [];
		for (const f of shown) {
			const label = bucket(f.created_at);
			if (out.at(-1)?.label === label) out.at(-1)!.files.push(f);
			else out.push({ label, files: [f] });
		}
		return out;
	});

	function setSort(key: SortKey) {
		sort = sort.key === key ? { key, dir: sort.dir === 1 ? -1 : 1 } : { key, dir: key === 'name' ? 1 : -1 };
	}

	async function upload(files: FileList | File[] | null) {
		if (!files?.length) return;
		for (const f of files) await api.upload(f, cur ? { folder: cur } : undefined).catch((e) => ui.error(e));
		load();
	}

	async function newFolder() {
		const name = prompt('Folder name')?.trim();
		if (!name) return;
		await api.post('/library/folders', { name, parent: cur || null }).catch((e) => ui.error(e));
		load();
	}

	async function newFile(kind: 'md' | 'txt' | 'csv') {
		const name = prompt('File name', `Untitled.${kind}`)?.trim();
		if (!name) return;
		try {
			const f = await api.post<F>('/library/new', { name: /\.[a-z0-9]+$/i.test(name) ? name : `${name}.${kind}`, content: '', folder: cur || null });
			await load();
			ui.openFile(f, load);
		} catch (e) {
			ui.error(e);
		}
	}

	const createItems = (): MenuItem[] => [
		{ label: 'New folder', icon: FolderPlus, onSelect: newFolder },
		{ separator: true },
		{ label: 'Upload files…', icon: Upload, onSelect: () => picker?.click() },
		{ separator: true },
		{ label: 'Markdown document', icon: FileText, onSelect: () => newFile('md') },
		{ label: 'Text file', icon: FilePlus2, onSelect: () => newFile('txt') },
		{ label: 'Spreadsheet (CSV)', icon: Table2, onSelect: () => newFile('csv') }
	];

	async function rename(f: F) {
		const name = prompt('File name', f.name)?.trim();
		if (!name || name === f.name) return;
		await api.patch(`/library/${f.id}`, { name }).catch((e) => ui.error(e));
		load();
	}

	async function renameFolder(f: Folder) {
		const name = prompt('Folder name', f.name)?.trim();
		if (!name || name === f.name) return;
		await api.patch(`/library/folders/${f.id}`, { name }).catch((e) => ui.error(e));
		load();
	}

	async function removeFolder(f: Folder) {
		const ok = await ui.confirm({
			title: `Delete the folder “${f.name}”?`,
			message: f.files || f.folders ? 'What is inside moves up to the folder above. No files are deleted.' : 'The folder is empty.',
			confirmLabel: 'Delete folder', danger: true
		});
		if (!ok) return;
		await api.del(`/library/folders/${f.id}`).catch((e) => ui.error(e));
		if (cur === f.id) go(f.parent ?? '');
		else load();
	}

	async function remove(f: F) {
		const used = f.used_in.length;
		const ok = await ui.confirm({
			title: `Delete “${f.name}”?`,
			message: used ? `It is still used in ${f.used_in.map((u) => u.title || 'Untitled').slice(0, 3).join(', ')}${used > 3 ? '…' : ''}. Those places will show a broken file. This cannot be undone.` : 'The file is not used anywhere. This cannot be undone.',
			confirmLabel: 'Delete file', danger: true
		});
		if (!ok) return;
		await api.del(`/library/${f.id}`).catch((e) => ui.error(e));
		load();
	}

	async function move(f: F, to: string | null) {
		if ((f.folder ?? null) === to) return;
		await api.patch(`/library/${f.id}`, { folder: to }).catch((e) => ui.error(e));
		ui.toast(`Moved to ${to ? folders.find((x) => x.id === to)?.name : 'My files'}`);
		load();
	}

	function moveItems(f: F): MenuItem[] {
		const depth = (x: Folder) => { let n = 0; for (let p = x.parent; p; p = folders.find((y) => y.id === p)?.parent ?? null) n++; return n; };
		const ordered: Folder[] = [];
		const walk = (parent: string | null) => folders.filter((x) => x.parent === parent).forEach((x) => (ordered.push(x), walk(x.id)));
		walk(null);
		return [
			{ heading: `Move “${f.name}” to` },
			{ label: 'My files (top level)', icon: HardDrive, checked: !f.folder, onSelect: () => move(f, null) },
			...ordered.map((x) => ({ label: ' '.repeat(depth(x)) + x.name, icon: FolderOpen, checked: f.folder === x.id, onSelect: () => move(f, x.id) }))
		];
	}

	const copyLink = (f: F) => navigator.clipboard?.writeText(location.origin + f.url).then(() => ui.toast('Link copied'));
	function download(f: F) {
		const a = document.createElement('a');
		a.href = f.url;
		a.download = f.name;
		a.click();
	}

	function fileItems(f: F, at: { x: number; y: number }): MenuItem[] {
		return [
			{ label: isMedia(f) ? 'Play' : 'Open', icon: isMedia(f) ? Play : Eye, onSelect: () => openFile(f) },
			{ label: 'Download', icon: Download, onSelect: () => download(f) },
			{ label: 'Copy link', icon: Copy, onSelect: () => copyLink(f) },
			{ separator: true },
			{ label: 'Move to…', icon: FolderInput, onSelect: () => setTimeout(() => ui.openMenu(at, moveItems(f))) },
			{ label: 'Rename', icon: Pencil, onSelect: () => rename(f) },
			...(f.folder && everywhere ? [{ label: 'Show folder', icon: FolderOpen, onSelect: () => { q = ''; go(f.folder!); } }] : []),
			{ separator: true },
			{ label: 'Delete', icon: Trash2, danger: true, onSelect: () => remove(f) }
		];
	}
	const folderItems = (f: Folder): MenuItem[] => [
		{ label: 'Open', icon: FolderOpen, onSelect: () => { q = ''; go(f.id); } },
		{ label: 'Rename', icon: Pencil, onSelect: () => renameFolder(f) },
		{ separator: true },
		{ label: 'Delete folder', icon: Trash2, danger: true, onSelect: () => removeFolder(f) }
	];
	function fileMenu(e: MouseEvent, f: F) {
		e.preventDefault();
		e.stopPropagation();
		const r = (e.currentTarget as Element).getBoundingClientRect();
		const at = e.type === 'contextmenu' ? { x: e.clientX, y: e.clientY } : { x: r.left, y: r.bottom + 4 };
		ui.openMenu(at, fileItems(f, at));
	}
	function folderMenu(e: MouseEvent, f: Folder) {
		e.preventDefault();
		e.stopPropagation();
		if (e.type === 'contextmenu') ui.openMenu(e, folderItems(f));
		else ui.menuBelow(e.currentTarget as Element, folderItems(f));
	}

	/** Media plays in the app-wide player (keeps going while you browse); everything else opens a viewer. */
	function openFile(f: F) {
		if (isMedia(f)) player.open(f);
		else ui.openFile(f, load);
	}

	function dropOnFolder(e: DragEvent, id: string | null) {
		const fid = dragId;
		dragId = overFolder = null;
		if (!fid) return;
		e.preventDefault();
		e.stopPropagation();
		const f = list.find((x) => x.id === fid);
		if (f) move(f, id);
	}
	const overTarget = (e: DragEvent, id: string) => { if (dragId) { e.preventDefault(); overFolder = id; } };

	function dropFiles(e: DragEvent) {
		dropping = false;
		if (dragId || !e.dataTransfer?.files.length) return;
		e.preventDefault();
		upload(e.dataTransfer.files);
	}

	function keys(e: KeyboardEvent) {
		if (e.key === '/' && !(e.target as HTMLElement).closest('input, textarea, [contenteditable]')) {
			e.preventDefault();
			searchBox?.focus();
		}
	}

	const icon = (f: { name: string; mime: string }) => {
		const k = fileKind(f);
		return k === 'image' ? Image : k === 'video' ? Film : k === 'audio' ? Headphones : k === 'sheet' ? Table2 : k === 'slides' ? Presentation : FileText;
	};
	// Each kind of file gets its own color, so a page of cards can be read at a glance.
	const tone = (f: { name: string; mime: string }) => {
		const k = fileKind(f);
		if (k === 'image') return 'var(--c-red)';
		if (k === 'video') return 'var(--c-purple)';
		if (k === 'audio') return 'var(--c-orange)';
		if (k === 'sheet') return 'var(--c-green)';
		if (k === 'slides') return 'var(--c-yellow)';
		if (f.mime === 'application/pdf' || /\.pdf$/i.test(f.name)) return 'var(--c-red)';
		return 'var(--c-blue)';
	};
	const types: [string, string, typeof Image][] = [['image', 'Images', Image], ['pdf', 'PDFs', FileText], ['video', 'Videos', Film], ['audio', 'Audio', Headphones], ['other', 'Other', FileX]];
	const placeTitle = $derived(place === 'recent' ? 'Recent' : place === 'unused' ? 'Unused' : 'My files');
</script>

<svelte:window onkeydown={keys} />

<!-- svelte-ignore a11y_no_static_element_interactions -->
<div class="drive" class:dropping ondragover={(e) => { if (!dragId && e.dataTransfer?.types.includes('Files')) { e.preventDefault(); dropping = true; } }}
	ondragleave={(e) => { if (e.currentTarget === e.target) dropping = false; }} ondrop={dropFiles}>
	<header class="topbar">
		{#if prefs.tabs.length <= 1}<TabCorner location={false} plus={false} />{/if}
		<span class="brand"><PartMark part="files" size={30} />Files</span>
		<label class="searchpill">
			<Search size={17} />
			<input bind:this={searchBox} bind:value={q} placeholder="Search in Files" aria-label="Search in Files" onkeydown={(e) => e.key === 'Escape' && ((q = ''), e.currentTarget.blur())} />
			{#if q}<button class="clear" aria-label="Clear search" onclick={() => (q = '')}><X size={16} /></button>{/if}
		</label>
		<span class="grow"></span>
		<div class="viewtoggle" role="group" aria-label="Layout">
			<button class:on={view === 'list'} aria-pressed={view === 'list'} title="List layout" onclick={() => (view = 'list')}><List size={17} /></button>
			<button class:on={view === 'grid'} aria-pressed={view === 'grid'} title="Grid layout" onclick={() => (view = 'grid')}><LayoutGrid size={16} /></button>
		</div>
		<AppSwitcher inBar />
	</header>

	<div class="body">
		<nav class="rail" aria-label="Files">
			<input type="file" multiple hidden bind:this={picker} onchange={(e) => { upload(e.currentTarget.files); e.currentTarget.value = ''; }} />
			<button class="new" onclick={(e) => ui.menuBelow(e.currentTarget, createItems())}><Plus size={22} strokeWidth={2} />New</button>
			<button class="nav" class:on={place === 'files'} class:over={overFolder === ''} onclick={() => goPlace('files')}
				ondragover={(e) => overTarget(e, '')} ondragleave={() => (overFolder = null)} ondrop={(e) => dropOnFolder(e, null)}><HardDrive size={17} />My files</button>
			<button class="nav" class:on={place === 'recent'} onclick={() => goPlace('recent')}><Clock size={17} />Recent</button>
			<button class="nav" class:on={place === 'unused'} onclick={() => goPlace('unused')} title="Files no page or task uses"><FileX size={17} />Unused</button>
			<p class="usage">{#if loaded}{filtered.length} file{filtered.length === 1 ? '' : 's'} · {fileSize(total)}{#if place === 'files' && !searching}<br />in this folder{/if}{/if}</p>
		</nav>

		<main class="panel">
			<div class="phead">
				{#if searching}
					<h1 class="ptitle">Search results</h1>
				{:else if place !== 'files'}
					<h1 class="ptitle">{placeTitle}</h1>
				{:else}
					<nav class="crumbs" aria-label="Folder">
						<button class:here={!cur} class:over={overFolder === ''} onclick={() => go('')}
							ondragover={(e) => overTarget(e, '')} ondragleave={() => (overFolder = null)} ondrop={(e) => dropOnFolder(e, null)}>My files</button>
						{#each crumbs as c (c.id)}
							<ChevronRight size={18} class="sep" />
							<button class:here={c.id === cur} class:over={overFolder === c.id} onclick={() => go(c.id)}
								ondragover={(e) => overTarget(e, c.id)} ondragleave={() => (overFolder = null)} ondrop={(e) => dropOnFolder(e, c.id)}>{c.name}</button>
						{/each}
					</nav>
				{/if}
			</div>
			<div class="chips" role="group" aria-label="Type">
				{#each types as [t, label, Ico] (t)}
					<button class="chip" class:on={type === t} aria-pressed={type === t} onclick={() => (type = type === t ? '' : t)}>
						<Ico size={14} />{label}{#if type === t}<X size={13} />{/if}
					</button>
				{/each}
			</div>

			<div class="scroll">
				{#if subfolders.length}
					<h2 class="sect">Folders</h2>
					<div class="folders">
						{#each subfolders as f (f.id)}
							<div class="folder" class:over={overFolder === f.id} role="group" oncontextmenu={(e) => folderMenu(e, f)}
								ondragover={(e) => overTarget(e, f.id)} ondragleave={() => (overFolder = null)} ondrop={(e) => dropOnFolder(e, f.id)}>
								<button class="fopen" onclick={() => { q = ''; go(f.id); }} title={f.name}>
									<FolderIcon size={20} strokeWidth={1.75} fill="currentColor" fill-opacity="0.18" />
									<span class="truncate">{f.name}</span>
									{#if f.files + f.folders}<span class="n">{f.files + f.folders}</span>{/if}
								</button>
								<button class="kebab" aria-label="Actions for {f.name}" onclick={(e) => folderMenu(e, f)}><EllipsisVertical size={16} /></button>
							</div>
						{/each}
					</div>
				{/if}

				{#if shown.length && view === 'list'}
					<table class="table">
						<thead>
							<tr>
								<th><button onclick={() => setSort('name')}>Name{#if sort.key === 'name' && place !== 'recent'}{#if sort.dir === 1}<ArrowUp size={14} />{:else}<ArrowDown size={14} />{/if}{/if}</button></th>
								<th class="c-used">Used in</th>
								<th class="c-date"><button onclick={() => setSort('modified')}>Added{#if sort.key === 'modified' && place !== 'recent'}{#if sort.dir === 1}<ArrowUp size={14} />{:else}<ArrowDown size={14} />{/if}{/if}</button></th>
								<th class="c-size"><button onclick={() => setSort('size')}>Size{#if sort.key === 'size' && place !== 'recent'}{#if sort.dir === 1}<ArrowUp size={14} />{:else}<ArrowDown size={14} />{/if}{/if}</button></th>
								<th class="c-act"><span class="sr">Actions</span></th>
							</tr>
						</thead>
						{#each groups as g (g.label)}
							<tbody>
								{#if place === 'recent'}<tr class="grouprow"><td colspan="5">{g.label}</td></tr>{/if}
								{#each g.files as f (f.id)}
									{@const Icon = icon(f)}
									<tr class:dragging={dragId === f.id} class:playing={player.file?.url === f.url} draggable="true"
										ondragstart={(e) => { dragId = f.id; e.dataTransfer?.setData('text/plain', f.name); }} ondragend={() => (dragId = overFolder = null)}
										oncontextmenu={(e) => fileMenu(e, f)} ondblclick={() => openFile(f)}>
										<td>
											<button class="namecell" onclick={() => openFile(f)} title={isMedia(f) ? 'Play' : 'Open'}>
												<span class="ficon" style:color={tone(f)}>{#if player.file?.url === f.url}<AudioLines size={17} />{:else}<Icon size={17} />{/if}</span>
												<span class="truncate">{f.name}</span>
											</button>
											{#if everywhere && f.folder}<span class="infolder"><FolderIcon size={12} />{folders.find((x) => x.id === f.folder)?.name}</span>{/if}
										</td>
										<td class="c-used">
											<span class="uses">
												{#each f.used_in.slice(0, 2) as u (u.id ?? u.title)}
													{#if u.id}<a href="/doc/{u.id}" class:trashed={u.trashed} onclick={(e) => { e.preventDefault(); open(`/doc/${u.id}`, e); }}>{u.title || 'Untitled'}</a>{:else}<span>{u.title}</span>{/if}
												{:else}<span class="faint">—</span>{/each}
												{#if f.used_in.length > 2}<span class="faint">+{f.used_in.length - 2}</span>{/if}
											</span>
										</td>
										<td class="c-date" title={new Date(f.created_at).toLocaleString()}>{relTime(f.created_at)}</td>
										<td class="c-size">{fileSize(f.size)}</td>
										<td class="c-act">
											<span class="hoveracts">
												<a class="icon-btn" title="Download" href={f.url} download={f.name}><Download size={15} /></a>
												<button class="icon-btn" title="Rename" onclick={() => rename(f)}><Pencil size={15} /></button>
											</span>
											<button class="icon-btn" aria-label="More actions for {f.name}" onclick={(e) => fileMenu(e, f)}><EllipsisVertical size={16} /></button>
										</td>
									</tr>
								{/each}
							</tbody>
						{/each}
					</table>
				{:else if shown.length}
					{#each groups as g (g.label)}
						{#if g.label}<h2 class="sect">{g.label}</h2>{/if}
						<div class="grid">
							{#each g.files as f (f.id)}
								{@const Icon = icon(f)}
								<div class="card" class:dragging={dragId === f.id} class:playing={player.file?.url === f.url} draggable="true" role="group"
									ondragstart={(e) => { dragId = f.id; e.dataTransfer?.setData('text/plain', f.name); }} ondragend={() => (dragId = overFolder = null)}
									oncontextmenu={(e) => fileMenu(e, f)}>
									<div class="ctop">
										<span class="ficon" style:color={tone(f)}>{#if player.file?.url === f.url}<AudioLines size={17} />{:else}<Icon size={17} />{/if}</span>
										<span class="cname truncate" title={f.name}>{f.name}</span>
										<button class="kebab" aria-label="Actions for {f.name}" onclick={(e) => fileMenu(e, f)}><EllipsisVertical size={16} /></button>
									</div>
									<button class="thumb" onclick={() => openFile(f)} title={isMedia(f) ? 'Play' : 'Open'}>
										{#if f.mime.startsWith('image/')}<img src={f.url} alt="" loading="lazy" />
										{:else if fileKind(f) === 'video'}<video src={f.url + '#t=1'} preload="metadata" muted playsinline tabindex="-1"></video><span class="playbadge"><Play size={18} fill="currentColor" /></span>
										{:else}<span class="bigicon" style:color={tone(f)}><Icon size={44} strokeWidth={1.25} /></span>{#if isMedia(f)}<span class="playbadge"><Play size={18} fill="currentColor" /></span>{/if}{/if}
									</button>
									<div class="cfoot">
										{#if f.used_in[0]?.id}
											<a href="/doc/{f.used_in[0].id}" class="truncate" class:trashed={f.used_in[0].trashed} title="Used in {f.used_in.map((u) => u.title || 'Untitled').join(', ')}"
												onclick={(e) => { e.preventDefault(); open(`/doc/${f.used_in[0].id}`, e); }}>{f.used_in[0].title || 'Untitled'}{f.used_in.length > 1 ? ` +${f.used_in.length - 1}` : ''}</a>
										{:else if f.used_in[0]}<span class="truncate">{f.used_in[0].title}</span>
										{:else}<span>Not used</span>{/if}
										<span class="dot">·</span><span class="nowrap">{relTime(f.created_at)}</span>
									</div>
								</div>
							{/each}
						</div>
					{/each}
				{:else if loaded && !subfolders.length}
					<div class="empty">
						<span class="emptyicon">{#if searching || type}<Search size={30} strokeWidth={1.5} />{:else if place === 'unused'}<FileX size={30} strokeWidth={1.5} />{:else}<Upload size={30} strokeWidth={1.5} />{/if}</span>
						<b>{searching || type ? 'No files match' : place === 'unused' ? 'Every file is in use' : place === 'recent' ? 'No files yet' : cur ? 'This folder is empty' : 'No files yet'}</b>
						{#if place === 'files' && !searching && !type}<span>Drop files here, or use New to upload, write a document or make a folder.</span>{/if}
					</div>
				{/if}
			</div>
		</main>
	</div>
	{#if dropping}<div class="dropmsg"><Upload size={20} />Drop to upload to {here ? here.name : 'My files'}</div>{/if}
</div>

<style>
	.drive { height: 100%; display: flex; flex-direction: column; background: var(--bg-side); min-width: 0; }
	.topbar { flex: none; display: flex; align-items: center; gap: 6px; height: 60px; padding: 0 14px 0 10px; }
	.topbar :global(.corner) { flex: none; margin-right: 2px; }
	.brand { display: flex; align-items: center; gap: 9px; width: 206px; flex: none; padding-left: 8px; font-size: 19px; font-weight: 550; letter-spacing: -0.01em; color: var(--text); }
	.searchpill { flex: 0 1 720px; min-width: 0; display: flex; align-items: center; gap: 12px; height: 46px; padding: 0 8px 0 18px; border-radius: var(--r-sm); background: var(--pane-sunken); color: var(--text-2); border: 1px solid transparent; cursor: text; transition: background 0.12s, box-shadow 0.12s; }
	.searchpill:focus-within { background: var(--pane); border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent), var(--shadow); }
	.searchpill input { flex: 1; min-width: 0; border: 0; outline: 0; background: none; font-size: 15px; color: var(--text); }
	.searchpill input::placeholder { color: var(--text-2); }
	.clear { display: grid; place-items: center; width: 34px; height: 34px; border-radius: var(--r-sm); color: var(--text-2); }
	.clear:hover { background: var(--hover); }
	.grow { flex: 1; }
	.viewtoggle { flex: none; display: flex; border: 1px solid var(--border-strong); border-radius: var(--r-sm); overflow: hidden; }
	.viewtoggle button { display: grid; place-items: center; width: 44px; height: 32px; color: var(--text-2); }
	.viewtoggle button + button { border-left: 1px solid var(--border-strong); }
	.viewtoggle button.on { background: color-mix(in srgb, var(--accent) 18%, transparent); color: var(--text); }

	.body { flex: 1; min-height: 0; display: flex; }
	.rail { flex: none; width: 236px; display: flex; flex-direction: column; gap: 2px; padding: 4px 12px 12px 10px; overflow-y: auto; }
	.new { align-self: flex-start; display: flex; align-items: center; gap: 12px; height: 56px; padding: 0 24px 0 18px; margin: 2px 0 14px; border-radius: var(--r-sm); background: var(--pane); color: var(--text); font-size: 14.5px; font-weight: 550; box-shadow: 0 1px 2px rgba(0, 0, 0, 0.18), 0 1px 3px 1px rgba(0, 0, 0, 0.08); transition: box-shadow 0.15s, background 0.15s; }
	.new:hover { background: color-mix(in srgb, var(--accent) 7%, var(--pane)); box-shadow: 0 1px 3px rgba(0, 0, 0, 0.22), 0 4px 8px 3px rgba(0, 0, 0, 0.1); }
	.nav { display: flex; align-items: center; gap: 14px; height: 34px; padding: 0 16px; border-radius: var(--r-sm); color: var(--text-2); font-size: 14px; text-align: left; }
	.nav:hover { background: var(--hover); color: var(--text); }
	.nav.on { background: color-mix(in srgb, var(--accent) 20%, transparent); color: var(--text); font-weight: 600; }
	.usage { margin: 14px 16px 0; font-size: 12.5px; line-height: 1.5; color: var(--text-3); }

	.panel { flex: 1; min-width: 0; display: flex; flex-direction: column; container-type: inline-size; margin: 0 14px 14px 0; border-radius: var(--pane-radius); background: var(--pane); border: 1px solid var(--pane-border); overflow: hidden; }
	.phead { flex: none; display: flex; align-items: center; min-height: 64px; padding: 8px 20px 0 14px; }
	.ptitle { margin: 0; padding: 0 10px; font-size: 22px; font-weight: 500; letter-spacing: -0.01em; }
	.crumbs { display: flex; align-items: center; gap: 0; min-width: 0; flex-wrap: wrap; }
	.crumbs :global(.sep) { color: var(--text-3); flex: none; }
	.crumbs button { padding: 4px 10px; border-radius: var(--r-sm); font-size: 22px; font-weight: 400; letter-spacing: -0.01em; color: var(--text-2); white-space: nowrap; }
	.crumbs button:hover { background: var(--hover); color: var(--text); }
	.crumbs button.here { color: var(--text); }
	.crumbs button.over, .folder.over, .nav.over { background: color-mix(in srgb, var(--accent) 22%, transparent); box-shadow: inset 0 0 0 2px var(--accent); }
	.chips { flex: none; display: flex; flex-wrap: wrap; gap: 8px; padding: 6px 24px 10px; }
	.chip { display: flex; align-items: center; gap: 7px; height: 32px; padding: 0 14px 0 12px; border: 1px solid var(--border-strong); border-radius: var(--r-sm); font-size: 13.5px; font-weight: 500; color: var(--text-2); }
	.chip:hover { background: var(--hover); }
	.chip.on { background: color-mix(in srgb, var(--accent) 18%, transparent); border-color: transparent; color: var(--text); }

	.scroll { flex: 1; min-height: 0; overflow-y: auto; padding: 0 24px 24px; }
	.sect { margin: 14px 0 10px; font-size: 14px; font-weight: 550; color: var(--text); }
	.folders { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 12px; }
	.folder { display: flex; align-items: center; height: 50px; border-radius: var(--r-md); background: var(--pane-sunken); transition: background 0.12s; }
	.folder:hover { background: color-mix(in srgb, var(--text) 5%, var(--pane-sunken)); }
	.fopen { flex: 1; min-width: 0; height: 100%; display: flex; align-items: center; gap: 14px; padding: 0 4px 0 16px; text-align: left; font-size: 14px; font-weight: 500; }
	.fopen :global(svg) { color: var(--text-2); flex: none; }
	.fopen .n { margin-left: auto; font-size: 12px; color: var(--text-3); font-weight: 450; }
	.kebab { flex: none; display: grid; place-items: center; width: 32px; height: 32px; margin-right: 6px; border-radius: var(--r-sm); color: var(--text-2); }
	.kebab:hover { background: var(--active); color: var(--text); }

	.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 14px; }
	.card { display: flex; flex-direction: column; border-radius: var(--r-md); background: var(--pane-sunken); padding: 0 8px 10px; min-width: 0; transition: background 0.12s; }
	.card:hover { background: color-mix(in srgb, var(--text) 5%, var(--pane-sunken)); }
	.card.playing { box-shadow: inset 0 0 0 2px var(--accent); }
	.ctop { display: flex; align-items: center; gap: 10px; height: 48px; padding-left: 8px; }
	.ctop .kebab { margin-right: -2px; }
	.ficon { display: grid; place-items: center; flex: none; }
	.cname { flex: 1; min-width: 0; font-size: 14px; font-weight: 500; }
	.thumb { position: relative; display: grid; place-items: center; height: 150px; border-radius: var(--r-sm); overflow: hidden; background: var(--pane); }
	.thumb img, .thumb video { width: 100%; height: 100%; object-fit: cover; pointer-events: none; }
	.bigicon { display: grid; place-items: center; opacity: 0.85; }
	.playbadge { position: absolute; width: 40px; height: 40px; display: grid; place-items: center; border-radius: 50%; color: #fff; background: rgba(0, 0, 0, 0.55); }
	.bigicon + .playbadge { right: 10px; bottom: 10px; width: 32px; height: 32px; }
	.cfoot { display: flex; align-items: center; gap: 5px; padding: 9px 6px 0; min-width: 0; font-size: 12.5px; color: var(--text-2); }
	.cfoot a { color: var(--text-2); text-decoration: none; min-width: 0; }
	.cfoot > :first-child { min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
	.cfoot a:hover { color: var(--accent); text-decoration: underline; }
	.dot { color: var(--text-3); }
	.nowrap { white-space: nowrap; flex: none; }
	.trashed { text-decoration: line-through; }
	.dragging { opacity: 0.45; }

	.table { width: 100%; border-collapse: collapse; font-size: 13.5px; table-layout: fixed; }
	.table th { position: sticky; top: 0; z-index: 1; height: 44px; padding: 0 8px; text-align: left; font-weight: 550; color: var(--text); background: var(--pane); border-bottom: 1px solid var(--border); }
	.table th button { display: inline-flex; align-items: center; gap: 4px; height: 30px; padding: 0 8px; margin-left: -8px; border-radius: var(--r-sm); font-weight: 550; }
	.table th button:hover { background: var(--hover); }
	.table td { height: 48px; padding: 0 8px; border-bottom: 1px solid var(--border); color: var(--text-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
	.table tbody tr:not(.grouprow):hover { background: var(--hover); }
	.table tr.playing td:first-child { box-shadow: inset 3px 0 0 var(--accent); }
	.grouprow td { height: 40px; padding-top: 10px; font-weight: 550; color: var(--text); border-bottom: 0; }
	.namecell { display: inline-flex; align-items: center; gap: 14px; max-width: 100%; min-width: 0; color: var(--text); font-weight: 500; text-align: left; vertical-align: middle; }
	.infolder { display: inline-flex; align-items: center; gap: 4px; margin-left: 10px; font-size: 12px; color: var(--text-3); vertical-align: middle; }
	.c-used { width: 24%; }
	.c-date { width: 120px; }
	.c-size { width: 84px; }
	.c-act { width: 108px; text-align: right; }
	/* The table drops columns as the panel (not the window) gets narrow, so Name always has room. */
	@container (max-width: 760px) { .c-used { display: none; } }
	@container (max-width: 520px) { .c-date, .c-size { display: none; } .c-act { width: 48px; } .hoveracts { display: none; } }
	.c-act .icon-btn { display: inline-grid; place-items: center; width: 32px; height: 32px; border-radius: var(--r-sm); vertical-align: middle; }
	.hoveracts { visibility: hidden; }
	tr:hover .hoveracts, tr:focus-within .hoveracts { visibility: visible; }
	.uses { display: inline-flex; gap: 8px; max-width: 100%; overflow: hidden; }
	.uses a { color: var(--text-2); text-decoration: none; overflow: hidden; text-overflow: ellipsis; }
	.uses a:hover { color: var(--accent); text-decoration: underline; }
	.sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }

	.empty { display: flex; flex-direction: column; align-items: center; gap: 8px; padding: 80px 20px; text-align: center; color: var(--text-2); font-size: 13.5px; }
	.empty b { font-size: 17px; font-weight: 550; color: var(--text); }
	.emptyicon { display: grid; place-items: center; width: 72px; height: 72px; margin-bottom: 6px; border-radius: 50%; background: var(--pane-sunken); color: var(--text-3); }
	.dropping .panel { box-shadow: inset 0 0 0 2px var(--accent); background: color-mix(in srgb, var(--accent) 5%, var(--pane)); }
	.dropmsg { position: fixed; left: 50%; bottom: 28px; transform: translateX(-50%); z-index: 50; display: flex; align-items: center; gap: 8px; padding: 10px 18px; border-radius: var(--r-sm); background: var(--accent); color: var(--on-accent); font-weight: 600; box-shadow: var(--shadow); pointer-events: none; }
	@media (hover: none) { .hoveracts { visibility: visible; } }

	@media (max-width: 1000px) {
		.brand { width: auto; padding-right: 8px; }
	}
	/* A phone: the rail folds into a row of pills under the search, and the panel fills the width. */
	@media (max-width: 760px) {
		.topbar { height: 56px; padding: 0 8px; gap: 4px; }
		.brand { display: none; }
		.searchpill { height: 42px; padding-left: 14px; }
		.viewtoggle button { width: 38px; }
		.body { flex-direction: column; }
		.rail { width: auto; flex-direction: row; align-items: center; gap: 6px; padding: 0 10px 8px; overflow-x: auto; overflow-y: hidden; scrollbar-width: none; }
		.new { height: 40px; margin: 0; padding: 0 16px 0 12px; border-radius: var(--r-sm); gap: 6px; font-size: 14px; }
		.nav { flex: none; height: 34px; padding: 0 12px; gap: 8px; border: 1px solid var(--border-strong); }
		.nav.on { border-color: transparent; }
		.usage { display: none; }
		.panel { margin: 0; border-radius: var(--pane-radius) var(--pane-radius) 0 0; border-width: 1px 0 0; }
		.phead { min-height: 52px; padding: 6px 10px 0 6px; }
		.crumbs button, .ptitle { font-size: 19px; }
		.chips { padding: 4px 14px 8px; flex-wrap: nowrap; overflow-x: auto; scrollbar-width: none; }
		.chip { flex: none; }
		.scroll { padding: 0 14px 20px; }
		.grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
		.folders { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
		.thumb { height: 110px; }
	}
</style>
