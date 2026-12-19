<script lang="ts">
	import { goto } from '$app/navigation';
	import { CalendarDays, ChevronLeft, ChevronRight, Check, Plus, Repeat } from '@lucide/svelte';
	import { untrack } from 'svelte';
	import { api, qs } from '#lib/api.ts';
	import { addDays, blankForm, instant, localKey, type CalEvent, type EventForm } from '#lib/calendar/dates.ts';
	import EventDialog from '#lib/calendar/EventDialog.svelte';
	import { counts, fmtDue, localDate } from '#lib/learn/util.svelte.ts';
	import { ui } from '#lib/state/ui.svelte.ts';
	import { parseTask } from '#lib/tasks/parse.ts';
	import type { Task } from '#lib/types.ts';

	type Mode = 'month' | 'week';
	const WEEKDAYS = Array.from({ length: 7 }, (_, i) => new Date(2024, 0, 1 + i).toLocaleDateString(undefined, { weekday: 'short' }));
	const MAX_CHIPS = 3;

	let mode = $state<Mode>('month');
	let cursor = $state(new Date());
	let selected = $state(localKey(new Date()));
	let events = $state<CalEvent[]>([]);
	let tasks = $state<Task[]>([]);
	let loading = $state(false);
	let failed = $state('');
	let dlg = $state<{ event: CalEvent | null; initial: EventForm } | null>(null);
	let draft = $state('');
	let seq = 0;

	// The visible cells: six weeks for a month, or one week, starting on Monday.
	let days = $derived.by(() => {
		const first = mode === 'month' ? new Date(cursor.getFullYear(), cursor.getMonth(), 1) : new Date(cursor.getFullYear(), cursor.getMonth(), cursor.getDate());
		const start = addDays(first, -((first.getDay() + 6) % 7));
		return Array.from({ length: mode === 'month' ? 42 : 7 }, (_, i) => addDays(start, i));
	});
	let from = $derived(localKey(days[0]));
	let to = $derived(localKey(addDays(days[days.length - 1], 1)));
	let todayKey = $derived(localKey(new Date()));
	let label = $derived(
		mode === 'month'
			? cursor.toLocaleDateString(undefined, { month: 'long', year: 'numeric' })
			: `${days[0].toLocaleDateString(undefined, { month: 'short', day: 'numeric' })} – ${days[6].toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })}`
	);

	interface Item { key: string; kind: 'event' | 'task'; title: string; time: string; event?: CalEvent; task?: Task; sort: number }

	// All-day events are stored as local midnight (an instant), so they land on the local day like any other.
	const eventDay = (e: CalEvent): string => localKey(instant(e.occurrence_start ?? e.start));

	// Everything placed on its day: all-day events first, then timed ones, then tasks.
	let byDay = $derived.by(() => {
		const map: Record<string, Item[]> = {};
		for (const e of events) {
			const s = instant(e.occurrence_start ?? e.start);
			if (isNaN(s.getTime())) continue;
			(map[eventDay(e)] ??= []).push({
				key: `e${e.id}|${e.occurrence_start}`, kind: 'event', title: e.title || 'Untitled', event: e,
				time: e.all_day ? 'All day' : s.toLocaleTimeString([], s.getMinutes() ? { hour: 'numeric', minute: '2-digit' } : { hour: 'numeric' }),
				sort: e.all_day ? -1 : s.getHours() * 60 + s.getMinutes()
			});
		}
		for (const t of tasks) if (t.due) (map[t.due.slice(0, 10)] ??= []).push({ key: `t${t.id}`, kind: 'task', title: t.title || 'Untitled task', task: t, time: '', sort: 2000 + (t.done ? 1 : 0) });
		for (const k of Object.keys(map)) map[k].sort((a, b) => a.sort - b.sort);
		return map;
	});

	let dayItems = $derived(byDay[selected] ?? []);
	let selectedDate = $derived(new Date(selected + 'T00:00'));

	async function load() {
		const n = ++seq;
		loading = true;
		try {
			const r = await api.get<{ events: CalEvent[]; tasks: Task[] }>('/calendar' + qs({ from, to }));
			if (n !== seq) return;
			events = r.events;
			tasks = r.tasks;
			failed = '';
		} catch (e) {
			if (n === seq) failed = (e as Error).message || 'Could not load the calendar.';
		} finally {
			if (n === seq) loading = false;
		}
	}
	// Only when the visible window changes: no polling.
	$effect(() => {
		void from; void to;
		untrack(load);
	});

	function go(n: number) {
		cursor = mode === 'month' ? new Date(cursor.getFullYear(), cursor.getMonth() + n, 1) : addDays(cursor, 7 * n);
		selected = localKey(mode === 'month' ? cursor : cursor);
	}
	function goToday() {
		cursor = new Date();
		selected = localKey(cursor);
	}
	function pick(d: Date) {
		selected = localKey(d);
		if (mode === 'month' && d.getMonth() !== cursor.getMonth()) cursor = new Date(d.getFullYear(), d.getMonth(), 1);
	}

	function newEvent(day: Date = selectedDate) {
		dlg = { event: null, initial: blankForm(day) };
	}
	function saved() {
		dlg = null;
		load();
	}

	async function toggle(t: Task) {
		const was = t.done;
		t.done = !was;
		try {
			const saved = await api.patch<Task>(`/tasks/${t.id}`, { done: !was, today: localDate() });
			Object.assign(t, saved);
			counts.refresh();
			// A repeating task moves to its next day, so the window has to be read again.
			if (t.recurrence) load();
		} catch (e) {
			t.done = was;
			ui.error(e);
		}
	}

	let adding = false;
	async function addTask() {
		const p = draft.trim() ? parseTask(draft) : null;
		if (!p?.title || adding) return;
		adding = true;
		const typed = draft;
		draft = '';
		try {
			await api.post('/tasks', { title: p.title, due: p.due ?? selected, priority: p.priority, recurrence: p.recurrence });
			counts.refresh();
			await load();
		} catch (e) {
			draft = typed;
			ui.error(e);
		} finally {
			adding = false;
		}
	}

	const openTask = (t: Task) => goto(`/tasks?view=open&task=${t.id}`);
	const nice = (d: Date) => d.toLocaleDateString(undefined, { weekday: 'long', month: 'long', day: 'numeric' });
