<script>
  // @ts-nocheck: plain JavaScript (like the rest of mail).
  // Calendar: a month grid and a week grid over /api/mail/events. Only the visible
  // window is fetched, and only when the window changes (no polling).
  import { untrack } from 'svelte';
  import { api } from '../api.svelte.js';
  import { trapFocus } from '../focus.js';
  import Icon from '../components/Icon.svelte';

  const pad = (n) => String(n).padStart(2, '0');
  const WEEKDAYS = Array.from({ length: 7 }, (_, i) => new Date(2024, 0, 1 + i).toLocaleDateString(undefined, { weekday: 'short' }));
  const DATE_ONLY = /^(\d{4})-(\d{2})-(\d{2})$/;
  const LOCAL = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?$/;

  // Local-calendar helpers. Never build a local date from toISOString(): that is UTC and shifts the day.
  const localKey = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const localDateTime = (d) => `${localKey(d)}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const addDays = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
  // 'YYYY-MM-DD' or 'YYYY-MM-DDTHH:mm' as local time (no UTC parse).
  function parseLocal(s) {
    const m = LOCAL.exec(s || '');
    if (!m) return null;
    return new Date(+m[1], +m[2] - 1, +m[3], m[4] ? +m[4] : 0, m[5] ? +m[5] : 0);
  }
  // A server value: a date-only string is a local day; anything else is an instant.
  function instant(v) {
    if (DATE_ONLY.test(v || '')) return parseLocal(v);
    return new Date(v);
  }

  let mode = $state('month'); // month | week
  let cursor = $state(new Date());
  let events = $state([]);
  let loading = $state(false);
  let error = $state('');
  let dlg = $state(null); // {id?, form, error, busy, confirmDelete}
  let reqSeq = 0;

  // The visible cells: a 6-week month grid or one week, both starting Monday.
  let days = $derived.by(() => {
    const first = mode === 'month' ? new Date(cursor.getFullYear(), cursor.getMonth(), 1) : new Date(cursor.getFullYear(), cursor.getMonth(), cursor.getDate());
    const lead = (first.getDay() - 1 + 7) % 7;
    const start = addDays(first, -lead);
    return Array.from({ length: mode === 'month' ? 42 : 7 }, (_, i) => addDays(start, i));
  });
  let fromIso = $derived(days[0].toISOString());
  let toIso = $derived(addDays(days[days.length - 1], 1).toISOString());
  let todayKey = $derived(localKey(new Date()));

  let label = $derived(
    mode === 'month'
      ? cursor.toLocaleDateString(undefined, { month: 'long', year: 'numeric' })
      : `${days[0].toLocaleDateString(undefined, { month: 'short', day: 'numeric' })} – ${days[6].toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })}`
  );

  // Occurrences carry occurrence_start (recurring events); plain events use start.
  function startOf(e) {
    return e.occurrence_start ?? e.start;
  }
  function dayKeyOf(e) {
    const v = startOf(e);
    if (e.all_day && /^\d{4}-\d{2}-\d{2}/.test(v)) return v.slice(0, 10);
    return localKey(instant(v));
  }

  // Events placed on their day, sorted by start (all-day first). Multi-day events show on their first day.
  let byDay = $derived.by(() => {
    const map = {};
    for (const e of events) {
      const v = startOf(e);
      if (!v) continue;
      const s = instant(v);
      if (isNaN(s)) continue;
      const span = e.end && e.start ? instant(e.end) - instant(e.start) : 0;
      (map[dayKeyOf(e)] ??= []).push({ ...e, _key: `${e.id}|${v}`, _start: s, _end: new Date(s.getTime() + Math.max(0, span)) });
    }
    for (const k of Object.keys(map)) {
      map[k].sort((a, b) => (b.all_day - a.all_day) || (a._start - b._start));
    }
    return map;
  });

  async function load(from, to) {
    const seq = ++reqSeq;
    loading = true;
    error = '';
    try {
      const list = await api.get('/events', { from, to });
      if (seq === reqSeq) events = Array.isArray(list) ? list : [];
    } catch (e) {
      if (seq === reqSeq) error = e.message || 'Could not load events.';
    } finally {
      if (seq === reqSeq) loading = false;
    }
  }
  // Fetch only when the visible window changes.
  $effect(() => {
    const f = fromIso;
    const t = toIso;
    untrack(() => load(f, t));
  });
  function reload() {
    return load(fromIso, toIso);
  }

  function shift(n) {
    cursor = mode === 'month'
      ? new Date(cursor.getFullYear(), cursor.getMonth() + n, 1)
      : addDays(cursor, 7 * n);
  }

  // Dialog: create or edit one event.
  function blankForm(day) {
    const base = day ?? new Date();
    const start = new Date(base.getFullYear(), base.getMonth(), base.getDate(), 9, 0);
    return { title: '', all_day: false, start: localDateTime(start), end: localDateTime(new Date(start.getTime() + 3600000)), location: '', notes: '', freq: '', interval: 1 };
  }
  function openCreate(day) {
    dlg = { id: null, form: blankForm(day), error: '', busy: false, confirmDelete: false };
  }
  function openEdit(e) {
    const s = instant(e.start);
    const en = e.end ? instant(e.end) : s;
    const form = { title: e.title || '', all_day: !!e.all_day, location: e.location || '', notes: e.notes || '', freq: e.recurrence?.freq || '', interval: e.recurrence?.interval || 1 };
    if (e.all_day) {
      // Stored end is exclusive (midnight after the last day); the form shows the last day.
      const last = en > s ? addDays(en, -1) : s;
      form.start = localKey(s);
      form.end = localKey(last);
    } else {
      form.start = localDateTime(s);
      form.end = localDateTime(en);
    }
    dlg = { id: e.id, form, error: '', busy: false, confirmDelete: false };
  }
  function closeDialog() {
    if (dlg?.busy) return;
    dlg = null;
  }
  function setAllDay(on) {
    const f = dlg.form;
    f.all_day = on;
    // Keep the date; add or drop the time part.
    f.start = on ? f.start.slice(0, 10) : (f.start.length === 10 ? f.start + 'T09:00' : f.start);
    f.end = on ? f.end.slice(0, 10) : (f.end.length === 10 ? f.end + 'T10:00' : f.end);
  }
  // Form to request body. All-day events are stored as local midnight to midnight, with the end exclusive.
  function toBody(f) {
    const title = f.title.trim();
    if (!title) return { error: 'Add a title.' };
    let start;
    let end;
    if (f.all_day) {
      const s = parseLocal(f.start);
      const e = parseLocal(f.end);
      if (!s || !e) return { error: 'Pick a start and an end day.' };
      if (e < s) return { error: 'The end day is before the start day.' };
      start = s;
      end = addDays(e, 1);
    } else {
      start = parseLocal(f.start);
      end = parseLocal(f.end);
      if (!start || !end) return { error: 'Pick a start and an end time.' };
      if (end <= start) return { error: 'The end must be after the start.' };
    }
    const recurrence = f.freq ? { freq: f.freq, interval: Math.max(1, Math.floor(Number(f.interval)) || 1) } : null;
    return {
      body: {
        title,
        all_day: f.all_day,
        start: start.toISOString(),
        end: end.toISOString(),
        location: f.location.trim(),
        notes: f.notes,
        recurrence,
      },
    };
  }
  async function save() {
    if (!dlg || dlg.busy) return;
    const built = toBody(dlg.form);
    if (built.error) {
      dlg.error = built.error;
      return;
    }
    dlg.busy = true;
    dlg.error = '';
    try {
      if (dlg.id) await api.patch(`/events/${dlg.id}`, built.body);
      else await api.post('/events', built.body);
      dlg = null;
      await reload();
    } catch (e) {
      if (dlg) {
        dlg.error = e.message || 'Could not save the event.';
        dlg.busy = false;
      }
    }
  }
  async function remove() {
    if (!dlg || !dlg.id || dlg.busy) return;
    if (!dlg.confirmDelete) {
      dlg.confirmDelete = true;
      return;
    }
    dlg.busy = true;
    dlg.error = '';
    try {
      await api.del(`/events/${dlg.id}`);
      dlg = null;
      await reload();
    } catch (e) {
      if (dlg) {
        dlg.error = e.message || 'Could not delete the event.';
        dlg.busy = false;
      }
    }
  }
  function onWindowKey(e) {
    if (e.key === 'Escape' && dlg) closeDialog();
  }
  function timeLabel(e) {
    if (e.all_day) return 'All day';
    return e._start.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  }
</script>

<svelte:window onkeydown={onWindowKey} />

<div class="mail-page">
  <div class="inner">
    <header class="bar">
      <h1 class="label">{label}</h1>
      {#if loading}<span class="spinner tiny" aria-label="Loading events"></span>{/if}
      <span class="grow"></span>
      <div class="seg" role="group" aria-label="View">
        <button class:on={mode === 'month'} aria-pressed={mode === 'month'} onclick={() => (mode = 'month')}>Month</button>
        <button class:on={mode === 'week'} aria-pressed={mode === 'week'} onclick={() => (mode = 'week')}>Week</button>
      </div>
      <button class="icon-btn" title="Previous" aria-label="Previous" onclick={() => shift(-1)}><Icon name="back" size={15} stroke={2} /></button>
      <button class="btn ghost small" onclick={() => (cursor = new Date())}>Today</button>
      <button class="icon-btn" title="Next" aria-label="Next" onclick={() => shift(1)}><Icon name="chevronRight" size={15} stroke={2} /></button>
      <button class="btn primary small" onclick={() => openCreate(new Date())}><Icon name="plus" size={13} /> New event</button>
    </header>

    {#if error}
      <p class="error" role="alert">Could not load events: {error} <button class="btn small" onclick={reload}>Retry</button></p>
    {/if}

    <div class="grid" class:week={mode === 'week'}>
      {#each WEEKDAYS as w (w)}<div class="wd">{w}</div>{/each}
      {#each days as d (localKey(d))}
        {@const key = localKey(d)}
        {@const list = byDay[key] ?? []}
        <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
        <div class="day" class:other={mode === 'month' && d.getMonth() !== cursor.getMonth()} class:today={key === todayKey}
             onclick={() => openCreate(d)}>
          <div class="dhead">
            <span class="num">{d.getDate() === 1 && mode === 'month' ? d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) : d.getDate()}</span>
            <button class="add" aria-label={`New event on ${d.toLocaleDateString(undefined, { weekday: 'long', month: 'long', day: 'numeric' })}`}
                    onclick={(e) => { e.stopPropagation(); openCreate(d); }}><Icon name="plus" size={12} /></button>
          </div>
          {#each list as e (e._key)}
            <button class="ev" class:allday={e.all_day} title={e.title}
                    onclick={(ev) => { ev.stopPropagation(); openEdit(e); }}>
              <span class="t num">{timeLabel(e)}</span>
              {#if e.recurrence}<Icon name="refresh" size={10} />{/if}
              <span class="ti">{e.title || 'Untitled'}</span>
            </button>
          {/each}
        </div>
      {/each}
    </div>
  </div>
</div>

{#if dlg}
  <button class="scrim" aria-label="Close" tabindex="-1" onclick={closeDialog}></button>
  <div class="dialog" role="dialog" aria-modal="true" aria-label={dlg.id ? 'Edit event' : 'New event'} use:trapFocus>
    <h2>{dlg.id ? 'Edit event' : 'New event'}</h2>
    <form onsubmit={(e) => { e.preventDefault(); save(); }}>
      <label class="field">
        <span>Title</span>
        <input type="text" bind:value={dlg.form.title} required />
      </label>
      <label class="check">
        <input type="checkbox" checked={dlg.form.all_day} onchange={(e) => setAllDay(e.currentTarget.checked)} />
        <span>All day</span>
      </label>
      <div class="row">
        <label class="field">
          <span>Start</span>
          {#if dlg.form.all_day}
            <input type="date" bind:value={dlg.form.start} />
          {:else}
            <input type="datetime-local" bind:value={dlg.form.start} />
          {/if}
        </label>
        <label class="field">
          <span>End</span>
          {#if dlg.form.all_day}
            <input type="date" bind:value={dlg.form.end} />
          {:else}
            <input type="datetime-local" bind:value={dlg.form.end} />
          {/if}
        </label>
      </div>
      <div class="row">
        <label class="field">
          <span>Repeats</span>
          <select bind:value={dlg.form.freq}>
            <option value="">Does not repeat</option>
            <option value="daily">Daily</option>
            <option value="weekly">Weekly</option>
            <option value="monthly">Monthly</option>
            <option value="yearly">Yearly</option>
          </select>
        </label>
        {#if dlg.form.freq}
          <label class="field narrow">
            <span>Every</span>
            <input type="number" min="1" step="1" bind:value={dlg.form.interval} />
          </label>
        {/if}
      </div>
      {#if dlg.form.freq && dlg.id}
        <p class="hint">Changes and deletes apply to the whole repeating series.</p>
      {/if}
      <label class="field">
        <span>Location</span>
        <input type="text" bind:value={dlg.form.location} />
      </label>
      <label class="field">
        <span>Notes</span>
        <textarea rows="3" bind:value={dlg.form.notes}></textarea>
      </label>

      {#if dlg.error}<p class="error" role="alert">{dlg.error}</p>{/if}

      <div class="actions">
        {#if dlg.id}
          <button type="button" class="btn danger small" onclick={remove} disabled={dlg.busy}>
            {dlg.confirmDelete ? 'Confirm delete' : 'Delete'}
          </button>
        {/if}
        <span class="grow"></span>
        <button type="button" class="btn ghost small" onclick={closeDialog} disabled={dlg.busy}>Cancel</button>
        <button type="submit" class="btn primary small" disabled={dlg.busy}>{dlg.id ? 'Save' : 'Create'}</button>
      </div>
    </form>
  </div>
{/if}

<style>
  .mail-page { flex: 1; min-height: 0; width: 100%; }
  .inner { max-width: 1100px; margin: 0 auto; padding: 28px 28px 80px; }
  @media (max-width: 760px) { .inner { padding: 48px 10px 80px; } }
  .bar { display: flex; align-items: center; gap: 6px; margin-bottom: 12px; flex-wrap: wrap; }
  .label { font-size: 18px; font-weight: 650; letter-spacing: -0.01em; margin: 0 8px 0 0; }
  .grow { flex: 1; }
  .seg { display: flex; padding: 2px; border-radius: var(--radius); background: var(--bg-sunken); }
  .seg button { padding: 3px 10px; border-radius: 4px; color: var(--text-2); font-size: 12.5px; }
  .seg button.on { background: var(--bg-elev); color: var(--text); box-shadow: 0 0 0 1px var(--line); }
  .grid { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); border-top: 1px solid var(--line); border-left: 1px solid var(--line); }
  .wd { padding: 4px 6px; font-size: 11.5px; color: var(--text-3); border-right: 1px solid var(--line); border-bottom: 1px solid var(--line); }
  .day { min-height: 108px; padding: 3px; display: flex; flex-direction: column; gap: 2px; border-right: 1px solid var(--line); border-bottom: 1px solid var(--line); min-width: 0; cursor: pointer; }
  .grid.week .day { min-height: 360px; }
  .day:hover { background: color-mix(in srgb, var(--bg-hover) 60%, transparent); }
  .day.other { background: color-mix(in srgb, var(--bg-sunken) 55%, transparent); }
  .day.other .num { color: var(--text-3); }
  .dhead { display: flex; align-items: center; justify-content: space-between; gap: 2px; min-height: 22px; }
  .num { padding: 0 5px; font-size: 12px; color: var(--text-2); border-radius: 10px; line-height: 20px; }
  .today .num { background: var(--accent); color: #17130c; font-weight: 650; }
  .add { border: 0; background: none; color: var(--text-3); cursor: pointer; width: 20px; height: 20px; border-radius: 4px; display: grid; place-items: center; opacity: 0; }
  .day:hover .add, .add:focus-visible { opacity: 1; }
  .add:hover { background: var(--bg-active); color: var(--text); }
  .ev { display: flex; align-items: center; gap: 4px; width: 100%; text-align: left; padding: 2px 5px; border-radius: 4px; background: var(--bg-elev); border: 1px solid var(--line); font: inherit; font-size: 12px; color: var(--text); cursor: pointer; overflow: hidden; }
  .ev:hover { border-color: var(--line-strong, var(--text-3)); }
  .ev.allday { background: var(--accent-soft, var(--bg-sunken)); }
  .ev .t { font-size: 10.5px; color: var(--text-3); padding: 0; line-height: 1.6; flex: none; }
  .ev .ti { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
  .error { color: var(--warn); font-size: 13px; margin: 8px 0; display: flex; align-items: center; gap: 8px; }
  .scrim { position: fixed; inset: 0; background: rgb(0 0 0 / .38); border: 0; z-index: 90; animation: fade-in .2s; }
  .dialog { position: fixed; z-index: 91; left: 50%; top: 14vh; transform: translateX(-50%); width: min(480px, calc(100vw - 24px)); max-height: 80vh; overflow-y: auto; padding: 18px 20px; border-radius: var(--radius-lg, 12px); background: var(--bg-elev); border: 1px solid var(--line); box-shadow: var(--shadow-lg); }
  .dialog h2 { font-size: 16px; font-weight: 650; margin: 0 0 12px; }
  .dialog form { display: grid; gap: 10px; }
  .field { display: grid; gap: 4px; font-size: 12.5px; color: var(--text-2); flex: 1; min-width: 0; }
  .field.narrow { flex: 0 0 90px; }
  .field input, .field select, .field textarea { font: inherit; font-size: 13.5px; padding: 6px 8px; border-radius: var(--radius, 8px); border: 1px solid var(--line); background: var(--bg); color: var(--text); width: 100%; box-sizing: border-box; }
  .check { display: flex; align-items: center; gap: 6px; font-size: 13px; color: var(--text-2); }
  .row { display: flex; gap: 10px; flex-wrap: wrap; }
  .hint { font-size: 12px; color: var(--text-3); margin: 0; }
  .actions { display: flex; align-items: center; gap: 8px; margin-top: 4px; }
</style>
