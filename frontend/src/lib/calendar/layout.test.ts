// A time zone with daylight saving, so the DST case below is a real one (US clocks jump 2:00 → 3:00 on 8 March 2026).
process.env.TZ = 'America/New_York';

import { describe, expect, it } from 'vitest';
import type { CalEvent } from './dates.ts';
import { dayRange, inAllDayRow, layoutDay, MIN_LEN, segmentsForDay, stackBars } from './layout.ts';

let n = 0;
const at = (y: number, mo: number, d: number, h = 0, mi = 0) => new Date(y, mo - 1, d, h, mi);
function ev(start: Date, end: Date | null, extra: Partial<CalEvent> = {}): CalEvent {
	return { id: ++n, title: `e${n}`, start: start.toISOString(), end: end?.toISOString() ?? null, all_day: false, location: '', notes: '', recurrence: null, occurrence_start: start.toISOString(), occurrence_end: end?.toISOString() ?? null, ...extra };
}
const day = at(2026, 12, 10);
const place = (evs: CalEvent[], d = day) => layoutDay(segmentsForDay(evs, d));

describe('time grid layout', () => {
	it('puts overlapping events side by side', () => {
		const [a, b, c] = [ev(at(2026, 12, 10, 10), at(2026, 12, 10, 11)), ev(at(2026, 12, 10, 10, 15), at(2026, 12, 10, 11)), ev(at(2026, 12, 10, 10, 30), at(2026, 12, 10, 12))];
		const p = place([a, b, c]);
		expect(p.map((x) => [x.col, x.cols])).toEqual([[0, 3], [1, 3], [2, 3]]);
	});

	it('does not count ending exactly when the next starts as an overlap', () => {
		const p = place([ev(at(2026, 12, 10, 9), at(2026, 12, 10, 10)), ev(at(2026, 12, 10, 10), at(2026, 12, 10, 11))]);
		expect(p.map((x) => [x.col, x.cols, x.span])).toEqual([[0, 1, 1], [0, 1, 1]]);
	});

	it('reuses a freed column and widens into columns nobody needs', () => {
		// a 9–12 holds column 0; b 9–10 and c 10–11 share column 1; d 11:30–12 then fits in column 1 too.
		const a = ev(at(2026, 12, 10, 9), at(2026, 12, 10, 12));
		const b = ev(at(2026, 12, 10, 9), at(2026, 12, 10, 10));
		const c = ev(at(2026, 12, 10, 10), at(2026, 12, 10, 11));
		const p = place([a, b, c]);
		const of = (e: CalEvent) => p.find((x) => x.e === e)!;
		expect([of(a).col, of(b).col, of(c).col]).toEqual([0, 1, 1]);
		expect(of(a).cols).toBe(2);
		// A short one alone in a group fills the whole width.
		const lone = place([ev(at(2026, 12, 10, 15), at(2026, 12, 10, 16))])[0];
		expect([lone.col, lone.cols, lone.span]).toEqual([0, 1, 1]);
	});

	it('lets an event widen right when the column beside it is free at its time', () => {
		// a 9–11 and b 9–10 side by side; c 10–11 goes in column 1 under b; d 11–12 alone.
		const a = ev(at(2026, 12, 10, 9), at(2026, 12, 10, 11));
		const b = ev(at(2026, 12, 10, 9), at(2026, 12, 10, 10));
		const x = ev(at(2026, 12, 10, 9), at(2026, 12, 10, 9, 30));
		const later = ev(at(2026, 12, 10, 9, 45), at(2026, 12, 10, 10, 30));
		const p = place([a, b, x, later]);
		const of = (e: CalEvent) => p.find((q) => q.e === e)!;
		expect(of(a).cols).toBe(3);
		// x (9–9:30) is in column 2; "later" starts 9:45 in column 2 as well; b in column 1 cannot widen past them.
		expect(of(x).col).toBe(2);
		expect(of(later).col).toBe(2);
		expect(of(b).span).toBe(1);
	});

	it('draws an event with no end, or a zero-length one, at the minimum length', () => {
		const noEnd = ev(at(2026, 12, 10, 14), null);
		const zero = ev(at(2026, 12, 10, 14), at(2026, 12, 10, 14));
		const p = place([noEnd, zero]);
		expect(p).toHaveLength(2);
		expect(p.map((x) => [x.start, x.end])).toEqual([[840, 840], [840, 840]]);
		// They take room for MIN_LEN minutes, so they sit side by side rather than on top of each other.
		expect(p.map((x) => x.col).sort()).toEqual([0, 1]);
		// And one starting MIN_LEN later no longer overlaps.
		const after = place([noEnd, ev(at(2026, 12, 10, 14, MIN_LEN), at(2026, 12, 10, 15))]);
		expect(after.every((x) => x.cols === 1)).toBe(true);
	});

	it('splits an event that crosses midnight across both days', () => {
		const late = ev(at(2026, 12, 10, 22), at(2026, 12, 11, 2));
		const [first] = segmentsForDay([late], day);
		const [second] = segmentsForDay([late], at(2026, 12, 11));
		expect([first.start, first.end, first.startsHere, first.endsHere]).toEqual([1320, 1440, true, false]);
		expect([second.start, second.end, second.startsHere, second.endsHere]).toEqual([0, 120, false, true]);
		expect(segmentsForDay([late], at(2026, 12, 12))).toHaveLength(0);
	});

	it('does not show an event ending at midnight on the next day', () => {
		const ev1 = ev(at(2026, 12, 10, 20), at(2026, 12, 11, 0));
		expect(segmentsForDay([ev1], at(2026, 12, 11))).toHaveLength(0);
		expect(segmentsForDay([ev1], day)[0].end).toBe(1440);
	});

	it('places by wall-clock time on a daylight-saving day', () => {
		const dst = at(2026, 3, 8);
		// 1:00 to 4:00 is only two real hours on this day, but sits from the 1 AM line to the 4 AM line.
		expect(at(2026, 3, 8, 4).getTime() - at(2026, 3, 8, 1).getTime()).toBe(2 * 3600000);
		const [s] = segmentsForDay([ev(at(2026, 3, 8, 1), at(2026, 3, 8, 4))], dst);
		expect([s.start, s.end]).toEqual([60, 240]);
		const [noon] = segmentsForDay([ev(at(2026, 3, 8, 9), at(2026, 3, 8, 12))], dst);
		expect([noon.start, noon.end]).toEqual([540, 720]);
	});

	it('sends all-day events and those of a day or more to the all-day row', () => {
		expect(inAllDayRow(ev(at(2026, 12, 10), at(2026, 12, 11), { all_day: true }))).toBe(true);
		expect(inAllDayRow(ev(at(2026, 12, 10, 9), at(2026, 12, 12, 9)))).toBe(true);
		expect(inAllDayRow(ev(at(2026, 12, 10, 22), at(2026, 12, 11, 2)))).toBe(false);
		expect(segmentsForDay([ev(at(2026, 12, 10), at(2026, 12, 11), { all_day: true })], day)).toHaveLength(0);
	});
});

