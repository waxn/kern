<script lang="ts">
	import { X } from '@lucide/svelte';
	import { api } from '#lib/api.ts';
	import { bodyFor, formFor, type CalEvent, type EventForm } from './dates.ts';

	let { event = null, initial, onclose, onsaved }: {
		event?: CalEvent | null;
		initial: EventForm;
		onclose: () => void;
		onsaved: () => void;
	} = $props();

	// The form is its own copy: the page's list is not touched until it is saved.
	let f = $state<EventForm>(untrackedCopy());
	let error = $state('');
	let busy = $state(false);
	let confirmDelete = $state(false);
	let titleInput = $state<HTMLInputElement>();

	function untrackedCopy(): EventForm {
		return { ...(event ? formFor(event) : initial) };
	}

	$effect(() => titleInput?.focus());

	function setAllDay(on: boolean) {
		f.all_day = on;
		f.start = on ? f.start.slice(0, 10) : f.start.length === 10 ? f.start + 'T09:00' : f.start;
		f.end = on ? f.end.slice(0, 10) : f.end.length === 10 ? f.end + 'T10:00' : f.end;
	}
	// Moving the start drags the end along, so a one-hour event stays one hour.
	let lastStart = f.start;
	function startChanged() {
		const a = new Date(lastStart.length === 10 ? lastStart + 'T00:00' : lastStart).getTime();
		const b = new Date(f.start.length === 10 ? f.start + 'T00:00' : f.start).getTime();
		const e = new Date(f.end.length === 10 ? f.end + 'T00:00' : f.end).getTime();
		if (!isNaN(a) && !isNaN(b) && !isNaN(e) && e >= a) {
			const n = new Date(e + (b - a));
			const p = (x: number) => String(x).padStart(2, '0');
			const day = `${n.getFullYear()}-${p(n.getMonth() + 1)}-${p(n.getDate())}`;
			f.end = f.all_day ? day : `${day}T${p(n.getHours())}:${p(n.getMinutes())}`;
		}
		lastStart = f.start;
	}

	async function save() {
		if (busy) return;
		const built = bodyFor(f);
		if (built.error) return void (error = built.error);
		busy = true;
		error = '';
		try {
			if (event) await api.patch(`/calendar/events/${event.id}`, built.body);
			else await api.post('/calendar/events', built.body);
			onsaved();
		} catch (e) {
			error = (e as Error).message || 'Could not save the event.';
			busy = false;
		}
	}

	async function remove() {
		if (!event || busy) return;
		if (!confirmDelete) return void (confirmDelete = true);
		busy = true;
		try {
			await api.del(`/calendar/events/${event.id}`);
			onsaved();
		} catch (e) {
			error = (e as Error).message || 'Could not delete the event.';
			busy = false;
			confirmDelete = false;
		}
	}
</script>

<svelte:window onkeydown={(e) => e.key === 'Escape' && !busy && onclose()} />

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
<div class="overlay" onclick={(e) => e.target === e.currentTarget && !busy && onclose()}>
	<div class="dialog" role="dialog" aria-modal="true" aria-label={event ? 'Edit event' : 'New event'}>
	<form onsubmit={(e) => { e.preventDefault(); save(); }}>
		<header>
			<h2>{event ? 'Edit event' : 'New event'}</h2>
			<button type="button" class="icon-btn" aria-label="Close" onclick={onclose}><X size={16} /></button>
		</header>
		<input class="title" bind:this={titleInput} bind:value={f.title} placeholder="Event title" maxlength="300" />

		<label class="check"><input type="checkbox" checked={f.all_day} onchange={(e) => setAllDay(e.currentTarget.checked)} /> All day</label>
		<div class="row">
			<label class="field"><span>Starts</span>
				{#if f.all_day}<input class="input" type="date" bind:value={f.start} onchange={startChanged} />
				{:else}<input class="input" type="datetime-local" bind:value={f.start} onchange={startChanged} />{/if}
			</label>
			<label class="field"><span>Ends</span>
				{#if f.all_day}<input class="input" type="date" bind:value={f.end} />
				{:else}<input class="input" type="datetime-local" bind:value={f.end} />{/if}
			</label>
		</div>
		<div class="row">
			<label class="field"><span>Repeats</span>
				<select class="input" bind:value={f.freq}>
					<option value="">Does not repeat</option>
					<option value="day">Daily</option>
					<option value="week">Weekly</option>
					<option value="month">Monthly</option>
					<option value="year">Yearly</option>
				</select>
			</label>
			{#if f.freq}
				<label class="field narrow"><span>Every</span><input class="input" type="number" min="1" step="1" bind:value={f.interval} /></label>
			{/if}
		</div>
		{#if f.freq && event}<p class="hint">Changes and deletes apply to the whole series.</p>{/if}
		<label class="field"><span>Location</span><input class="input" bind:value={f.location} maxlength="300" /></label>
		<label class="field"><span>Notes</span><textarea class="input" rows="3" bind:value={f.notes}></textarea></label>

		{#if error}<p class="error" role="alert">{error}</p>{/if}
		<footer>
			{#if event}<button type="button" class="btn danger" onclick={remove} disabled={busy}>{confirmDelete ? 'Confirm delete' : 'Delete'}</button>{/if}
			<span class="grow"></span>
			<button type="button" class="btn ghost" onclick={onclose} disabled={busy}>Cancel</button>
			<button type="submit" class="btn primary" disabled={busy}>{event ? 'Save' : 'Create'}</button>
		</footer>
	</form>
	</div>
</div>

<style>
	.overlay { position: fixed; inset: 0; z-index: 90; display: grid; place-items: start center; padding-top: 12vh; background: rgb(0 0 0 / 0.42); }
	form { display: grid; gap: 12px; }
	.dialog { width: min(480px, calc(100vw - 24px)); max-height: 82vh; overflow-y: auto; padding: 16px 18px 14px; border-radius: var(--r-lg); background: var(--surface); border: 1px solid var(--border-strong); box-shadow: var(--shadow); }
	header { display: flex; align-items: center; justify-content: space-between; }
	h2 { margin: 0; font-size: 15px; font-weight: 650; }
	.title { font: inherit; font-size: 18px; font-weight: 600; padding: 4px 0 8px; border: 0; border-bottom: 1px solid var(--border-strong); outline: 0; background: none; color: var(--text); }
	.title:focus { border-bottom-color: var(--accent); }
	.row { display: flex; gap: 10px; flex-wrap: wrap; }
	.field { display: grid; gap: 4px; font-size: 12px; color: var(--text-3); flex: 1; min-width: 150px; }
	.field.narrow { flex: 0 0 90px; min-width: 0; }
	.field :global(.input) { width: 100%; box-sizing: border-box; }
	.check { display: flex; align-items: center; gap: 7px; font-size: 13px; color: var(--text-2); }
	.hint { margin: -4px 0 0; font-size: 12px; color: var(--text-3); }
	.error { margin: 0; font-size: 13px; color: var(--danger); }
	footer { display: flex; align-items: center; gap: 8px; margin-top: 2px; }
	.grow { flex: 1; }
</style>
