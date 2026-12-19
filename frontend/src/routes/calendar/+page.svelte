<script lang="ts">
	// Calendar, laid out like a desktop calendar app: a rail with Create, a small month to jump around and
	// what to show; a bar with Today, ‹ › and the view; and one rounded panel holding a Day or Week time grid,
	// a Month, or a Schedule list. Tasks with a due day sit beside the events and can be ticked off in place.
	import { goto } from '$app/navigation';
	import { CalendarDays, Check, ChevronDown, ChevronLeft, ChevronRight, ListTodo, MapPin, Plus, Repeat } from '@lucide/svelte';
	import { onMount, tick, untrack } from 'svelte';
	import { api, qs } from '#lib/api.ts';
	import TabCorner from '#lib/components/TabCorner.svelte';
	import { addDays, blankForm, localKey, type CalEvent, type EventForm } from '#lib/calendar/dates.ts';
	import EventDialog from '#lib/calendar/EventDialog.svelte';
	import { dayRange, eventRange, inAllDayRow, layoutDay, MIN_LEN, segmentsForDay, stackBars, type Bar } from '#lib/calendar/layout.ts';
	import { counts, fmtDue, localDate } from '#lib/learn/util.svelte.ts';
	import { prefs } from '#lib/state/prefs.svelte.ts';
	import { ui } from '#lib/state/ui.svelte.ts';
	import { parseTask } from '#lib/tasks/parse.ts';
	import type { Task } from '#lib/types.ts';

	type Mode = 'day' | 'week' | 'month' | 'schedule';
	const MODES: [Mode, string, string][] = [['day', 'Day', 'D'], ['week', 'Week', 'W'], ['month', 'Month', 'M'], ['schedule', 'Schedule', 'A']];
	const HOUR = 48; // px per hour in the time grid
	const SCHEDULE_DAYS = 28;
	const WEEKDAYS = Array.from({ length: 7 }, (_, i) => new Date(2024, 0, 1 + i)); // Monday first, as before
	const HOURS = Array.from({ length: 23 }, (_, i) => new Date(2024, 0, 1, i + 1).toLocaleTimeString([], { hour: 'numeric' }));

	const saved = typeof localStorage !== 'undefined' ? localStorage.getItem('kern.cal.mode') : null;
	let mode = $state<Mode>(MODES.some(([m]) => m === saved) ? (saved as Mode) : typeof window !== 'undefined' && window.innerWidth < 640 ? 'schedule' : 'week');
	let cursor = $state(startOfDay(new Date()));
	let selected = $state(localKey(new Date()));
	let mini = $state(new Date(new Date().getFullYear(), new Date().getMonth(), 1));
	let events = $state<CalEvent[]>([]);
	let tasks = $state<Task[]>([]);
	let loading = $state(false);
	let failed = $state('');
	let dlg = $state<{ event: CalEvent | null; initial: EventForm } | null>(null);
	let draft = $state('');
	let taskBox = $state<HTMLInputElement>();
	let scroller = $state<HTMLDivElement>();
	let railOpen = $state(false); // on a phone the rail is a sheet
	let now = $state(new Date());
	let weeksH = $state(0); // height of the month grid, to fit as many chips in a day as there is room for
	let show = $state<{ events: boolean; tasks: boolean }>(JSON.parse((typeof localStorage !== 'undefined' && localStorage.getItem('kern.cal.show')) || '{"events":true,"tasks":true}'));
	let seq = 0;

	$effect(() => localStorage.setItem('kern.cal.mode', mode));
	$effect(() => localStorage.setItem('kern.cal.show', JSON.stringify(show)));

	function startOfDay(d: Date) {
		return new Date(d.getFullYear(), d.getMonth(), d.getDate());
	}
	const weekStart = (d: Date) => addDays(startOfDay(d), -((d.getDay() + 6) % 7));

	// The days on screen: one, a week from Monday, the weeks a month touches, or four weeks of schedule.
	let days = $derived.by(() => {
		if (mode === 'day') return [startOfDay(cursor)];
		if (mode === 'schedule') return Array.from({ length: SCHEDULE_DAYS }, (_, i) => addDays(cursor, i));
		if (mode === 'week') return Array.from({ length: 7 }, (_, i) => addDays(weekStart(cursor), i));
		const s = weekStart(new Date(cursor.getFullYear(), cursor.getMonth(), 1));
		const last = new Date(cursor.getFullYear(), cursor.getMonth() + 1, 0);
		let n = 0;
		while (addDays(s, n * 7) <= last) n++;
		return Array.from({ length: n * 7 }, (_, i) => addDays(s, i));
	});
	let keys = $derived(days.map(localKey));
	let from = $derived(keys[0]);
	let to = $derived(localKey(addDays(days[days.length - 1], 1)));
	let todayKey = $derived(localKey(now));
	let weeks = $derived(Array.from({ length: Math.ceil(days.length / 7) }, (_, i) => days.slice(i * 7, i * 7 + 7)));

	const fmt = (d: Date, o: Intl.DateTimeFormatOptions) => d.toLocaleDateString(undefined, o);
	let label = $derived.by(() => {
		const a = days[0], b = days[days.length - 1];
		if (mode === 'month') return fmt(cursor, { month: 'long', year: 'numeric' });
		if (mode === 'day') return fmt(a, { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' });
		if (a.getFullYear() !== b.getFullYear()) return `${fmt(a, { month: 'short', day: 'numeric', year: 'numeric' })} – ${fmt(b, { month: 'short', day: 'numeric', year: 'numeric' })}`;
		if (a.getMonth() !== b.getMonth()) return `${fmt(a, { month: 'short', day: 'numeric' })} – ${fmt(b, { month: 'short', day: 'numeric' })}, ${b.getFullYear()}`;
		return `${fmt(a, { month: 'long' })} ${a.getDate()} – ${b.getDate()}, ${b.getFullYear()}`;
	});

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

	onMount(() => {
		const t = setInterval(() => (now = new Date()), 60_000);
		return () => clearInterval(t);
	});

	// A time grid opens around now when today is on screen, otherwise at 8 AM.
	$effect(() => {
		void mode; void from;
		if (mode !== 'day' && mode !== 'week') return;
		untrack(async () => {
			await tick();
			if (!scroller) return;
			const mins = keys.includes(localKey(new Date())) ? Math.max(0, now.getHours() * 60 + now.getMinutes() - 120) : 8 * 60;
			scroller.scrollTop = (mins / 60) * HOUR;
		});
	});

	// ── What goes where ─────────────────────────────────────────────────────────────
	let shownEvents = $derived(show.events ? events : []);
	let shownTasks = $derived(show.tasks ? tasks.filter((t) => t.due) : []);
	let tasksByDay = $derived.by(() => {
		const m: Record<string, Task[]> = {};
		for (const t of shownTasks) (m[t.due!.slice(0, 10)] ??= []).push(t);
		for (const k in m) m[k].sort((a, b) => Number(a.done) - Number(b.done));
		return m;
	});
	let allDay = $derived(shownEvents.filter(inAllDayRow).map((e) => { const [first, last] = dayRange(e); return { item: e, first, last }; }));
	/** Timed events by the day they start (the month grid and the schedule list). */
	let timedByDay = $derived.by(() => {
		const m: Record<string, CalEvent[]> = {};
		for (const e of shownEvents) {
			if (inAllDayRow(e)) continue;
			const s = eventRange(e).start;
			if (!isNaN(s.getTime())) (m[localKey(s)] ??= []).push(e);
		}
		for (const k in m) m[k].sort((a, b) => eventRange(a).start.getTime() - eventRange(b).start.getTime());
		return m;
	});

	// The all-day row of a time grid: multi-day bars, then each day's tasks, stacked into rows.
	type RowItem = { kind: 'event'; e: CalEvent } | { kind: 'task'; t: Task };
	let topBars = $derived(
		stackBars<RowItem>([
			...allDay.map((a) => ({ ...a, item: { kind: 'event' as const, e: a.item } })),
			...shownTasks.map((t) => ({ item: { kind: 'task' as const, t }, first: t.due!.slice(0, 10), last: t.due!.slice(0, 10) }))
		], mode === 'day' || mode === 'week' ? days : [])
	);
	let topRows = $derived(topBars.reduce((n, b) => Math.max(n, b.row + 1), 0));

	const timeOf = (d: Date) => d.toLocaleTimeString([], d.getMinutes() ? { hour: 'numeric', minute: '2-digit' } : { hour: 'numeric' });
	function timeRange(e: CalEvent): string {
		if (e.all_day) return 'All day';
		const { start, end } = eventRange(e);
		if (!end || end <= start) return timeOf(start);
		if (localKey(start) !== localKey(end) && !(end.getHours() === 0 && end.getMinutes() === 0 && localKey(addDays(end, -1)) === localKey(start)))
			return `${fmt(start, { month: 'short', day: 'numeric' })}, ${timeOf(start)} – ${fmt(end, { month: 'short', day: 'numeric' })}, ${timeOf(end)}`;
		return `${timeOf(start)} – ${timeOf(end)}`;
	}
	const isPast = (e: CalEvent) => { const { start, end } = eventRange(e); return (end ?? start) < now; };

	// ── Moving around ───────────────────────────────────────────────────────────────
	function go(n: number) {
		if (mode === 'month') cursor = new Date(cursor.getFullYear(), cursor.getMonth() + n, 1);
		else cursor = addDays(cursor, n * (mode === 'day' ? 1 : mode === 'week' ? 7 : SCHEDULE_DAYS));
		selected = localKey(mode === 'week' ? weekStart(cursor) : cursor);
		mini = new Date(cursor.getFullYear(), cursor.getMonth(), 1);
	}
	function goToday() {
		cursor = startOfDay(new Date());
		selected = localKey(cursor);
		mini = new Date(cursor.getFullYear(), cursor.getMonth(), 1);
	}
	function jump(d: Date, to?: Mode) {
		cursor = startOfDay(d);
		selected = localKey(d);
		mini = new Date(d.getFullYear(), d.getMonth(), 1);
		if (to) mode = to;
		railOpen = false;
	}
	function setMode(m: Mode) {
		mode = m;
		cursor = keys.includes(selected) ? new Date(selected + 'T00:00') : cursor;
	}
	function viewMenu(e: MouseEvent) {
		ui.menuBelow(e.currentTarget as Element, MODES.map(([m, l, k]) => ({ label: l, hint: k, checked: mode === m, onSelect: () => setMode(m) })));
	}

	// The small month in the rail: six weeks from the Monday on or before the 1st.
	let miniDays = $derived(Array.from({ length: 42 }, (_, i) => addDays(weekStart(mini), i)));
	const inView = (k: string) => mode !== 'month' && k >= from && k < to;

	// ── Doing things ────────────────────────────────────────────────────────────────
	let selectedDate = $derived(new Date(selected + 'T00:00'));
	function newEvent(day: Date = selectedDate, at?: number) {
		dlg = { event: null, initial: blankForm(day, at) };
	}
	const openEvent = (e: CalEvent, day: Date) => (dlg = { event: e, initial: blankForm(day) });
	function savedEvent() {
		dlg = null;
		load();
	}
	function slotClick(e: MouseEvent, d: Date) {
		if (e.target !== e.currentTarget) return;
		const y = e.clientY - (e.currentTarget as HTMLElement).getBoundingClientRect().top;
		const at = Math.min(23 * 60 + 30, Math.max(0, Math.floor((y / HOUR) * 2) * 30));
		selected = localKey(d);
		newEvent(d, at);
	}
	function createMenu(e: MouseEvent) {
		ui.menuBelow(e.currentTarget as Element, [
			{ label: 'Event', icon: CalendarDays, onSelect: () => newEvent() },
			{ label: 'Task', icon: ListTodo, onSelect: () => { railOpen = true; tick().then(() => taskBox?.focus()); } }
		]);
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
	const late = (t: Task) => !t.done && !!t.due && t.due.slice(0, 10) < todayKey;

	function keydown(e: KeyboardEvent) {
		if (dlg || ui.menu || e.metaKey || e.ctrlKey || e.altKey || (e.target as HTMLElement).closest('input, textarea, select, [contenteditable], dialog')) return;
		const k = e.key.toLowerCase();
		const m = MODES.find(([, , key]) => key.toLowerCase() === k);
		if (m) setMode(m[0]);
		else if (k === 't') goToday();
		else if (k === 'j' || k === 'n') go(1);
		else if (k === 'k' || k === 'p') go(-1);
		else if (k === 'c') newEvent();
		else return;
		e.preventDefault();
	}

	const nowMin = $derived(now.getHours() * 60 + now.getMinutes());
</script>

<svelte:window onkeydown={keydown} />

{#snippet taskChip(t: Task, compact = false)}
	<div class="tchip" class:done={t.done} class:late={late(t)} class:compact title={t.title}>
		<button class="tbox" aria-label={t.done ? 'Mark as not done' : 'Mark as done'} aria-pressed={t.done} onclick={(e) => { e.stopPropagation(); toggle(t); }}>
			{#if t.done}<Check size={10} strokeWidth={3.2} />{/if}
		</button>
		<button class="ttitle" onclick={(e) => { e.stopPropagation(); openTask(t); }}>{t.title || 'Untitled task'}</button>
	</div>
{/snippet}

{#snippet bar(b: Bar<RowItem>, day0: Date)}
	{#if b.item.kind === 'event'}
		{@const e = b.item.e}
		<button class="bar" class:cutl={b.cutStart} class:cutr={b.cutEnd} class:past={isPast(e)} style:grid-column="{b.col + 1} / span {b.span}" style:grid-row={b.row + 1}
			title="{e.title || 'Untitled'} · {timeRange(e)}" onclick={(ev) => { ev.stopPropagation(); openEvent(e, addDays(day0, b.col)); }}>
			{#if !e.all_day}<span class="bt">{timeOf(eventRange(e).start)}</span>{/if}<span class="btxt">{e.title || 'Untitled'}</span>{#if e.recurrence}<Repeat size={11} />{/if}
		</button>
	{:else}
		<div class="barslot" style:grid-column="{b.col + 1} / span 1" style:grid-row={b.row + 1}>{@render taskChip(b.item.t)}</div>
	{/if}
{/snippet}

<div class="cal" class:railopen={railOpen}>
	<header class="topbar">
		{#if prefs.tabs.length <= 1}<TabCorner location={false} plus={false} />{/if}
		<span class="brand"><span class="logo" aria-hidden="true"><CalendarDays size={22} strokeWidth={1.6} /><b>{now.getDate()}</b></span>Calendar</span>
		<button class="pillbtn" onclick={goToday} title="Today (T)">Today</button>
		<span class="arrows">
			<button class="round" aria-label="Previous" title="Previous (K)" onclick={() => go(-1)}><ChevronLeft size={20} /></button>
			<button class="round" aria-label="Next" title="Next (J)" onclick={() => go(1)}><ChevronRight size={20} /></button>
		</span>
		<h1><button class="labelbtn" onclick={() => (railOpen = !railOpen)} aria-expanded={railOpen}><span class="long">{label}</span><span class="short">{fmt(mode === 'month' ? cursor : days[0], { month: 'long' })}{days[0].getFullYear() !== now.getFullYear() ? ` ${days[0].getFullYear()}` : ''}</span><ChevronDown size={16} class="phone-only" /></button></h1>
		{#if loading}<span class="spin" aria-label="Loading"></span>{/if}
		<span class="grow"></span>
		<button class="pillbtn view" onclick={viewMenu} aria-haspopup="menu">{MODES.find(([m]) => m === mode)?.[1]}<ChevronDown size={16} /></button>
	</header>

	<div class="body">
		{#if railOpen}<button class="scrim" aria-label="Close" onclick={() => (railOpen = false)}></button>{/if}
		<aside class="rail" aria-label="Calendar tools">
			<button class="create" onclick={createMenu}><Plus size={24} strokeWidth={2} />Create<ChevronDown size={16} /></button>

			<div class="mini" aria-label="Pick a date">
				<div class="mhead">
					<span>{fmt(mini, { month: 'long', year: 'numeric' })}</span>
					<button class="round sm" aria-label="Previous month" onclick={() => (mini = new Date(mini.getFullYear(), mini.getMonth() - 1, 1))}><ChevronLeft size={16} /></button>
					<button class="round sm" aria-label="Next month" onclick={() => (mini = new Date(mini.getFullYear(), mini.getMonth() + 1, 1))}><ChevronRight size={16} /></button>
				</div>
				<div class="mgrid">
					{#each WEEKDAYS as w (w.getDay())}<span class="mwd">{fmt(w, { weekday: 'narrow' })}</span>{/each}
					{#each miniDays as d (localKey(d))}
						{@const k = localKey(d)}
						<button class="mday" class:other={d.getMonth() !== mini.getMonth()} class:today={k === todayKey} class:sel={k === selected && k !== todayKey} class:inview={inView(k)}
							class:has={!!(timedByDay[k]?.length || tasksByDay[k]?.length)} aria-label={fmt(d, { weekday: 'long', month: 'long', day: 'numeric' })}
							onclick={() => jump(d)}>{d.getDate()}</button>
					{/each}
				</div>
			</div>

			<form class="addtask" onsubmit={(e) => { e.preventDefault(); addTask(); }}>
				<label for="cal-task">Add a task for {selected === todayKey ? 'today' : fmt(selectedDate, { weekday: 'short', month: 'short', day: 'numeric' })}</label>
				<div class="field"><Plus size={15} /><input id="cal-task" bind:this={taskBox} bind:value={draft} placeholder="Task name" /></div>
			</form>

			<div class="show">
				<h2>Show</h2>
				<label class="toggle"><input type="checkbox" bind:checked={show.events} /><span class="box ev"><Check size={12} strokeWidth={3} /></span>Events</label>
				<label class="toggle"><input type="checkbox" bind:checked={show.tasks} /><span class="box tk"><Check size={12} strokeWidth={3} /></span>Tasks</label>
			</div>
		</aside>

		<main class="panel">
			{#if failed}<p class="error" role="alert">{failed} <button class="btn" onclick={load}>Retry</button></p>{/if}

			{#if mode === 'day' || mode === 'week'}
				<div class="tg" bind:this={scroller} style:--n={days.length}>
					<div class="tgtop">
						<div class="tghead">
							<span class="gutter tz"></span>
							{#each days as d, i (keys[i])}
								<button class="dhead" class:today={keys[i] === todayKey} class:past={keys[i] < todayKey} onclick={() => jump(d, 'day')} title="Show this day">
									<span class="dwd">{fmt(d, { weekday: 'short' })}</span><span class="dnum">{d.getDate()}</span>
								</button>
							{/each}
						</div>
						<div class="allday">
							<span class="gutter adlabel">{topRows ? 'All day' : ''}</span>
							<div class="adgrid" style:grid-template-rows="repeat({Math.max(topRows, 1)}, 24px)">
								{#each days as d, i (keys[i])}
									<button class="adcell" aria-label="New all-day event on {fmt(d, { weekday: 'long', month: 'long', day: 'numeric' })}" style:grid-column={i + 1}
										onclick={() => { selected = keys[i]; dlg = { event: null, initial: { ...blankForm(d), all_day: true, start: keys[i], end: keys[i] } }; }}></button>
								{/each}
								{#each topBars as b (b.item.kind === 'event' ? `e${b.item.e.id}|${b.item.e.occurrence_start}` : `t${b.item.t.id}`)}{@render bar(b, days[0])}{/each}
							</div>
						</div>
					</div>
					<div class="tgbody" style:height="{24 * HOUR}px">
						<div class="gutter hours">{#each HOURS as h, i (i)}<span style:top="{(i + 1) * HOUR}px">{h}</span>{/each}</div>
						{#each days as d, i (keys[i])}
							<!-- svelte-ignore a11y_click_events_have_key_events -->
							<div class="col" class:today={keys[i] === todayKey} role="presentation" onclick={(e) => slotClick(e, d)}>
								{#each layoutDay(segmentsForDay(shownEvents, d)) as p (`${p.e.id}|${p.e.occurrence_start}`)}
									{@const h = (Math.max(p.end - p.start, MIN_LEN) / 60) * HOUR}
									<button class="block" class:short={h < 40} class:past={isPast(p.e)} class:cuttop={!p.startsHere} class:cutbottom={!p.endsHere}
										style:top="{(p.start / 60) * HOUR}px" style:height="{h - 2}px"
										style:left="calc({(p.col / p.cols) * 100}% + 1px)" style:width="calc({(p.span / p.cols) * 100}% - {p.col + p.span < p.cols ? 2 : 8}px)"
										title="{p.e.title || 'Untitled'}, {timeRange(p.e)}{p.e.location ? ', ' + p.e.location : ''}"
										onclick={() => openEvent(p.e, d)}>
										<span class="btitle">{p.e.title || 'Untitled'}{#if h < 40}<span class="btime">, {timeOf(eventRange(p.e).start)}</span>{/if}</span>
										{#if h >= 40}<span class="btime">{timeRange(p.e)}</span>{/if}
										{#if h >= 64 && p.e.location}<span class="btime loc">{p.e.location}</span>{/if}
									</button>
								{/each}
								{#if keys[i] === todayKey}<span class="nowline" style:top="{(nowMin / 60) * HOUR}px"></span>{/if}
							</div>
						{/each}
					</div>
				</div>
			{:else if mode === 'month'}
				<div class="month">
					<div class="mwds">{#each WEEKDAYS as w (w.getDay())}<span>{fmt(w, { weekday: 'short' })}</span>{/each}</div>
					<div class="mweeks" bind:clientHeight={weeksH} style:grid-template-rows="repeat({weeks.length}, minmax(0, 1fr))">
						{#each weeks as wk (localKey(wk[0]))}
							{@const bars = stackBars(allDay.map((a) => ({ ...a, item: { kind: 'event' as const, e: a.item } }) as { item: RowItem; first: string; last: string }), wk)}
							{@const rows = bars.reduce((n, b) => Math.max(n, b.row + 1), 0)}
							<div class="mweek" style:grid-template-rows={rows ? `28px repeat(${rows}, 22px) minmax(0, 1fr)` : '28px minmax(0, 1fr)'}>
								{#each wk as d, i (localKey(d))}
									{@const k = localKey(d)}
									<!-- svelte-ignore a11y_click_events_have_key_events -->
									<div class="mcell" class:other={d.getMonth() !== cursor.getMonth()} class:sel={k === selected} style:grid-column={i + 1} role="presentation"
										onclick={(e) => { if (e.target === e.currentTarget) { selected = k; newEvent(d); } }}>
										<button class="mnum" class:today={k === todayKey} onclick={() => jump(d, 'day')} title="Show this day">
											{d.getDate() === 1 ? fmt(d, { month: 'short', day: 'numeric' }) : d.getDate()}
										</button>
									</div>
								{/each}
								{#if rows}
									<div class="mbars" style:grid-row="2 / span {rows}" style:grid-template-rows="repeat({rows}, 22px)">
										{#each bars as b (b.item.kind === 'event' ? `e${b.item.e.id}|${b.item.e.occurrence_start}` : '')}{@render bar(b, wk[0])}{/each}
									</div>
								{/if}
								{#each wk as d, i (localKey(d))}
									{@const k = localKey(d)}
									{@const timed = timedByDay[k] ?? []}
									{@const tks = tasksByDay[k] ?? []}
									{@const room = Math.max(1, Math.floor(((weeksH ? weeksH / weeks.length : 120) - 32 - rows * 22) / 22))}
									{@const total = timed.length + tks.length}
									{@const fit = total > room ? room - 1 : room}
									<div class="mitems" style:grid-column={i + 1} style:grid-row={rows + 2}>
										{#each timed.slice(0, fit) as e (`${e.id}|${e.occurrence_start}`)}
											<button class="mev" class:past={isPast(e)} title="{e.title || 'Untitled'}, {timeRange(e)}" onclick={() => openEvent(e, d)}>
												<span class="mdot"></span><span class="mt">{timeOf(eventRange(e).start)}</span><span class="mtxt">{e.title || 'Untitled'}</span>
											</button>
										{/each}
										{#each tks.slice(0, Math.max(0, fit - timed.length)) as t (t.id)}{@render taskChip(t, true)}{/each}
										{#if total > fit}<button class="more" onclick={() => jump(d, 'day')}>{total - fit} more</button>{/if}
									</div>
								{/each}
							</div>
						{/each}
					</div>
				</div>
			{:else}
				<div class="schedule">
					{#each days as d, i (keys[i])}
						{@const k = keys[i]}
						{@const bars = allDay.filter((a) => a.first <= k && a.last >= k).map((a) => a.item)}
						{@const timed = timedByDay[k] ?? []}
						{@const tks = tasksByDay[k] ?? []}
						{#if bars.length || timed.length || tks.length || k === todayKey}
							<section class="sday" class:today={k === todayKey}>
								<button class="sdate" onclick={() => jump(d, 'day')} title="Show this day">
									<span class="snum">{d.getDate()}</span><span class="swd">{fmt(d, { month: 'short' })}, {fmt(d, { weekday: 'short' })}</span>
								</button>
								<ul class="slist">
									{#each [...bars, ...timed] as e (`${e.id}|${e.occurrence_start}`)}
										<li>
											<button class="srow" class:past={isPast(e)} onclick={() => openEvent(e, d)}>
												<span class="sdot"></span>
												<span class="stime">{inAllDayRow(e) ? 'All day' : timeRange(e)}</span>
												<span class="stitle">{e.title || 'Untitled'}{#if e.recurrence}<Repeat size={12} />{/if}</span>
												{#if e.location}<span class="sloc"><MapPin size={12} />{e.location}</span>{/if}
											</button>
										</li>
									{/each}
									{#each tks as t (t.id)}
										<li>
											<div class="srow stask" class:done={t.done} class:late={late(t)}>
												<button class="tbox" aria-label={t.done ? 'Mark as not done' : 'Mark as done'} aria-pressed={t.done} onclick={() => toggle(t)}>{#if t.done}<Check size={10} strokeWidth={3.2} />{/if}</button>
												<span class="stime">{late(t) ? 'Overdue task' : 'Task'}</span>
												<button class="stitle" onclick={() => openTask(t)}>{t.title || 'Untitled task'}{#if t.recurrence}<Repeat size={12} />{/if}</button>
											</div>
										</li>
									{/each}
									{#if !bars.length && !timed.length && !tks.length}<li class="snone">Nothing planned today</li>{/if}
								</ul>
							</section>
						{/if}
					{/each}
					{#if !loading && !allDay.length && !Object.keys(timedByDay).length && !Object.keys(tasksByDay).length}
						<p class="empty">Nothing on {fmtDue(from)} or in the four weeks after it.<br />Use Create, or press C, to add an event.</p>
					{/if}
				</div>
			{/if}
		</main>
	</div>
	<button class="fab" aria-label="Create event" onclick={() => newEvent()}><Plus size={26} /></button>
</div>

{#if dlg}
	{#key dlg.event?.id ?? 'new'}
		<EventDialog event={dlg.event} initial={dlg.initial} onclose={() => (dlg = null)} onsaved={savedEvent} />
	{/key}
{/if}

<style>
	.cal { height: 100%; display: flex; flex-direction: column; background: var(--bg-side); min-width: 0; }
	.topbar { flex: none; display: flex; align-items: center; gap: 6px; height: 60px; padding: 0 14px 0 10px; }
	.topbar :global(.corner) { flex: none; margin-right: 2px; }
	.brand { display: flex; align-items: center; gap: 10px; width: 228px; flex: none; padding-left: 8px; font-size: 19px; font-weight: 550; letter-spacing: -0.01em; }
	.logo { position: relative; display: grid; place-items: center; color: var(--accent); }
	.logo b { position: absolute; top: 9px; font-size: 9.5px; font-weight: 750; color: var(--text); }
	.pillbtn { display: flex; align-items: center; gap: 6px; height: 36px; padding: 0 16px; border: 1px solid var(--border-strong); border-radius: 999px; font-size: 14px; font-weight: 500; color: var(--text); }
	.pillbtn:hover { background: var(--hover); }
	.pillbtn.view { padding: 0 12px 0 16px; }
	.arrows { display: flex; margin: 0 4px; }
	.round { display: grid; place-items: center; width: 36px; height: 36px; border-radius: 50%; color: var(--text-2); }
	.round:hover { background: var(--hover); color: var(--text); }
	.round.sm { width: 28px; height: 28px; }
	h1 { margin: 0; min-width: 0; font-size: 22px; font-weight: 400; letter-spacing: -0.01em; }
	.labelbtn { display: flex; align-items: center; gap: 4px; max-width: 100%; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; cursor: default; }
	.labelbtn :global(.phone-only), .labelbtn .short { display: none; }
	.labelbtn .long { overflow: hidden; text-overflow: ellipsis; }
	.grow { flex: 1; }
	.spin { width: 14px; height: 14px; border-radius: 50%; border: 2px solid var(--border-strong); border-top-color: var(--accent); animation: turn 0.8s linear infinite; }
	@keyframes turn { to { transform: rotate(360deg); } }

	.body { flex: 1; min-height: 0; display: flex; position: relative; }
	.rail { flex: none; width: 256px; display: flex; flex-direction: column; gap: 18px; padding: 4px 16px 16px 12px; overflow-y: auto; }
	.create { align-self: flex-start; display: flex; align-items: center; gap: 12px; height: 56px; padding: 0 16px 0 14px; border-radius: 16px; background: var(--pane); color: var(--text); font-size: 14.5px; font-weight: 550; box-shadow: 0 1px 2px rgba(0, 0, 0, 0.18), 0 1px 3px 1px rgba(0, 0, 0, 0.08); transition: box-shadow 0.15s, background 0.15s; }
	.create :global(svg:first-child) { color: var(--accent); }
	.create :global(svg:last-child) { color: var(--text-2); margin-left: 4px; }
	.create:hover { background: color-mix(in srgb, var(--accent) 7%, var(--pane)); box-shadow: 0 1px 3px rgba(0, 0, 0, 0.22), 0 4px 8px 3px rgba(0, 0, 0, 0.1); }

	.mini { padding: 0 2px; }
	.mhead { display: flex; align-items: center; gap: 2px; padding-left: 6px; margin-bottom: 4px; font-size: 14px; font-weight: 550; }
	.mhead span { flex: 1; }
	.mgrid { display: grid; grid-template-columns: repeat(7, 1fr); row-gap: 1px; text-align: center; }
	.mwd { font-size: 11px; font-weight: 550; color: var(--text-3); line-height: 26px; }
	.mday { position: relative; justify-self: center; width: 28px; height: 28px; border-radius: 50%; font-size: 11.5px; font-weight: 500; color: var(--text); font-variant-numeric: tabular-nums; }
	.mday:hover { background: var(--hover); }
	.mday.other { color: var(--text-3); }
	.mday.inview { background: color-mix(in srgb, var(--accent) 12%, transparent); }
	.mday.sel { background: color-mix(in srgb, var(--accent) 28%, transparent); color: var(--text); font-weight: 650; }
	.mday.today { background: var(--accent); color: var(--on-accent); font-weight: 700; }
	.mday.has:not(.today)::after { content: ''; position: absolute; left: 50%; bottom: 3px; width: 3px; height: 3px; margin-left: -1.5px; border-radius: 50%; background: var(--text-3); }

	.addtask label { display: block; margin: 0 0 6px 6px; font-size: 12.5px; font-weight: 550; color: var(--text-2); }
	.field { display: flex; align-items: center; gap: 8px; height: 38px; padding: 0 12px; border-radius: 10px; background: var(--pane-sunken); color: var(--text-3); border: 1px solid transparent; }
	.field:focus-within { background: var(--pane); border-color: color-mix(in srgb, var(--accent) 60%, var(--border-strong)); }
	.field input { flex: 1; min-width: 0; border: 0; outline: 0; background: none; font-size: 13.5px; color: var(--text); }
	.show h2 { margin: 0 0 6px 6px; font-size: 12.5px; font-weight: 550; color: var(--text-2); }
	.toggle { display: flex; align-items: center; gap: 12px; height: 32px; padding: 0 8px; border-radius: 8px; font-size: 14px; cursor: pointer; }
	.toggle:hover { background: var(--hover); }
	.toggle input { position: absolute; opacity: 0; pointer-events: none; }
	.box { display: grid; place-items: center; width: 18px; height: 18px; border-radius: 4px; border: 2px solid var(--c); color: transparent; }
	.box.ev { --c: var(--accent); }
	.box.tk { --c: var(--c-green); }
	.toggle input:checked + .box { background: var(--c); color: var(--pane); }
	.toggle input:focus-visible + .box { outline: 2px solid var(--accent); outline-offset: 2px; }

	.panel { flex: 1; min-width: 0; display: flex; flex-direction: column; margin: 0 14px 14px 0; border-radius: var(--pane-radius); background: var(--pane); border: 1px solid var(--pane-border); overflow: hidden; }
	.error { display: flex; align-items: center; gap: 8px; margin: 0; padding: 8px 16px; font-size: 13px; color: var(--danger); border-bottom: 1px solid var(--border); }

	/* ── Day and week: a time grid ── */
	.tg { flex: 1; min-height: 0; overflow-y: auto; overflow-anchor: none; --gutter: 64px; }
	.tgtop { position: sticky; top: 0; z-index: 4; background: var(--pane); border-bottom: 1px solid var(--border); }
	.tghead, .tgbody { display: grid; grid-template-columns: var(--gutter) repeat(var(--n), minmax(0, 1fr)); }
	.gutter { position: relative; }
	.dhead { display: flex; flex-direction: column; align-items: center; gap: 2px; padding: 10px 0 6px; color: var(--text-2); }
	.dwd { font-size: 11px; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; }
	.dnum { display: grid; place-items: center; min-width: 44px; height: 44px; padding: 0 6px; border-radius: 999px; font-size: 24px; font-weight: 400; color: var(--text); font-variant-numeric: tabular-nums; }
	.dhead:hover .dnum { background: var(--hover); }
	.dhead.past .dnum { color: var(--text-2); }
	.dhead.today .dwd { color: var(--accent); }
	.dhead.today .dnum { background: var(--accent); color: var(--on-accent); }
	.allday { display: grid; grid-template-columns: var(--gutter) minmax(0, 1fr); padding-bottom: 4px; }
	.adlabel { align-self: center; padding-right: 8px; text-align: right; font-size: 10.5px; color: var(--text-3); }
	.adgrid { display: grid; grid-template-columns: repeat(var(--n), minmax(0, 1fr)); row-gap: 2px; min-height: 24px; }
	.adcell { grid-row: 1 / -1; border-left: 1px solid var(--border); }
	.adcell:hover { background: var(--hover); }
	.tgbody { position: relative; }
	.hours span { position: absolute; right: 8px; transform: translateY(-50%); font-size: 10.5px; color: var(--text-3); white-space: nowrap; }
	.col { position: relative; border-left: 1px solid var(--border); background-image: linear-gradient(to bottom, var(--border) 1px, transparent 1px); background-size: 100% 48px; cursor: cell; }
	.col.today { background-color: color-mix(in srgb, var(--accent) 3%, transparent); }
	.block { position: absolute; z-index: 1; display: flex; flex-direction: column; align-items: flex-start; gap: 1px; padding: 3px 7px; border-radius: 6px; overflow: hidden; text-align: left; font-size: 12px; line-height: 1.3; background: var(--accent); color: var(--on-accent); box-shadow: 0 0 0 1px var(--pane); cursor: pointer; }
	.block:hover { z-index: 2; filter: brightness(1.06); box-shadow: 0 0 0 1px var(--pane), var(--shadow); }
	.block.past { background: color-mix(in srgb, var(--accent) 28%, var(--pane)); color: var(--text); }
	.block.short { flex-direction: row; padding-top: 1px; padding-bottom: 0; }
	.block.cuttop { border-top-left-radius: 0; border-top-right-radius: 0; }
	.block.cutbottom { border-bottom-left-radius: 0; border-bottom-right-radius: 0; }
	.btitle { font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }
	.btime { font-weight: 450; opacity: 0.9; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }
	.block.short .btime { opacity: 0.85; }
	.nowline { position: absolute; left: -1px; right: 0; z-index: 3; height: 2px; margin-top: -1px; background: var(--c-red); pointer-events: none; }
	.nowline::before { content: ''; position: absolute; left: -6px; top: -5px; width: 12px; height: 12px; border-radius: 50%; background: var(--c-red); }

	/* bars: all-day events across their days, and tasks on theirs */
	.bar { z-index: 1; display: flex; align-items: center; gap: 5px; min-width: 0; height: 22px; margin: 0 4px 0 2px; padding: 0 8px; border-radius: 5px; overflow: hidden; font-size: 12px; font-weight: 550; text-align: left; background: var(--accent); color: var(--on-accent); }
	.bar:hover { filter: brightness(1.06); }
	.bar.past { background: color-mix(in srgb, var(--accent) 28%, var(--pane)); color: var(--text); }
	.bar.cutl { margin-left: 0; border-top-left-radius: 0; border-bottom-left-radius: 0; }
	.bar.cutr { margin-right: 0; border-top-right-radius: 0; border-bottom-right-radius: 0; }
	.bt { font-weight: 450; opacity: 0.9; }
	.btxt { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
	.barslot { z-index: 1; min-width: 0; margin: 0 4px 0 2px; }
	.tchip { display: flex; align-items: center; gap: 6px; height: 22px; min-width: 0; padding: 0 6px 0 4px; border-radius: 5px; background: color-mix(in srgb, var(--c-green) 16%, transparent); font-size: 12px; }
	.tchip.compact { background: none; padding-left: 2px; }
	.tchip.compact:hover { background: var(--hover); }
	.tbox { flex: none; display: grid; place-items: center; width: 14px; height: 14px; border-radius: 50%; border: 1.6px solid var(--c-green); color: var(--pane); }
	.tbox:hover { background: color-mix(in srgb, var(--c-green) 25%, transparent); }
	.tchip.done .tbox { background: var(--c-green); }
	.ttitle { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; text-align: left; font-weight: 500; color: var(--text); }
	.ttitle:hover { text-decoration: underline; }
	.tchip.done .ttitle { text-decoration: line-through; color: var(--text-3); }
	.tchip.late .ttitle { color: var(--danger); }
	.tchip.late .tbox { border-color: var(--danger); }

	/* ── Month ── */
	.month { flex: 1; min-height: 0; display: flex; flex-direction: column; }
	.mwds { flex: none; display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); border-bottom: 1px solid var(--border); }
	.mwds span { padding: 8px 0 6px; text-align: center; font-size: 11px; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--text-2); }
	.mweeks { flex: 1; min-height: 0; display: grid; }
	.mweek { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); min-height: 0; overflow: hidden; border-bottom: 1px solid var(--border); }
	.mweek:last-child { border-bottom: 0; }
	.mcell { grid-row: 1 / -1; display: flex; justify-content: center; padding-top: 4px; border-left: 1px solid var(--border); cursor: cell; }
	.mcell:first-child { border-left: 0; }
	.mcell.other { background: color-mix(in srgb, var(--text) 2.5%, transparent); }
	.mcell.other .mnum { color: var(--text-3); }
	.mcell.sel { background: color-mix(in srgb, var(--accent) 6%, transparent); }
	.mnum { height: 24px; min-width: 24px; padding: 0 6px; border-radius: 999px; font-size: 12px; font-weight: 550; color: var(--text); font-variant-numeric: tabular-nums; }
	.mnum:hover { background: var(--hover); }
	.mnum.today { background: var(--accent); color: var(--on-accent); }
	.mbars { grid-column: 1 / -1; display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); row-gap: 0; pointer-events: none; }
	.mbars > :global(*) { pointer-events: auto; height: 20px; }
	.mitems { display: flex; flex-direction: column; gap: 1px; min-width: 0; padding: 1px 4px 2px 3px; overflow: hidden; pointer-events: none; }
	.mitems > :global(*) { pointer-events: auto; }
	.mev { display: flex; align-items: center; gap: 5px; height: 21px; min-width: 0; padding: 0 5px; border-radius: 5px; font-size: 12px; text-align: left; }
	.mev:hover { background: var(--hover); }
	.mev.past { opacity: 0.65; }
	.mdot { flex: none; width: 8px; height: 8px; border-radius: 50%; background: var(--accent); }
	.mt { flex: none; color: var(--text-2); font-variant-numeric: tabular-nums; }
	.mtxt { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 550; }
	.more { align-self: flex-start; height: 20px; padding: 0 6px; border-radius: 5px; font-size: 12px; font-weight: 600; color: var(--text-2); }
	.more:hover { background: var(--hover); color: var(--text); }

	/* ── Schedule ── */
	.schedule { flex: 1; min-height: 0; overflow-y: auto; padding: 8px 0 24px; }
	.sday { display: flex; gap: 8px; padding: 8px 20px 8px 14px; border-bottom: 1px solid var(--border); }
	.sdate { flex: none; display: flex; align-items: center; gap: 10px; width: 132px; height: 36px; padding: 0 6px; border-radius: 999px; align-self: flex-start; text-align: left; }
	.sdate:hover { background: var(--hover); }
	.snum { display: grid; place-items: center; min-width: 32px; height: 32px; border-radius: 50%; font-size: 20px; font-weight: 450; font-variant-numeric: tabular-nums; }
	.swd { font-size: 11px; font-weight: 600; letter-spacing: 0.05em; text-transform: uppercase; color: var(--text-2); }
	.sday.today .snum { background: var(--accent); color: var(--on-accent); }
	.sday.today .swd { color: var(--accent); }
	.slist { flex: 1; min-width: 0; list-style: none; margin: 0; padding: 0; }
	.srow { display: grid; grid-template-columns: 14px 190px minmax(0, 1fr) auto; align-items: center; gap: 12px; width: 100%; min-height: 36px; padding: 0 12px; border-radius: 8px; text-align: left; font-size: 14px; }
	.srow:hover { background: var(--hover); }
	.srow.past { color: var(--text-2); }
	.sdot { width: 10px; height: 10px; border-radius: 50%; background: var(--accent); }
	.stime { color: var(--text-2); font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
	.stitle { display: flex; align-items: center; gap: 6px; min-width: 0; font-weight: 550; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
	.stitle :global(svg) { flex: none; color: var(--text-3); }
	.sloc { display: flex; align-items: center; gap: 4px; max-width: 220px; font-size: 12.5px; color: var(--text-2); overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
	.srow.stask { cursor: default; }
	.stask .tbox { width: 15px; height: 15px; margin-left: -2px; }
	.stask .stitle { text-align: left; }
	.stask .stitle:hover { text-decoration: underline; }
	.stask.done .stitle { text-decoration: line-through; color: var(--text-3); }
	.stask.done .tbox { background: var(--c-green); }
	.stask.late .stime, .stask.late .stitle { color: var(--danger); }
	.stask.late .tbox { border-color: var(--danger); }
	.snone { min-height: 36px; display: flex; align-items: center; padding: 0 12px; font-size: 13.5px; color: var(--text-3); }
	.empty { margin: 60px 20px; font-size: 13.5px; line-height: 1.7; text-align: center; color: var(--text-2); }

	.scrim, .fab { display: none; }

	@media (max-width: 1100px) {
		.brand { width: auto; padding-right: 10px; }
	}
	/* A phone or a narrow window: the rail becomes a sheet (tap the date to open it), Create a round button. */
	@media (max-width: 760px) {
		.topbar { height: 56px; padding: 0 8px; gap: 2px; }
		.brand { display: none; }
		.pillbtn { height: 34px; padding: 0 12px; }
		.arrows { display: none; }
		h1 { flex: 1; font-size: 18px; margin-left: 6px; }
		.labelbtn { cursor: pointer; }
		.labelbtn :global(.phone-only), .labelbtn .short { display: inline; }
		.labelbtn .long { display: none; }
		.grow { display: none; }
		.rail { position: absolute; z-index: 20; left: 0; top: 0; bottom: 0; width: min(300px, 86vw); padding-top: 12px; background: var(--bg-side); box-shadow: var(--shadow); transform: translateX(-105%); transition: transform 0.18s ease; }
		.railopen .rail { transform: none; }
		.create { display: none; }
		.scrim { display: block; position: absolute; inset: 0; z-index: 19; background: rgba(0, 0, 0, 0.35); }
		.panel { margin: 0; border-radius: var(--pane-radius) var(--pane-radius) 0 0; border-width: 1px 0 0; }
		.fab { display: grid; place-items: center; position: fixed; right: 18px; bottom: 22px; z-index: 15; width: 56px; height: 56px; border-radius: 16px; background: var(--pane); color: var(--accent); box-shadow: 0 2px 4px rgba(0, 0, 0, 0.2), 0 4px 12px rgba(0, 0, 0, 0.18); }
		.tg { --gutter: 44px; }
		.hours span { right: 4px; font-size: 9.5px; }
		.dnum { min-width: 34px; height: 34px; font-size: 18px; }
		.dwd { font-size: 10px; }
		.mweek .bar { padding: 0 4px; font-size: 10.5px; }
		.mev { padding: 0 2px; gap: 3px; font-size: 10.5px; }
		.mt { display: none; }
		.mitems .tchip { font-size: 10.5px; gap: 3px; }
		.mitems .tbox { width: 11px; height: 11px; }
		.mnum { font-size: 11px; }
		.sday { padding: 8px 10px 8px 6px; flex-direction: column; gap: 2px; }
		.sdate { width: auto; }
		.srow { grid-template-columns: 10px minmax(0, 1fr); row-gap: 0; padding: 6px 10px; }
		.srow .stime { grid-column: 2; grid-row: 2; font-size: 12.5px; }
		.srow .stitle { grid-column: 2; grid-row: 1; }
		.sloc { grid-column: 2; max-width: none; }
	}
</style>