</script>

<div class="wrap">
	<section class="cal" aria-label="Calendar">
		<header class="bar">
			<h1>{label}</h1>
			{#if loading}<span class="spin" aria-label="Loading"></span>{/if}
			<span class="grow"></span>
			<div class="seg" role="group" aria-label="View">
				<button class:on={mode === 'month'} aria-pressed={mode === 'month'} onclick={() => (mode = 'month')}>Month</button>
				<button class:on={mode === 'week'} aria-pressed={mode === 'week'} onclick={() => (mode = 'week')}>Week</button>
			</div>
			<!-- One group, so ‹ Today › wrap to the next line together on a narrow window. -->
			<div class="step">
				<button class="icon-btn" aria-label="Previous" onclick={() => go(-1)}><ChevronLeft size={16} /></button>
				<button class="btn" onclick={goToday}>Today</button>
				<button class="icon-btn" aria-label="Next" onclick={() => go(1)}><ChevronRight size={16} /></button>
			</div>
			<button class="btn primary" onclick={() => newEvent()}><Plus size={14} /> Event</button>
		</header>

		{#if failed}
			<p class="error" role="alert">{failed} <button class="btn" onclick={load}>Retry</button></p>
		{/if}

		<div class="grid" class:week={mode === 'week'}>
			{#each WEEKDAYS as w (w)}<div class="wd">{w}</div>{/each}
			{#each days as d (localKey(d))}
				{@const key = localKey(d)}
				{@const list = byDay[key] ?? []}
				{@const shown = mode === 'week' ? list : list.slice(0, MAX_CHIPS)}
				<div class="day" class:other={mode === 'month' && d.getMonth() !== cursor.getMonth()} class:today={key === todayKey} class:sel={key === selected}
					role="button" tabindex="0" aria-label={nice(d)} aria-pressed={key === selected}
					onclick={() => pick(d)} ondblclick={() => newEvent(d)}
					onkeydown={(e) => (e.key === 'Enter' || e.key === ' ') && e.target === e.currentTarget && (e.preventDefault(), pick(d))}>
					<span class="num">{d.getDate() === 1 && mode === 'month' ? d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) : d.getDate()}</span>
					<div class="chips">
						{#each shown as it (it.key)}
							{#if it.kind === 'event'}
								<button class="chip ev" class:allday={it.event?.all_day} title={it.title}
									onclick={(e) => { e.stopPropagation(); pick(d); dlg = { event: it.event!, initial: blankForm(d) }; }}>
									<span class="t">{it.time === 'All day' ? '' : it.time}</span><span class="txt">{it.title}</span>
								</button>
							{:else}
								<button class="chip tk" class:done={it.task?.done} class:late={!it.task?.done && key < todayKey} title={it.title}
									onclick={(e) => { e.stopPropagation(); pick(d); }}>
									<span class="box">{#if it.task?.done}<Check size={9} strokeWidth={3} />{/if}</span><span class="txt">{it.title}</span>
								</button>
							{/if}
						{/each}
						{#if list.length > shown.length}<span class="more">+{list.length - shown.length} more</span>{/if}
					</div>
				</div>
			{/each}
		</div>
	</section>

	<aside class="panel" aria-label="Selected day">
		<div class="phead">
			<div>
				<h2>{selected === todayKey ? 'Today' : selectedDate.toLocaleDateString(undefined, { weekday: 'long' })}</h2>
				<span class="faint">{selectedDate.toLocaleDateString(undefined, { month: 'long', day: 'numeric', year: 'numeric' })}</span>
			</div>
			<button class="btn" onclick={() => newEvent()}><CalendarDays size={14} /> New event</button>
		</div>

		<form class="add" onsubmit={(e) => { e.preventDefault(); addTask(); }}>
			<Plus size={15} class="faint" />
			<input bind:value={draft} placeholder="Add a task for this day" aria-label="Add a task for this day" />
		</form>

		<ul class="items">
			{#each dayItems as it (it.key)}
				<li>
					{#if it.kind === 'event'}
						<button class="row ev" onclick={() => (dlg = { event: it.event!, initial: blankForm(selectedDate) })}>
							<span class="bar-c"></span>
							<span class="body">
								<b>{it.title}</b>
								<span class="faint">{it.time}{#if it.event?.location}{' · ' + it.event.location}{/if}</span>
							</span>
							{#if it.event?.recurrence}<Repeat size={12} class="faint" />{/if}
						</button>
					{:else}
						<div class="row tk" class:done={it.task?.done}>
							<button class="check" aria-label={it.task?.done ? 'Mark as not done' : 'Mark as done'} aria-pressed={it.task?.done} onclick={() => toggle(it.task!)}>
								{#if it.task?.done}<Check size={11} strokeWidth={3} />{/if}
							</button>
							<button class="body link" onclick={() => openTask(it.task!)}>
								<b>{it.title}</b>
								{#if it.task?.recurrence}<span class="faint">Repeats</span>{/if}
							</button>
							{#if it.task && it.task.priority > 1}<span class="prio" data-p={it.task.priority} title="Priority"></span>{/if}
						</div>
					{/if}
				</li>
			{/each}
		</ul>
		{#if !dayItems.length}
			<p class="empty">Nothing on {selected === todayKey ? 'today' : fmtDue(selected)}.<br />Add a task above, or double-click a day to make an event.</p>
		{/if}
	</aside>
</div>

{#if dlg}
	{#key dlg.event?.id ?? 'new'}
		<EventDialog event={dlg.event} initial={dlg.initial} onclose={() => (dlg = null)} onsaved={saved} />
	{/key}
{/if}

<style>
	.wrap { display: flex; gap: 20px; height: 100%; padding: 50px 24px 24px; box-sizing: border-box; min-width: 0; }
	.cal { flex: 1; min-width: 0; display: flex; flex-direction: column; min-height: 0; }
	.bar { display: flex; align-items: center; gap: 6px; margin-bottom: 12px; flex-wrap: wrap; }
	h1 { font-size: 20px; font-weight: 650; letter-spacing: -0.01em; margin: 0 8px 0 0; }
	.grow { flex: 1; }
	.step { display: flex; align-items: center; gap: 6px; }
	.spin { width: 13px; height: 13px; border-radius: 50%; border: 2px solid var(--border-strong); border-top-color: var(--accent); animation: turn 0.8s linear infinite; }
	@keyframes turn { to { transform: rotate(360deg); } }
	.seg { display: flex; padding: 2px; border-radius: 8px; background: var(--surface-2); border: 1px solid var(--border); margin-right: 4px; }
	.seg button { padding: 3px 11px; border-radius: 6px; color: var(--text-3); font-size: 12.5px; }
	.seg button.on { background: var(--bg); color: var(--text); box-shadow: 0 0 0 1px var(--border); }
	.error { color: var(--danger); font-size: 13px; display: flex; align-items: center; gap: 8px; margin: 0 0 8px; }

	.grid { flex: 1; min-height: 0; display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); grid-auto-rows: min-content; grid-template-rows: auto; border: 1px solid var(--border); border-radius: 10px; overflow: hidden; background: var(--border); gap: 1px; align-content: stretch; }
	.grid:not(.week) { grid-template-rows: auto repeat(6, minmax(92px, 1fr)); }
	.grid.week { grid-template-rows: auto minmax(320px, 1fr); }
	.wd { padding: 6px 8px; font-size: 11.5px; font-weight: 550; color: var(--text-3); background: var(--bg-side); }
	.day { display: flex; flex-direction: column; gap: 3px; padding: 4px 4px 3px; min-width: 0; min-height: 0; overflow: hidden; background: var(--bg); text-align: left; cursor: pointer; outline-offset: -2px; }
	.day:hover { background: color-mix(in srgb, var(--hover) 100%, var(--bg)); }
	.day.other { background: var(--bg-side); }
	.day.other .num { color: var(--text-3); }
	.day.sel { box-shadow: inset 0 0 0 2px color-mix(in srgb, var(--accent) 70%, transparent); }
	.num { align-self: flex-start; min-width: 22px; padding: 0 5px; border-radius: 11px; font-size: 12px; line-height: 22px; text-align: center; color: var(--text-2); font-variant-numeric: tabular-nums; }
	.today .num { background: var(--accent); color: var(--on-accent); font-weight: 650; }
	.chips { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
	.chip { display: flex; align-items: center; gap: 5px; width: 100%; min-width: 0; padding: 1px 6px; border-radius: 5px; font-size: 11.5px; line-height: 1.55; text-align: left; overflow: hidden; }
	.chip .txt { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
	.chip .t { flex: none; font-size: 10.5px; opacity: 0.75; font-variant-numeric: tabular-nums; }
	.chip.ev { background: color-mix(in srgb, var(--c-blue) var(--tint), transparent); color: var(--text); box-shadow: inset 2px 0 0 var(--c-blue); }
	.chip.ev.allday { background: color-mix(in srgb, var(--c-blue) 34%, transparent); }
	.chip.tk { padding-left: 3px; color: var(--text-2); }
	.chip.tk:hover { background: var(--hover); }
	.chip.tk.done .txt { text-decoration: line-through; opacity: 0.55; }
	.chip.tk.late .txt { color: var(--danger); }
	.box { flex: none; width: 11px; height: 11px; border-radius: 3px; border: 1.5px solid var(--text-3); display: grid; place-items: center; color: var(--bg); }
	.chip.done .box { background: var(--c-green); border-color: var(--c-green); }
	.more { padding: 0 6px; font-size: 11px; color: var(--text-3); }

	.panel { flex: none; width: 300px; display: flex; flex-direction: column; gap: 12px; min-height: 0; padding: 14px; border: 1px solid var(--border); border-radius: 12px; background: var(--surface); overflow-y: auto; }
	.phead { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
	h2 { margin: 0; font-size: 17px; font-weight: 650; }
	.phead .faint { font-size: 12.5px; }
	.add { display: flex; align-items: center; gap: 8px; height: 34px; padding: 0 10px; border: 1px solid var(--border-strong); border-radius: 8px; background: var(--bg); }
	.add:focus-within { border-color: color-mix(in srgb, var(--accent) 60%, var(--border-strong)); }
	.add input { flex: 1; min-width: 0; border: 0; outline: 0; background: none; font-size: 13.5px; }
	.items { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
	.row { display: flex; align-items: center; gap: 9px; width: 100%; padding: 7px 8px; border-radius: 8px; text-align: left; }
	.row:hover { background: var(--hover); }
	.row .body { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 1px; font-size: 13px; }
	.row .body b { font-weight: 550; overflow: hidden; text-overflow: ellipsis; }
	.row .body .faint { font-size: 11.5px; }
	.row.ev .bar-c { flex: none; align-self: stretch; width: 3px; border-radius: 2px; background: var(--c-blue); }
	.row.tk .link { text-align: left; }
	.row.tk.done b { text-decoration: line-through; color: var(--text-3); }
	.check { flex: none; width: 17px; height: 17px; border-radius: 5px; border: 1.6px solid var(--border-strong); display: grid; place-items: center; color: var(--bg); }
	.check:hover { border-color: var(--accent); }
	.row.done .check { background: var(--c-green); border-color: var(--c-green); }
	.prio { flex: none; width: 7px; height: 7px; border-radius: 50%; background: var(--c-orange); }
	.prio[data-p='3'] { background: var(--c-red); }
	.empty { margin: 8px 0 0; font-size: 12.5px; line-height: 1.6; color: var(--text-3); text-align: center; }

	@media (max-width: 900px) {
		.wrap { flex-direction: column; overflow-y: auto; padding: 56px 12px 24px; gap: 14px; }
		.cal { flex: none; }
		.grid:not(.week) { grid-template-rows: auto repeat(6, 58px); }
		.grid.week { grid-template-rows: auto 150px; }
		.panel { width: auto; flex: none; overflow: visible; }
	}
	@media (max-width: 640px) {
		h1 { flex: 1 0 100%; margin: 0 0 2px; }
		.bar .grow { flex: 1; }
		/* On a phone a day is a number and a few dots: the list below the grid carries the words. */
		.chips { flex-direction: row; flex-wrap: wrap; gap: 3px; padding: 0 2px; }
		.chip { width: 7px; height: 7px; padding: 0; border-radius: 50%; }
		.chip .txt, .chip .t, .box { display: none; }
		.chip.tk { background: var(--c-green); }
		.chip.tk.late { background: var(--danger); }
		.chip.tk.done { opacity: 0.4; }
		.chip.ev { box-shadow: none; background: var(--c-blue); }
		.more { display: none; }
		.num { align-self: center; }
		.wd { padding: 5px 2px; text-align: center; font-size: 10.5px; }
	}
</style>
