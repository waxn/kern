// Where events go on a calendar: timed events as blocks in a day's time grid (side by side when they
// overlap), all-day and multi-day ones as bars across the days they cover. Positions are local wall-clock
// minutes (hours × 60 + minutes), never milliseconds since midnight, so a daylight-saving day still lines
// up with its hour labels.
import { addDays, instant, localKey, type CalEvent } from './dates.ts';

export const DAY_MIN = 24 * 60;
/** The shortest an event is drawn (and takes room), in minutes: a zero-length event still needs a line. */
export const MIN_LEN = 20;

/** When this occurrence starts and ends (end null: none given). */
export function eventRange(e: CalEvent): { start: Date; end: Date | null } {
	const start = instant(e.occurrence_start ?? e.start);
	if (e.occurrence_end) return { start, end: instant(e.occurrence_end) };
	if (!e.end) return { start, end: null };
	// An occurrence sent without its end keeps the event's own length.
	const len = instant(e.end).getTime() - instant(e.start).getTime();
	return { start, end: new Date(start.getTime() + Math.max(0, len)) };
}

const isMidnight = (d: Date) => d.getHours() === 0 && d.getMinutes() === 0;

/** All-day events, and timed ones of a whole day or more, go in the all-day row as bars. */
export function inAllDayRow(e: CalEvent): boolean {
	if (e.all_day) return true;
	const { start, end } = eventRange(e);
	return !!end && end.getTime() - start.getTime() >= DAY_MIN * 60000;
}

/** The first and last local day an event covers, as 'YYYY-MM-DD' (an end at midnight belongs to the day before). */
export function dayRange(e: CalEvent): [string, string] {
	const { start, end } = eventRange(e);
	const first = localKey(start);
	if (!end || end <= start) return [first, first];
	const last = localKey(isMidnight(end) ? addDays(end, -1) : end);
	return [first, last < first ? first : last];
}

export interface Segment {
	e: CalEvent;
	/** Minutes after local midnight where the block starts and ends on this day. */
	start: number;
	end: number;
	/** False when the event began on an earlier day or goes on past midnight. */
	startsHere: boolean;
	endsHere: boolean;
}

/** The timed events (not all-day-row ones) that show on one local day, cut at midnight. */
export function segmentsForDay(events: CalEvent[], day: Date): Segment[] {
	const dayStart = new Date(day.getFullYear(), day.getMonth(), day.getDate());
	const next = addDays(dayStart, 1);
	const out: Segment[] = [];
	for (const e of events) {
		if (inAllDayRow(e)) continue;
		const { start, end: rawEnd } = eventRange(e);
		if (isNaN(start.getTime())) continue;
		const end = rawEnd && rawEnd > start ? rawEnd : start;
		const zero = end.getTime() === start.getTime();
		// A zero-length event shows on the day it starts; anything else on every day it overlaps.
		if (zero ? !(start >= dayStart && start < next) : !(start < next && end > dayStart)) continue;
		const startsHere = start >= dayStart;
		const endsHere = end < next;
		out.push({
			e,
			start: startsHere ? start.getHours() * 60 + start.getMinutes() : 0,
			end: endsHere ? end.getHours() * 60 + end.getMinutes() : DAY_MIN,
			startsHere,
			endsHere
		});
	}
	return out;
}

export interface Placed extends Segment {
	/** Column within its group of overlapping events, how many columns the group has, and how many it may fill. */
	col: number;
	cols: number;
	span: number;
}

/**
 * Lays one day's blocks out side by side: events that overlap (directly or through a chain) form a group,
 * each takes the first column free at its start, and widens right into columns nobody else needs then.
 * One that ends exactly when the next starts does not overlap it.
 */
export function layoutDay(segs: Segment[]): Placed[] {
	const shown = (s: Segment) => Math.max(s.end, s.start + MIN_LEN);
	const sorted = [...segs].sort((a, b) => a.start - b.start || shown(b) - b.start - (shown(a) - a.start));
	const out: Placed[] = [];
	let group: Placed[] = [];
	let colEnds: number[] = [];
	let groupEnd = -1;
	const finish = () => {
		for (const p of group) {
			p.cols = colEnds.length;
			p.span = 1;
			for (let c = p.col + 1; c < p.cols; c++) {
				if (group.some((q) => q.col === c && q.start < shown(p) && shown(q) > p.start)) break;
				p.span++;
			}
		}
		group = [];
		colEnds = [];
	};
	for (const s of sorted) {
		if (s.start >= groupEnd) finish();
		let col = colEnds.findIndex((end) => end <= s.start);
		if (col < 0) col = colEnds.push(0) - 1;
		colEnds[col] = shown(s);
		const p: Placed = { ...s, col, cols: 1, span: 1 };
		group.push(p);
		out.push(p);
		groupEnd = Math.max(groupEnd, shown(s));
	}
	finish();
	return out;
}

export interface Bar<T> {
	item: T;
	/** First column (0-based) and how many columns it covers within the days shown. */
	col: number;
	span: number;
	/** Which stacked row it sits in. */
	row: number;
	/** It started before the first day shown / goes on after the last. */
	cutStart: boolean;
	cutEnd: boolean;
}

/**
 * Stacks things that cover whole days (an all-day trip, a task on its day) into rows across a run of
 * days, longest first, each in the highest row that is free over all its days.
 */
export function stackBars<T>(items: { item: T; first: string; last: string }[], days: Date[]): Bar<T>[] {
	const keys = days.map(localKey);
	const lo = keys[0], hi = keys[keys.length - 1];
	const bars: Bar<T>[] = [];
	for (const { item, first, last } of items) {
		if (last < lo || first > hi) continue;
		const col = first < lo ? 0 : keys.indexOf(first);
		const end = last > hi ? keys.length - 1 : keys.indexOf(last);
		if (col < 0 || end < col) continue;
		bars.push({ item, col, span: end - col + 1, row: 0, cutStart: first < lo, cutEnd: last > hi });
	}
	bars.sort((a, b) => a.col - b.col || b.span - a.span);
	const rowEnds: number[] = []; // per row, the last column taken
	for (const b of bars) {
		let row = rowEnds.findIndex((end) => end < b.col);
		if (row < 0) row = rowEnds.push(0) - 1;
		rowEnds[row] = b.col + b.span - 1;
		b.row = row;
	}
	return bars;
}
