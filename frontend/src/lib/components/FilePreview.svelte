<script lang="ts">
	/* Kern's file viewer, for every kind of file: images full-bleed (click to zoom); PDFs,
	   text/Markdown/code, HTML pages, Word, Excel and PowerPoint in a themed sheet; anything else
	   in GenericViewer (archives, OpenDocument, RTF, text, or an info card); audio and video hand
	   off to the app-wide player. Open it from anywhere with ui.openFile(). */
	import { Download, FileText, X } from '@lucide/svelte';
	import DocxViewer from '#lib/files/DocxViewer.svelte';
	import GenericViewer from '#lib/files/GenericViewer.svelte';
	import OfficeViewer from '#lib/files/OfficeViewer.svelte';
	import HtmlView from '#lib/files/HtmlView.svelte';
	import PdfViewer from '#lib/files/PdfViewer.svelte';
	import TextEditor from '#lib/files/TextEditor.svelte';
	import { extOf, fileKind, type FileRef } from '#lib/files/kind.ts';
	import { player } from '#lib/files/player.svelte.ts';
	import { ui } from '#lib/state/ui.svelte.ts';
	import { fileSize } from '#lib/util.ts';

	let { file, onclose, onchange }: { file: FileRef; onclose: () => void; onchange?: () => void } = $props();
	let kind = $derived(fileKind(file));
	let dirty = $state(false);
	let sheet = $derived(kind !== 'image');
	let zoom = $state(false);
	// CSV and TSV open as a table, with the text (editable) a click away, like HTML.
	let isTable = $derived(kind === 'text' && ['csv', 'tsv'].includes(extOf(file.name)));
	let tableMode = $state<'table' | 'text'>('table');
	// HTML files open rendered, with their source a click away (edits there refresh the page view).
	let isHtml = $derived(kind === 'text' && ['html', 'htm', 'xhtml'].includes(extOf(file.name)));
	let htmlMode = $state<'page' | 'source'>('page');
	let saves = $state(0);

	// Media plays in the persistent player instead of this overlay.
	$effect(() => {
		if (kind === 'audio' || kind === 'video') {
			player.open(file);
			onclose();
		}
	});

	async function close() {
		if (dirty && !(await ui.confirm({ title: 'Discard unsaved changes?', message: `Your edits to “${file.name}” have not been saved.`, confirmLabel: 'Discard', danger: true }))) return;
		onclose();
	}
	function keydown(e: KeyboardEvent) {
		// Let the viewer inside handle Escape first (closing its own popovers); it marks the event.
		if (e.key === 'Escape') setTimeout(() => !e.defaultPrevented && !ui.confirmState && close());
	}
</script>

<svelte:window onkeydown={keydown} />

