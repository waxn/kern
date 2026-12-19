<script lang="ts">
	/* Kern's viewer for everything the dedicated viewers don't take: it looks at the bytes.
	   Zip archives list their contents (entries open in Kern's viewer in turn); OpenDocument text,
	   sheets and slides show their text; RTF shows as text; anything that decodes as text is shown
	   as text; the rest gets an info card with the start of the file in hex. */
	import { Download, File as FileIcon, Folder } from '@lucide/svelte';
	import { ui } from '#lib/state/ui.svelte.ts';
	import { fileSize } from '#lib/util.ts';
	import { extOf, fileKind, type FileRef } from './kind.ts';

	let { file }: { file: FileRef } = $props();

	const MAX_READ = 60 * 1024 * 1024;
	type Entry = { name: string; dir: boolean; size: number; date: Date | null };
	type View =
		| { t: 'loading' }
		| { t: 'error'; msg: string }
		| { t: 'zip'; entries: Entry[]; zip: import('jszip') }
		| { t: 'doc'; label: string; blocks: { kind: 'h' | 'p' | 'row'; cells: string[] }[] }
		| { t: 'text'; text: string; note?: string }
		| { t: 'info'; hex: string; type: string };
	let view = $state<View>({ t: 'loading' });
	let blobs: string[] = [];

	const ODF: Record<string, string> = { odt: 'Document', ods: 'Spreadsheet', odp: 'Presentation', odg: 'Drawing', ott: 'Document template', ots: 'Spreadsheet template' };

	function rtfText(rtf: string): string {
		// Groups that hold no visible text, then control words; \'hh escapes and \uN unicode kept.
		let s = rtf.replace(/\{\\\*[^{}]*(\{[^{}]*\}[^{}]*)*\}/g, '');
		s = s.replace(/\{\\(fonttbl|colortbl|stylesheet|info|pict|header|footer)[\s\S]*?\}\s*\}/g, '');
		s = s.replace(/\\par[d]?\b ?/g, '\n').replace(/\\line\b ?/g, '\n').replace(/\\tab\b ?/g, '\t');
		s = s.replace(/\\'([0-9a-f]{2})/gi, (_, h) => String.fromCharCode(parseInt(h, 16)));
		s = s.replace(/\\u(-?\d+)\??/g, (_, n) => String.fromCharCode((+n + 65536) % 65536));
		s = s.replace(/\\[a-z]+-?\d* ?/gi, '').replace(/\\([{}\\])/g, '$1').replace(/[{}]/g, '');
		return s.replace(/\n{3,}/g, '\n\n').trim();
	}

	function odfBlocks(xml: string) {
		const doc = new DOMParser().parseFromString(xml, 'application/xml');
		const out: { kind: 'h' | 'p' | 'row'; cells: string[] }[] = [];
		const text = (el: Element) => (el.textContent ?? '').replace(/\s+/g, ' ').trim();
		const walk = (el: Element) => {
			for (const c of Array.from(el.children)) {
				const n = c.localName;
				if (n === 'h') out.push({ kind: 'h', cells: [text(c)] });
				else if (n === 'p') { const t = text(c); if (t) out.push({ kind: 'p', cells: [t] }); }
				else if (n === 'table-row') {
					const cells = Array.from(c.children).filter((x) => x.localName === 'table-cell').map(text);
					while (cells.length && !cells[cells.length - 1]) cells.pop();
					if (cells.length) out.push({ kind: 'row', cells });
				} else if (n === 'page' || n === 'table') {
					if (out.length) out.push({ kind: 'h', cells: [c.getAttribute('draw:name') || c.getAttribute('table:name') || ''] });
					walk(c);
				} else walk(c);
			}
		};
		walk(doc.documentElement);
		return out;
	}

	function hexDump(b: Uint8Array): string {
		const lines: string[] = [];
		for (let i = 0; i < b.length; i += 16) {
			const row = b.slice(i, i + 16);
			const hex = Array.from(row, (x) => x.toString(16).padStart(2, '0')).join(' ');
			const asc = Array.from(row, (x) => (x >= 32 && x < 127 ? String.fromCharCode(x) : '·')).join('');
			lines.push(`${i.toString(16).padStart(6, '0')}  ${hex.padEnd(47)}  ${asc}`);
		}
		return lines.join('\n');
	}

	async function load() {
		view = { t: 'loading' };
		try {
			if (file.size && file.size > MAX_READ) {
				const head = await fetch(file.url, { headers: { Range: 'bytes=0-511' } }).then((r) => r.arrayBuffer());
				view = { t: 'info', hex: hexDump(new Uint8Array(head).slice(0, 512)), type: file.mime || 'unknown' };
				return;
			}
			const res = await fetch(file.url);
			if (!res.ok) throw new Error(`Could not load the file (${res.status}).`);
			const buf = await res.arrayBuffer();
			const bytes = new Uint8Array(buf);
			const ext = extOf(file.name);
			if (bytes[0] === 0x50 && bytes[1] === 0x4b && bytes[2] === 3 && bytes[3] === 4) {
				const { default: JSZip } = await import('jszip');
				const zip = await JSZip.loadAsync(buf);
				const content = zip.file('content.xml');
				if (content && (ODF[ext] || zip.file('mimetype'))) {
					view = { t: 'doc', label: ODF[ext] ?? 'OpenDocument', blocks: odfBlocks(await content.async('string')) };
					return;
				}
				const entries: Entry[] = [];
				zip.forEach((path, e) => entries.push({ name: path, dir: e.dir, size: (e as unknown as { _data?: { uncompressedSize?: number } })._data?.uncompressedSize ?? 0, date: e.date ?? null }));
				entries.sort((a, b) => a.name.localeCompare(b.name));
				view = { t: 'zip', entries, zip };
				return;
			}
			const head = new TextDecoder('latin1').decode(bytes.slice(0, 6));
			if (head.startsWith('{\\rtf')) {
				view = { t: 'text', text: rtfText(new TextDecoder('latin1').decode(bytes)), note: 'Rich text, shown as plain text.' };
				return;
			}
			const sample = bytes.slice(0, 8192);
			if (!sample.includes(0)) {
				try {
					view = { t: 'text', text: new TextDecoder('utf-8', { fatal: true }).decode(bytes) };
					return;
				} catch { /* not UTF-8: binary */ }
			}
			view = { t: 'info', hex: hexDump(bytes.slice(0, 512)), type: file.mime || 'unknown' };
		} catch (e) {
			view = { t: 'error', msg: e instanceof Error ? e.message : String(e) };
		}
	}

	async function openEntry(e: Entry) {
		if (view.t !== 'zip' || e.dir) return;
		const f = view.zip.file(e.name);
		if (!f) return;
		const name = e.name.split('/').pop() || e.name;
		const blob = await f.async('blob');
		const url = URL.createObjectURL(blob);
		blobs.push(url);
		const mime = fileKind({ name, mime: '' }) === 'image' && /\.svg$/i.test(name) ? 'image/svg+xml' : '';
		// Closing it comes back to this archive.
		ui.preview = { file: { url, name, mime, size: e.size }, back: ui.preview ?? undefined };
	}

	$effect(() => {
		void file.url;
		load();
	});
	$effect(() => () => blobs.forEach((u) => URL.revokeObjectURL(u)));