describe('all-day bars', () => {
	const week = Array.from({ length: 7 }, (_, i) => at(2026, 12, 7 + i)); // Mon 7 – Sun 13 December

	it('reads an exclusive midnight end as the day before, and an older 23:59 end as that day', () => {
		expect(dayRange(ev(at(2026, 12, 10), at(2026, 12, 13), { all_day: true }))).toEqual(['2026-12-10', '2026-12-12']);
		expect(dayRange(ev(at(2026, 12, 10), at(2026, 12, 12, 23, 59), { all_day: true }))).toEqual(['2026-12-10', '2026-12-12']);
		expect(dayRange(ev(at(2026, 12, 10), null, { all_day: true }))).toEqual(['2026-12-10', '2026-12-10']);
	});

	it('stacks bars into rows, longest first, and cuts them at the edges of the days shown', () => {
		const trip = { item: 'trip', first: '2026-12-05', last: '2026-12-09' }; // started last week
		const conf = { item: 'conf', first: '2026-12-09', last: '2026-12-15' }; // goes on next week
		const bday = { item: 'bday', first: '2026-12-08', last: '2026-12-08' };
		const away = { item: 'away', first: '2026-12-20', last: '2026-12-21' };
		const bars = stackBars([bday, conf, trip, away], week);
		const of = (k: string) => bars.find((b) => b.item === k)!;
		expect(bars).toHaveLength(3);
		expect(of('trip')).toMatchObject({ col: 0, span: 3, row: 0, cutStart: true, cutEnd: false });
		expect(of('bday')).toMatchObject({ col: 1, span: 1, row: 1 });
		expect(of('conf')).toMatchObject({ col: 2, span: 5, row: 1, cutStart: false, cutEnd: true });
	});
});
