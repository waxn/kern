// Local-calendar helpers for the calendar. Never build a local date from toISOString(): that is UTC and
// shifts the day for anyone not on it.
const pad = (n: number) => String(n).padStart(2, '0');
const DATE_ONLY = /^(\d{4})-(\d{2})-(\d{2})$/;
const LOCAL = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?$/;

export const localKey = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
export const localDateTime = (d: Date) => `${localKey(d)}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
export const addDays = (d: Date, n: number) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);

/** 'YYYY-MM-DD' or 'YYYY-MM-DDTHH:mm' as local time (no UTC parse). */
export function parseLocal(s: string): Date | null {
	const m = LOCAL.exec(s || '');
	return m ? new Date(+m[1], +m[2] - 1, +m[3], m[4] ? +m[4] : 0, m[5] ? +m[5] : 0) : null;
}

/** A server value: a date-only string is a local day; anything else is an instant. */
export function instant(v: string): Date {
	return DATE_ONLY.test(v || '') ? parseLocal(v)! : new Date(v);
}

export interface CalEvent {
	id: number;
	title: string;
	start: string;
	end: string | null;
	all_day: boolean;
	location: string;
	notes: string;
	recurrence: { freq: 'day' | 'week' | 'month' | 'year'; interval: number } | null;
	occurrence_start: string;
	occurrence_end: string | null;
}

export interface EventForm {
	title: string;
	all_day: boolean;
	start: string;
	end: string;
	location: string;
	notes: string;
	freq: '' | 'day' | 'week' | 'month' | 'year';
	interval: number;
}

/** A new event's form. `at` (minutes after midnight) is the slot clicked in a time grid; without it a day
 *  other than today opens at 9:00 and today at the next whole hour. */
export function blankForm(day: Date = new Date(), at?: number): EventForm {
	const now = new Date();
	const same = localKey(day) === localKey(now);
	const start = at != null
		? new Date(day.getFullYear(), day.getMonth(), day.getDate(), Math.floor(at / 60), at % 60)
		: new Date(day.getFullYear(), day.getMonth(), day.getDate(), same ? Math.min(now.getHours() + 1, 22) : 9, 0);
	return { title: '', all_day: false, start: localDateTime(start), end: localDateTime(new Date(start.getTime() + 3600000)), location: '', notes: '', freq: '', interval: 1 };
}

export function formFor(e: CalEvent): EventForm {
	const s = instant(e.start);
	const en = e.end ? instant(e.end) : s;
	const f: EventForm = { title: e.title || '', all_day: !!e.all_day, start: '', end: '', location: e.location || '', notes: e.notes || '', freq: e.recurrence?.freq ?? '', interval: e.recurrence?.interval || 1 };
	if (e.all_day) {
		// The stored end is exclusive (midnight after the last day); the form shows the last day.
		f.start = localKey(s);
		// Ends stored as the midnight after the last day (what Kern writes now) or as the last day's 23:59 (older).
		const midnight = en.getHours() === 0 && en.getMinutes() === 0;
		f.end = localKey(en > s && midnight ? addDays(en, -1) : en < s ? s : en);
	} else {
		f.start = localDateTime(s);
		f.end = localDateTime(en);
	}
	return f;
}

/** The form as a request body, or the sentence that says what is wrong. */
export function bodyFor(f: EventForm): { body?: Record<string, unknown>; error?: string } {
	const title = f.title.trim();
	if (!title) return { error: 'Add a title.' };
	let start: Date | null;
	let end: Date | null;
	if (f.all_day) {
		start = parseLocal(f.start);
		const last = parseLocal(f.end);
		if (!start || !last) return { error: 'Pick a start and an end day.' };
		if (last < start) return { error: 'The end day is before the start day.' };
		end = addDays(last, 1);
	} else {
		start = parseLocal(f.start);
		end = parseLocal(f.end);
		if (!start || !end) return { error: 'Pick a start and an end time.' };
		if (end <= start) return { error: 'The end must be after the start.' };
	}
	const recurrence = f.freq ? { freq: f.freq, interval: Math.max(1, Math.floor(Number(f.interval)) || 1) } : null;
	return { body: { title, all_day: f.all_day, start: start.toISOString(), end: end.toISOString(), location: f.location.trim(), notes: f.notes, recurrence } };
}
