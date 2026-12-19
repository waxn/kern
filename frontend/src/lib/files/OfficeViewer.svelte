<script lang="ts">
	/* Spreadsheets (.xlsx, and CSV/TSV as a table) and slide decks (.pptx) shown in the browser. Read-only:
	   CSV stays editable as text in the editor next to it. */
	import { Download } from '@lucide/svelte';
	import { onMount } from 'svelte';
	import type { FileRef } from './kind.ts';
	import { extOf } from './kind.ts';
	import { MAX_ROWS, parseDelimited, readPptx, readXlsx, type Sheet, type Slide } from './office.ts';

	let { file, version = 0 }: { file: FileRef; version?: number } = $props();
	let sheets = $state<Sheet[]>([]);
	let slides = $state<Slide[]>([]);
	let active = $state(0);
	let error = $state('');
	let loading = $state(true);
	const ext = $derived(extOf(file.name));

	async function load() {
		loading = true;
		error = '';
		try {
			const res = await fetch(file.url, { cache: 'no-store' });
			if (!res.ok) throw new Error(`Could not load the file (${res.status}).`);
			if (ext === 'csv' || ext === 'tsv') {
				const rows = parseDelimited(await res.text(), ext === 'tsv' ? '\t' : ',');
				sheets = [{ name: file.name, rows: rows.slice(0, MAX_ROWS), truncated: rows.length > MAX_ROWS }];
			} else if (ext === 'pptx') slides = await readPptx(await res.arrayBuffer());
			else sheets = await readXlsx(await res.arrayBuffer());
			active = Math.min(active, Math.max(0, sheets.length - 1));
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		}
		loading = false;
	}
	onMount(load);
	let seen = version;
	$effect(() => { if (version !== seen) { seen = version; load(); } });

	const sheet = $derived(sheets[active]);
	const cols = $derived(sheet ? Math.max(1, ...sheet.rows.map((r) => r.length)) : 0);
	const letter = (i: number) => (i >= 26 ? String.fromCharCode(64 + Math.floor(i / 26)) : '') + String.fromCharCode(65 + (i % 26));
</script>

<div class="wrap">
	{#if ext !== 'csv' && ext !== 'tsv'}
		<div class="note">
			<span><b>View only.</b> {ext === 'pptx' ? 'Slides are shown as their text; layout, pictures and notes are left out.' : 'Values are shown as saved; formulas, formatting and charts are left out.'}</span>
			<a class="btn" href={file.url} download={file.name}><Download size={14} />Download to edit</a>
		</div>
	{/if}
	{#if loading}<p class="faint center">Opening…</p>
	{:else if error}<div class="empty center"><b>Could not open this file</b>{error}</div>
	{:else if ext === 'pptx'}
		<div class="deck">
			{#each slides as s (s.n)}
				<section class="slide">
					<span class="num">{s.n}</span>
					{#if s.title}<h3>{s.title}</h3>{/if}
					{#each s.lines as l, i (i)}<p>{l}</p>{/each}
					{#if !s.title && !s.lines.length}<p class="faint">(no text)</p>{/if}
				</section>
			{:else}<p class="faint center">No slides found.</p>{/each}
		</div>
	{:else if sheet}
		<div class="grid">
			<table>
				<thead><tr><th class="rn"></th>{#each Array(cols) as _, c (c)}<th>{letter(c)}</th>{/each}</tr></thead>
				<tbody>
					{#each sheet.rows as row, r (r)}
						<tr><th class="rn">{r + 1}</th>{#each Array(cols) as _, c (c)}<td>{row[c] ?? ''}</td>{/each}</tr>
					{/each}
				</tbody>
			</table>
			{#if sheet.truncated}<p class="faint center">Showing the first {MAX_ROWS.toLocaleString()} rows. Download the file for the rest.</p>{/if}
		</div>
		{#if sheets.length > 1}
			<div class="tabs" role="tablist">
				{#each sheets as s, i (i)}<button role="tab" aria-selected={i === active} class:on={i === active} onclick={() => (active = i)}>{s.name}</button>{/each}
			</div>
		{/if}
	{/if}
</div>

<style>
	.wrap { height: 100%; display: flex; flex-direction: column; min-height: 0; }
	.note { display: flex; align-items: center; gap: 12px; padding: 7px 12px; font-size: 12.5px; color: var(--text-2); border-bottom: 1px solid var(--border); background: color-mix(in srgb, var(--c-blue) 10%, var(--bg)); flex: none; }
	.note span { flex: 1; }
	.note b { color: var(--text); font-weight: 600; }
	.center { text-align: center; margin: 40px auto; max-width: 460px; }
	.grid { flex: 1; min-height: 0; overflow: auto; }
	table { border-collapse: separate; border-spacing: 0; font-size: 12.5px; font-variant-numeric: tabular-nums; }
	th, td { padding: 3px 9px; border-right: 1px solid var(--border); border-bottom: 1px solid var(--border); white-space: nowrap; max-width: 320px; overflow: hidden; text-overflow: ellipsis; }
	thead th { position: sticky; top: 0; z-index: 2; background: var(--surface-2); color: var(--text-3); font-weight: 550; text-align: center; }
	.rn { position: sticky; left: 0; z-index: 1; min-width: 38px; background: var(--surface-2); color: var(--text-3); text-align: right; font-weight: 450; }
	thead .rn { z-index: 3; }
	tbody tr:hover td { background: var(--hover); }
	.tabs { flex: none; display: flex; gap: 2px; padding: 4px 8px; border-top: 1px solid var(--border); background: var(--bg-side); overflow-x: auto; }
	.tabs button { padding: 3px 12px; border-radius: var(--radius-sm); color: var(--text-2); font-size: 12.5px; white-space: nowrap; }
	.tabs button.on { background: var(--bg); color: var(--text); box-shadow: 0 0 0 1px var(--border-strong); }
	.deck { flex: 1; overflow: auto; padding: 18px; display: grid; gap: 14px; align-content: start; background: var(--surface-2); }
	.slide { position: relative; max-width: 760px; width: 100%; margin: 0 auto; padding: 26px 30px; border-radius: var(--r-sm); background: #fff; color: #1d1d1b; box-shadow: 0 2px 10px rgba(0, 0, 0, 0.16); }
	.slide h3 { margin: 0 0 10px; font-size: 20px; line-height: 1.25; }
	.slide p { margin: 4px 0; line-height: 1.5; }
	.num { position: absolute; top: 8px; right: 12px; font-size: 11.5px; color: #8a8a85; }
</style>