{#if kind !== 'audio' && kind !== 'video'}
	<!-- svelte-ignore a11y_no_static_element_interactions, a11y_click_events_have_key_events -->
	<div class="overlay" class:sheet onclick={(e) => e.target === e.currentTarget && close()}>
		{#if sheet}
			<div class="panel" role="dialog" aria-label={file.name}>
				<div class="head">
					<FileText size={15} class="faint" />
					<span class="truncate name">{file.name}</span>
					{#if file.size}<span class="faint size">{fileSize(file.size)}</span>{/if}
					<span class="grow"></span>
					{#if isTable}
						<div class="seg" role="radiogroup" aria-label="Show">
							<button role="radio" aria-checked={tableMode === 'table'} class:on={tableMode === 'table'} onclick={() => (tableMode = 'table')}>Table</button>
							<button role="radio" aria-checked={tableMode === 'text'} class:on={tableMode === 'text'} onclick={() => (tableMode = 'text')}>Text</button>
						</div>
					{/if}
					{#if isHtml}
						<div class="seg" role="radiogroup" aria-label="Show">
							<button role="radio" aria-checked={htmlMode === 'page'} class:on={htmlMode === 'page'} onclick={() => (htmlMode = 'page')}>Page</button>
							<button role="radio" aria-checked={htmlMode === 'source'} class:on={htmlMode === 'source'} onclick={() => (htmlMode = 'source')}>Source</button>
						</div>
					{/if}
					<a class="icon-btn" href={file.url} download={file.name} title="Download"><Download size={15} /></a>
					<button class="icon-btn" title="Close (Esc)" onclick={close}><X size={16} /></button>
				</div>
				<div class="body">
					{#if kind === 'pdf'}<PdfViewer {file} onsaved={onchange} />
					{:else if isHtml}
						<div class="layer" class:hidden={htmlMode !== 'page'}><HtmlView {file} version={saves} /></div>
						<div class="layer" class:hidden={htmlMode !== 'source'}><TextEditor {file} bind:dirty onsaved={() => (saves++, onchange?.())} /></div>
					{:else if isTable}
						<div class="layer" class:hidden={tableMode !== 'table'}><OfficeViewer {file} version={saves} /></div>
						<div class="layer" class:hidden={tableMode !== 'text'}><TextEditor {file} bind:dirty onsaved={() => (saves++, onchange?.())} /></div>
					{:else if kind === 'markdown' || kind === 'text'}<TextEditor {file} bind:dirty onsaved={onchange} />
					{:else if kind === 'sheet' || kind === 'slides'}<OfficeViewer {file} />
					{:else if kind === 'docx'}<DocxViewer {file} />
					{:else}<GenericViewer {file} />{/if}
				</div>
			</div>
		{:else}
			<div class="bar">
				<span class="truncate">{file.name}</span>
				<a class="icon-btn" href={file.url} download={file.name} title="Download"><Download size={15} /></a>
				<button class="icon-btn" title="Close (Esc)" onclick={close}><X size={16} /></button>
			</div>
			<!-- svelte-ignore a11y_no_static_element_interactions, a11y_click_events_have_key_events -->
			<div class="stage" class:zoom onclick={(e) => e.target === e.currentTarget && close()}>
				<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
				<img src={file.url} alt={file.name} title={zoom ? 'Fit to screen' : 'Actual size'} onclick={() => (zoom = !zoom)} />
			</div>
		{/if}
	</div>
{/if}

<style>
	.overlay { position: fixed; inset: 0; z-index: 940; display: flex; flex-direction: column; background: rgba(0, 0, 0, 0.85); animation: fade 0.12s; }
	.overlay.sheet { background: rgba(0, 0, 0, 0.55); padding: 18px; }
	.panel { flex: 1; min-height: 0; display: flex; flex-direction: column; max-width: 1400px; width: 100%; margin: 0 auto; background: var(--bg); color: var(--text); border-radius: var(--r-md); overflow: hidden; box-shadow: var(--shadow); animation: pop 0.14s var(--ease); }
	.head { display: flex; align-items: center; gap: 8px; height: 42px; padding: 0 8px 0 14px; border-bottom: 1px solid var(--border); flex: none; }
	.name { font-weight: 550; }
	.size { font-size: 12px; white-space: nowrap; }
	.grow { flex: 1; }
	.body { flex: 1; min-height: 0; position: relative; }
	.layer { position: absolute; inset: 0; }
	.layer.hidden { display: none; }
	.seg { display: flex; border: 1px solid var(--border); border-radius: var(--r-sm); overflow: hidden; margin-right: 4px; }
	.seg button { border: 0; background: transparent; color: var(--text-2, inherit); padding: 3px 10px; font-size: 12.5px; cursor: pointer; }
	.seg button + button { border-left: 1px solid var(--border); }
	.seg button.on { background: var(--text); color: var(--bg); }
	.bar { display: flex; align-items: center; gap: 6px; height: 44px; padding: 0 12px; color: #eee; }
	.bar span { flex: 1; }
	.bar :global(.icon-btn) { color: #ddd; }
	.stage { flex: 1; min-height: 0; display: grid; place-items: center; padding: 0 20px 20px; }
	img { max-width: 100%; max-height: 100%; border-radius: 4px; cursor: zoom-in; }
	.stage.zoom { display: block; overflow: auto; text-align: center; }
	.stage.zoom img { max-width: none; max-height: none; cursor: zoom-out; }
	@media (max-width: 700px) { .overlay.sheet { padding: 0; } .panel { border-radius: 0; } }
</style>
