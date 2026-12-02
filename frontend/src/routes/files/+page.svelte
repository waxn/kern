<script lang="ts">
	import { AudioLines, ChevronRight, Copy, Download, Eye, FileText, FilePlus2, Film, FolderInput, FolderOpen, FolderPlus, Image, Headphones, Pencil, Play, Search, Table2, Trash2, Upload, Presentation } from '@lucide/svelte';
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, qs } from '#lib/api.ts';
	import FilePreview from '#lib/components/FilePreview.svelte';
	import { fileKind, isMedia } from '#lib/files/kind.ts';
	import { player } from '#lib/files/player.svelte.ts';
	import { open } from '#lib/state/tabs.ts';
	import { ui } from '#lib/state/ui.svelte.ts';
	import { fileSize, relTime } from '#lib/util.ts';

	interface F { id: string; url: string; name: string; mime: string; size: number; created_at: string; folder: string | null; used_in: { id: string | null; title: string; trashed: boolean }[] }
	interface Folder { id: string; name: string; parent: string | null; files: number; folders: number }
	let list = $state<F[]>([]);
	let folders = $state<Folder[]>([]);
	let loaded = $state(false);
	let q = $state('');
	let type = $state('');
	let view = $state<'grid' | 'list'>('grid');
	let preview = $state<F | null>(null);
	let picker = $state<HTMLInputElement>();
	let unusedOnly = $state(false);
	let dropping = $state(false);
	let dragId = $state<string | null>(null); // a file being dragged inside the page (to move into a folder)
	let overFolder = $state<string | null>(null);

	// The folder you are in lives in the address (?folder=…), so it survives reloads and the back button.
	let cur = $derived(page.url.searchParams.get('folder') || '');
	let here = $derived(folders.find((f) => f.id === cur) ?? null);
	let crumbs = $derived.by(() => {
		const out: Folder[] = [];
		for (let f = here; f; f = folders.find((x) => x.id === f!.parent) ?? null) out.unshift(f);
		return out;
	});
	let searching = $derived(!!q.trim());
	let subfolders = $derived(searching ? folders.filter((f) => f.name.toLowerCase().includes(q.trim().toLowerCase())) : folders.filter((f) => (f.parent ?? '') === cur));

	function go(id: string) {
		goto(id ? `/files?folder=${id}` : '/files');
	}

	async function load() {
		try {
			const [files, tree] = await Promise.all([
				api.get<F[]>('/library' + qs({ q, type, ...(q.trim() ? {} : { folder: cur || 'root' }) })),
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
		void q; void type; void cur;
		const t = setTimeout(load, 150);
		return () => clearTimeout(t);
	});

	let shown = $derived(unusedOnly ? list.filter((f) => !f.used_in.length) : list);
	let total = $derived(list.reduce((n, f) => n + f.size, 0));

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
			preview = f;
		} catch (e) {
			ui.error(e);
		}
	}

	function createMenu(e: MouseEvent) {
		ui.menuBelow(e.currentTarget as Element, [
			{ label: 'Folder', icon: FolderPlus, onSelect: newFolder },
			{ label: 'Upload files…', icon: Upload, onSelect: () => picker?.click() },
			{ separator: true },
			{ label: 'Markdown document', icon: FileText, onSelect: () => newFile('md') },
			{ label: 'Text file', icon: FilePlus2, onSelect: () => newFile('txt') },
			{ label: 'Spreadsheet (CSV)', icon: Table2, onSelect: () => newFile('csv') }
		]);
	}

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
		ui.toast(`Moved to ${to ? folders.find((x) => x.id === to)?.name : 'Files'}`);
		load();
	}

	function moveMenu(e: MouseEvent, f: F) {
		const depth = (x: Folder) => { let n = 0; for (let p = x.parent; p; p = folders.find((y) => y.id === p)?.parent ?? null) n++; return n; };
		const ordered: Folder[] = [];
		const walk = (parent: string | null) => folders.filter((x) => x.parent === parent).forEach((x) => (ordered.push(x), walk(x.id)));
		walk(null);
		ui.menuBelow(e.currentTarget as Element, [
			{ heading: 'Move to' },
			{ label: 'Files (top level)', icon: FolderOpen, onSelect: () => move(f, null) },
			...ordered.map((x) => ({ label: '\u2003'.repeat(depth(x)) + x.name, icon: FolderOpen, onSelect: () => move(f, x.id) }))
		]);
	}

	/** Media plays in the app-wide player (keeps going while you browse); everything else opens a viewer. */
	function openFile(f: F) {
		if (isMedia(f)) player.open(f);
		else preview = f;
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

	function dropFiles(e: DragEvent) {
		dropping = false;
		if (dragId || !e.dataTransfer?.files.length) return;
		e.preventDefault();
		upload(e.dataTransfer.files);
	}

	const icon = (f: { name: string; mime: string }) => {
		const k = fileKind(f);
		return k === 'image' ? Image : k === 'video' ? Film : k === 'audio' ? Headphones : k === 'sheet' ? Table2 : k === 'slides' ? Presentation : FileText;
	};
	const types: [string, string][] = [['', 'All'], ['image', 'Images'], ['pdf', 'PDFs'], ['video', 'Video'], ['audio', 'Audio'], ['other', 'Other']];
</script>

<!-- svelte-ignore a11y_no_static_element_interactions -->
<div class="page-scroll" class:dropping ondragover={(e) => { if (!dragId && e.dataTransfer?.types.includes('Files')) { e.preventDefault(); dropping = true; } }}
	ondragleave={(e) => { if (e.currentTarget === e.target) dropping = false; }} ondrop={dropFiles}>
	<div class="page wide">
		<div class="titlebar">
			<nav class="crumbs" aria-label="Folder">
				<button class:here={!cur} class:over={overFolder === ''} onclick={() => go('')}
					ondragover={(e) => { if (dragId) { e.preventDefault(); overFolder = ''; } }} ondragleave={() => (overFolder = null)} ondrop={(e) => dropOnFolder(e, null)}>Files</button>
				{#each crumbs as c (c.id)}
					<ChevronRight size={14} class="faint" />
					<button class:here={c.id === cur} class:over={overFolder === c.id} onclick={() => go(c.id)}
						ondragover={(e) => { if (dragId) { e.preventDefault(); overFolder = c.id; } }} ondragleave={() => (overFolder = null)} ondrop={(e) => dropOnFolder(e, c.id)}>{c.name}</button>
				{/each}
			</nav>
			<span class="faint count">{list.length} file{list.length === 1 ? '' : 's'} · {fileSize(total)}</span>
			<span class="grow"></span>
			<input type="file" multiple hidden bind:this={picker} onchange={(e) => { upload(e.currentTarget.files); e.currentTarget.value = ''; }} />
			<button class="btn" onclick={newFolder}><FolderPlus size={14} />New folder</button>
			<button class="btn primary" onclick={createMenu}><FilePlus2 size={14} />New</button>
		</div>
		<div class="bar">
			<div class="search"><Search size={14} class="faint" /><input bind:value={q} placeholder="Search all files and folders…" /></div>
			<div class="seg">{#each types as [t, label] (t)}<button class:on={type === t} onclick={() => (type = t)}>{label}</button>{/each}</div>
			<label class="check"><input type="checkbox" bind:checked={unusedOnly} />Unused only</label>
			<div class="seg"><button class:on={view === 'grid'} onclick={() => (view = 'grid')}>Grid</button><button class:on={view === 'list'} onclick={() => (view = 'list')}>List</button></div>
		</div>

		{#if subfolders.length && !type}
			<div class="folders">
				{#each subfolders as f (f.id)}
					<div class="folder" class:over={overFolder === f.id} role="group"
						ondragover={(e) => { if (dragId) { e.preventDefault(); overFolder = f.id; } }} ondragleave={() => (overFolder = null)} ondrop={(e) => dropOnFolder(e, f.id)}>
						<button class="fopen" onclick={() => { q = ''; go(f.id); }} title={f.name}>
							<FolderOpen size={18} strokeWidth={1.6} />
							<span class="truncate">{f.name}</span>
							<span class="faint n">{f.files + f.folders || ''}</span>
						</button>
						<span class="facts">
							<button class="icon-btn" title="Rename" onclick={() => renameFolder(f)}><Pencil size={13} /></button>
							<button class="icon-btn" title="Delete folder" onclick={() => removeFolder(f)}><Trash2 size={13} /></button>
						</span>
					</div>
				{/each}
			</div>
		{/if}

		{#if shown.length}
			<div class={view}>
				{#each shown as f (f.id)}
					{@const Icon = icon(f)}
					<div class="file" class:dragging={dragId === f.id} draggable="true" role="group"
						ondragstart={(e) => { dragId = f.id; e.dataTransfer?.setData('text/plain', f.name); }} ondragend={() => (dragId = overFolder = null)}>
						<button class="thumb" class:playing={player.file?.url === f.url} onclick={() => openFile(f)} title={isMedia(f) ? 'Play' : 'Open'}>
							{#if f.mime.startsWith('image/')}<img src={f.url} alt="" loading="lazy" />
							{:else if fileKind(f) === 'video' && view === 'grid'}<video src={f.url + '#t=1'} preload="metadata" muted playsinline tabindex="-1"></video><span class="playbadge"><Play size={16} fill="currentColor" /></span>
							{:else}<Icon size={view === 'grid' ? 28 : 16} strokeWidth={1.5} />{/if}
							{#if player.file?.url === f.url}<span class="nowplaying" title="Playing"><AudioLines size={13} /></span>{/if}
						</button>
						<div class="meta">
							<span class="name truncate" title={f.name}>{f.name}</span>
							<span class="sub faint">{fileSize(f.size)} · {relTime(f.created_at)}{#if searching && f.folder} · in {folders.find((x) => x.id === f.folder)?.name}{/if}</span>
							<span class="uses">
								{#each f.used_in.slice(0, 3) as u (u.id ?? u.title)}
									{#if u.id}<a href="/doc/{u.id}" class:trashed={u.trashed} onclick={(e) => { e.preventDefault(); open(`/doc/${u.id}`, e); }}>{u.title || 'Untitled'}</a>{:else}<span>{u.title}</span>{/if}
								{:else}<span class="faint">Not used</span>{/each}
							</span>
						</div>
						<div class="acts">
							<button class="icon-btn" title={isMedia(f) ? 'Play' : 'Open'} onclick={() => openFile(f)}>{#if isMedia(f)}<Play size={14} />{:else}<Eye size={14} />{/if}</button>
							<a class="icon-btn" title="Download" href={f.url} download={f.name}><Download size={14} /></a>
							<button class="icon-btn" title="Copy link" onclick={() => navigator.clipboard?.writeText(location.origin + f.url).then(() => ui.toast('Link copied'))}><Copy size={14} /></button>
							<button class="icon-btn" title="Move to folder" onclick={(e) => moveMenu(e, f)}><FolderInput size={14} /></button>
							<button class="icon-btn" title="Rename" onclick={() => rename(f)}><Pencil size={14} /></button>
							<button class="icon-btn" title="Delete" onclick={() => remove(f)}><Trash2 size={14} /></button>
						</div>
					</div>
				{/each}
			</div>
		{:else if loaded && !subfolders.length}
			<div class="empty"><b>{q || type || unusedOnly ? 'No files match' : cur ? 'This folder is empty' : 'No files yet'}</b>Drop files here, or use New to upload, write a document or make a folder.</div>
		{/if}
	</div>
	{#if dropping}<div class="dropmsg"><Upload size={20} />Drop to upload{here ? ` to ${here.name}` : ''}</div>{/if}
</div>

{#if preview}<FilePreview file={preview} onclose={() => (preview = null)} onchange={load} />{/if}

<style>
	.wide { max-width: 1100px; }
	.titlebar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 10px; }
	.grow { flex: 1; }
	.bar { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; flex-wrap: wrap; }
	.search { display: flex; align-items: center; gap: 6px; flex: 1; min-width: 160px; height: 28px; padding: 0 8px; border: 1px solid var(--border-strong); border-radius: var(--radius); }
	.search input { flex: 1; border: 0; outline: 0; background: none; }
	.seg { display: flex; padding: 2px; border-radius: var(--radius); background: var(--surface-2); }
	.seg button { padding: 2px 9px; border-radius: 4px; color: var(--text-2); font-size: 12.5px; }
	.seg button.on { background: var(--bg); color: var(--text); box-shadow: 0 0 0 1px var(--border-strong); }
	.check { display: flex; align-items: center; gap: 5px; color: var(--text-2); font-size: 12.5px; }
	.check input { accent-color: var(--accent); }
	.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 10px; }
	.grid .file { position: relative; display: flex; flex-direction: column; border: 1px solid var(--border); border-radius: 8px; overflow: hidden; }
	.grid .thumb { height: 120px; display: grid; place-items: center; background: var(--surface-2); color: var(--text-3); }
	.grid .thumb img, .grid .thumb video { width: 100%; height: 100%; object-fit: cover; pointer-events: none; }
	.thumb { position: relative; }
	.playbadge { position: absolute; width: 34px; height: 34px; display: grid; place-items: center; border-radius: 50%; color: #fff; background: rgba(0, 0, 0, 0.55); }
	.nowplaying { position: absolute; left: 6px; bottom: 6px; display: grid; place-items: center; width: 22px; height: 22px; border-radius: 50%; color: #17130c; background: var(--accent); }
	.list .nowplaying { left: auto; bottom: auto; width: 18px; height: 18px; }
	.thumb.playing { color: var(--accent); }
	.grid .meta { padding: 7px 9px; display: flex; flex-direction: column; min-width: 0; }
	.grid .acts { position: absolute; top: 6px; right: 6px; display: none; gap: 1px; padding: 2px; border-radius: var(--radius); background: var(--surface); box-shadow: var(--shadow); }
	.grid .file:hover .acts { display: flex; }
	.list { border: 1px solid var(--border); border-radius: 8px; overflow: hidden; }
	.list .file { display: flex; align-items: center; gap: 10px; padding: 5px 10px; border-top: 1px solid var(--border); }
	.list .file:first-child { border-top: 0; }
	.list .thumb { width: 34px; height: 34px; flex: none; display: grid; place-items: center; border-radius: 4px; overflow: hidden; background: var(--surface-2); color: var(--text-3); }
	.list .thumb img { width: 100%; height: 100%; object-fit: cover; }
	.list .meta { flex: 1; min-width: 0; display: grid; grid-template-columns: minmax(0, 2fr) 160px minmax(0, 1.5fr); gap: 10px; align-items: center; }
	.list .acts { display: flex; gap: 1px; }
	.name { font-weight: 500; }
	.sub { font-size: 12px; }
	.uses { display: flex; gap: 6px; font-size: 12px; overflow: hidden; white-space: nowrap; }
	.uses a { color: var(--text-2); text-decoration: none; }
	.uses a:hover { color: var(--accent); }
	.uses a.trashed { text-decoration: line-through; }
	@media (hover: none) { .grid .acts { display: flex; } }
	.crumbs { display: flex; align-items: center; gap: 2px; min-width: 0; flex-wrap: wrap; }
	.crumbs button { padding: 2px 8px; border-radius: var(--radius-sm); font-size: 20px; font-weight: 650; letter-spacing: -0.01em; color: var(--text-3); }
	.crumbs button:hover { background: var(--hover); color: var(--text); }
	.crumbs button.here { color: var(--text); }
	.crumbs button.over, .folder.over { background: color-mix(in srgb, var(--accent) 20%, transparent); box-shadow: inset 0 0 0 1.5px var(--accent); }
	.count { font-size: 12.5px; white-space: nowrap; }
	.folders { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 8px; margin-bottom: 14px; }
	.folder { position: relative; display: flex; align-items: center; border: 1px solid var(--border); border-radius: 8px; background: var(--bg-side); }
	.folder:hover { border-color: var(--border-strong); }
	.fopen { flex: 1; min-width: 0; display: flex; align-items: center; gap: 9px; padding: 9px 10px; text-align: left; font-weight: 550; }
	.fopen :global(svg) { color: var(--accent); flex: none; }
	.fopen .n { margin-left: auto; font-size: 12px; font-weight: 450; }
	.facts { display: none; padding-right: 4px; }
	.folder:hover .facts { display: flex; }
	.folder:hover .n { display: none; }
	.file.dragging { opacity: 0.45; }
	.dropping .page { outline: 2px dashed var(--accent); outline-offset: -8px; border-radius: 12px; }
	.dropmsg { position: fixed; left: 50%; bottom: 28px; transform: translateX(-50%); z-index: 50; display: flex; align-items: center; gap: 8px; padding: 9px 16px; border-radius: 999px; background: var(--accent); color: #17130c; font-weight: 600; box-shadow: var(--shadow); pointer-events: none; }
	@media (hover: none) { .facts { display: flex; } .folder .n { display: none; } }
</style>
