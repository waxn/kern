<script lang="ts">
	// Add, change or delete one row of an app's database table.
	import { Trash2 } from '@lucide/svelte';
	import { onMount } from 'svelte';
	import { ApiError } from '#lib/api.ts';
	import { ui } from '#lib/state/ui.svelte.ts';
	import { fileSize, modKey } from '#lib/util.ts';
	import { appsApi, type DbCell, type DbColumn } from './types.ts';
	import { expectOf, isBlob, typed } from './dbedit.ts';

	let { slug, file, table, columns, row = null, focus = '', onclose, onsaved }: {
		slug: string; file: string; table: string; columns: DbColumn[];
		/** null: a new row. `cut` names the columns whose value arrived shortened. */
		row?: { key: string; values: Record<string, DbCell>; cut: string[] } | null;
		focus?: string; onclose: () => void; onsaved: () => void;
	} = $props();

	interface Field { col: DbColumn; was: DbCell; text: string; isNull: boolean; touched: boolean; locked: string }

	// The dialog is created anew for every row, so the first values of the props are the right ones.
	// svelte-ignore state_referenced_locally
	let fields = $state<Field[]>(columns.map((col) => {
		const was = row ? (row.values[col.name] ?? null) : null;
		const locked = isBlob(was) ? `BLOB · ${fileSize(was.blob)}` : row?.cut.includes(col.name) ? 'Loading…' : '';
		return { col, was, text: was === null || isBlob(was) ? '' : String(was), isNull: !!row && was === null, touched: false, locked };
	}));
	let busy = $state(false);
	let error = $state('');
	let form = $state<HTMLFormElement>();

	const message = (e: unknown) => (e instanceof ApiError || e instanceof Error ? e.message : String(e));
	const changed = (f: Field) =>
		!f.locked && (row ? f.isNull !== (f.was === null) || (!f.isNull && f.text !== (f.was === null ? '' : String(f.was))) : f.touched);
	let dirty = $derived(fields.some(changed));

	function focusField(name: string) {
		const boxes = [...(form?.querySelectorAll('textarea') ?? [])];
		(boxes.find((b) => b.dataset.col === name && !b.disabled) ?? boxes.find((b) => !b.disabled))?.focus();
	}

	onMount(async () => {
		focusField(focus);
		for (const f of fields.filter((f) => row?.cut.includes(f.col.name) && !isBlob(f.was))) {
			try {
				const r = await appsApi.dbCell(slug, { file, table, key: row!.key, column: f.col.name });
				f.was = r.value;
				f.text = r.value === null ? '' : String(r.value);
				f.isNull = r.value === null;
				f.locked = '';
				if (f.col.name === focus) queueMicrotask(() => focusField(focus));
			} catch (e) {
				f.locked = message(e);
			}
		}
	});

	const valueOf = (f: Field) => (f.isNull ? null : typed(f.text, f.col.type, f.was));

	async function send(body: Parameters<typeof appsApi.dbWrite>[1]) {
		busy = true;
		error = '';
		try {
			await appsApi.dbWrite(slug, body);
			onsaved();
		} catch (e) {
			error = message(e);
		} finally {
			busy = false;
		}
	}

	function save() {
		if (busy || (row && !dirty)) return;
		const edits = fields.filter(changed);
		const values = Object.fromEntries(edits.map((f) => [f.col.name, valueOf(f)]));
		const shown = row;
		if (!shown) {
			send({ file, table, op: 'insert', values });
			return;
		}
		// The whole row as shown must be unchanged (not only the edited columns): a rowid the app reused for
		// another row, or a change made meanwhile, is refused. Edited long values are compared in full.
		const full = Object.fromEntries(edits.filter((f) => shown.cut.includes(f.col.name)).map((f) => [f.col.name, f.was]));
		send({ file, table, op: 'update', key: shown.key, values, expect: expectOf(shown.values, shown.cut, full) });
	}

	async function remove() {
		if (!row || busy) return;
		if (!(await ui.confirm({ title: 'Delete this row?', message: `It is removed from ${table} for good, along with anything the database deletes with it.`, confirmLabel: 'Delete', danger: true }))) return;
		// Only a row that still looks like the one shown is deleted.
		send({ file, table, op: 'delete', key: row.key, expect: expectOf(row.values, row.cut) });
	}

	function onKey(e: KeyboardEvent) {
		if (ui.confirmState) return;
		if (e.key === 'Escape' && !busy && !dirty) onclose();
		if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
			e.preventDefault();
			save();
		}
	}