</script>

<div class="gv">
	{#if view.t === 'loading'}<p class="msg faint">Loading…</p>
	{:else if view.t === 'error'}<p class="msg">{view.msg}</p>
	{:else if view.t === 'zip'}
		<div class="note faint">{view.entries.filter((e) => !e.dir).length} files in this archive. Open one to view it here.</div>
		<div class="list">
			{#each view.entries as e (e.name)}
				{@const depth = e.name.replace(/\/$/, '').split('/').length - 1}
				<button class="entry" class:dir={e.dir} style:padding-left="{12 + depth * 16}px" disabled={e.dir} onclick={() => openEntry(e)}>
					{#if e.dir}<Folder size={14} />{:else}<FileIcon size={14} />{/if}
					<span class="truncate">{e.name.replace(/\/$/, '').split('/').pop()}</span>
					<span class="grow"></span>
					{#if !e.dir && e.size}<span class="faint">{fileSize(e.size)}</span>{/if}
					{#if e.date && !e.dir}<span class="faint date">{e.date.toLocaleDateString()}</span>{/if}
				</button>
			{/each}
		</div>
	{:else if view.t === 'doc'}
		<div class="note faint">OpenDocument {view.label.toLowerCase()}: its text, without the layout.</div>
		<article class="doc">
			{#each view.blocks as b, i (i)}
				{#if b.kind === 'h'}{#if b.cells[0]}<h3>{b.cells[0]}</h3>{/if}
				{:else if b.kind === 'p'}<p>{b.cells[0]}</p>
				{:else}<div class="row">{#each b.cells as c, j (j)}<span>{c}</span>{/each}</div>{/if}
			{:else}<p class="faint">No text in this file.</p>{/each}
		</article>
	{:else if view.t === 'text'}
		{#if view.note}<div class="note faint">{view.note}</div>{/if}
		<pre class="text">{view.text}</pre>
	{:else}
		<div class="info">
			<FileIcon size={40} strokeWidth={1.25} class="faint" />
			<b class="truncate">{file.name}</b>
			<span class="faint">{view.type}{file.size ? ` · ${fileSize(file.size)}` : ''}</span>
			<p class="faint">Kern has no viewer for this kind of file. This is how it starts:</p>
			<pre class="hex">{view.hex}</pre>
			<a class="btn primary" href={file.url} download={file.name}><Download size={14} />Download</a>
		</div>
	{/if}
</div>

<style>
	.gv { position: absolute; inset: 0; overflow: auto; }
	.msg { padding: 40px; text-align: center; }
	.note { padding: 8px 16px; font-size: 12.5px; border-bottom: 1px solid var(--border); }
	.list { display: flex; flex-direction: column; padding: 6px 0; }
	.entry { display: flex; align-items: center; gap: 8px; padding: 5px 16px; border: 0; background: none; color: var(--text); font: inherit; font-size: 13.5px; text-align: left; cursor: pointer; }
	.entry:hover:not(:disabled) { background: var(--hover); }
	.entry.dir { color: var(--text-2); cursor: default; }
	.entry .date { min-width: 80px; text-align: right; }
	.grow { flex: 1; }
	.truncate { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
	.doc { max-width: 820px; margin: 0 auto; padding: 24px 28px 60px; line-height: 1.6; }
	.doc h3 { margin: 18px 0 6px; font-size: 16px; }
	.doc p { margin: 0 0 10px; }
	.doc .row { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(80px, 1fr); gap: 1px; font-size: 13px; border-bottom: 1px solid var(--border); }
	.doc .row span { padding: 3px 6px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	.text { margin: 0; padding: 16px 20px; font: 13px/1.55 var(--font-mono); white-space: pre-wrap; word-break: break-word; }
	.info { max-width: 640px; margin: 40px auto; padding: 0 16px; display: flex; flex-direction: column; align-items: center; gap: 8px; text-align: center; }
	.hex { align-self: stretch; margin: 4px 0 8px; padding: 10px 12px; border-radius: var(--r-sm); background: var(--surface-2); font: 11.5px/1.5 var(--font-mono); text-align: left; overflow-x: auto; white-space: pre; }
</style>