</script>

<svelte:window onkeydown={onKey} />

<!-- svelte-ignore a11y_no_static_element_interactions -->
<div class="overlay" onmousedown={(e) => e.target === e.currentTarget && !busy && !dirty && onclose()}>
	<div class="dialog popover" role="dialog" aria-label={row ? 'Edit row' : 'New row'}>
		<h3>{row ? 'Edit row' : 'New row'} <span class="faint mono">{table}</span></h3>
		<form bind:this={form} onsubmit={(e) => { e.preventDefault(); save(); }}>
			{#each fields as f (f.col.name)}
				<div class="field">
					<div class="label">
						<span class="mono truncate">{f.col.name}</span>
						<span class="faint">{f.col.type}{f.col.pk ? ' · key' : ''}</span>
						<span class="grow"></span>
						{#if !f.locked}
							<label class="faint"><input type="checkbox" checked={f.isNull} onchange={(e) => { f.isNull = e.currentTarget.checked; f.touched = true; }} />NULL</label>
						{/if}
					</div>
					<textarea class="input mono" data-col={f.col.name} aria-label={f.col.name} rows={Math.min(8, Math.max(1, f.text.split('\n').length, Math.ceil(f.text.length / 70)))}
						spellcheck="false" disabled={!!f.locked}
						placeholder={f.locked || (f.isNull ? 'NULL' : !row && !f.touched ? 'default' : '')}
						value={f.isNull || f.locked ? '' : f.text}
						oninput={(e) => { f.text = e.currentTarget.value; f.isNull = false; f.touched = true; }}></textarea>
				</div>
			{/each}
		</form>
		{#if error}<p class="err">{error}</p>{/if}
		<div class="foot">
			{#if row}<button type="button" class="btn ghost del" disabled={busy} onclick={remove}><Trash2 size={13} />Delete row</button>{/if}
			<span class="grow faint">{modKey}+Enter saves</span>
			<button type="button" class="btn ghost" disabled={busy} onclick={onclose}>Cancel</button>
			<button type="button" class="btn primary" disabled={busy || (!!row && !dirty)} onclick={save}>{busy ? 'Saving…' : row ? 'Save' : 'Add row'}</button>
		</div>
	</div>
</div>

<style>
	.overlay { position: fixed; inset: 0; z-index: 850; display: grid; place-items: center; padding: 16px; background: rgba(0, 0, 0, 0.5); }
	.dialog { display: flex; flex-direction: column; gap: 12px; width: min(600px, 100%); max-height: calc(100dvh - 32px); padding: 18px 20px; }
	h3 { margin: 0; font-size: 15px; }
	h3 span { font-size: 12.5px; font-weight: 400; margin-left: 6px; }
	form { display: flex; flex-direction: column; gap: 10px; min-height: 0; overflow-y: auto; padding: 2px; }
	.field { display: flex; flex-direction: column; gap: 4px; }
	.label { display: flex; align-items: center; gap: 8px; font-size: 12px; }
	.label label { display: inline-flex; align-items: center; gap: 4px; cursor: pointer; }
	textarea { width: 100%; flex: none; font-size: 12.5px; line-height: 1.5; resize: vertical; }
	.mono { font-family: var(--font-mono); }
	.grow { flex: 1; }
	.foot { display: flex; align-items: center; gap: 8px; font-size: 12px; flex-wrap: wrap; }
	.del { color: var(--danger); }
	.err { margin: 0; color: var(--danger); font: 12.5px/1.5 var(--font-mono); overflow-wrap: anywhere; }
</style>
